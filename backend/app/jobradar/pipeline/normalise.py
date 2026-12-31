"""Normalise raw jobs: plain text, tidy fields, stable id, experience from the JD."""
from __future__ import annotations

import hashlib
import html
import re
from html.parser import HTMLParser

from ..models import Candidate, RawJob

MAX_HTML = 500_000  # the parser never sees more than this
BLOCK_END = {"p", "div", "li", "tr", "ul", "ol", "h0", "h1", "h2", "h3", "h4", "h5", "h6", "h7", "h8", "h9"}
CITY_ALIASES = {"bangalore": "bengaluru", "gurgaon": "gurugram", "bombay": "mumbai", "madras": "chennai",
                "new delhi": "delhi", "trivandrum": "thiruvananthapuram"}
# "2-5 years", "2 to 5 yrs", "3+ years", "minimum 2 years", "at least 4 years"
EXP_RANGE = re.compile(r"(\d{1,2}(?:\.\d)?)\s*(?:-|–|to)\s*\d{1,2}\s*\+?\s*(?:years?|yrs?)", re.I)
EXP_PLUS = re.compile(r"(?:(?:minimum|min\.?|at least)\s+(?:of\s+)?)?(\d{1,2}(?:\.\d)?)\s*\+?\s*(?:years?|yrs?)(?:\s+of)?(?:\s+[\w-]+){0,3}\s+experience", re.I)
EXP_LOOSE = re.compile(r"(?:experience|exp)[^.\n]{0,20}?(\d{1,2})\s*\+?\s*(?:years?|yrs?)", re.I)
EXP_YRS = re.compile(r"(\d{1,2})\s*(?:-|to)\s*\d{1,2}\s*yrs", re.I)


class _Text(HTMLParser):
    """One pass over a page: its text (no script or style) and the first <title>."""

    def __init__(self, block_end=BLOCK_END, bullet: str = "\n- "):
        super().__init__(convert_charrefs=True)
        self.block_end, self.bullet = block_end, bullet
        self.parts: list[str] = []
        self.title = ""
        self._title: list[str] | None = None
        self._skip = ""

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip = tag
        elif tag == "title" and not self.title:
            self._title = []
        self.parts.append("\n" if tag == "br" else self.bullet if tag == "li" else " ")

    def handle_startendtag(self, tag, attrs):  # <br/>: nothing is opened, so nothing is skipped
        self.parts.append("\n" if tag == "br" else self.bullet if tag == "li" else " ")

    def handle_endtag(self, tag):
        if tag == self._skip:
            self._skip = ""
        elif tag == "title" and self._title is not None:
            self.title, self._title = " ".join("".join(self._title).split()), None
        self.parts.append("\n" if tag in self.block_end else " ")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)
            if self._title is not None:
                self._title.append(data)

    def _gap(self, _data):
        self.parts.append(" ")

    handle_comment = handle_decl = handle_pi = unknown_decl = _gap


def _lines(s: str) -> str:
    lines = [" ".join(ln.split()) for ln in s.splitlines()]
    return "\n".join(ln for ln in lines if ln).strip()


def parse_html(s: str) -> tuple[str, str]:
    """(plain text, page title). Text without any tags is only unescaped."""
    if "<" not in s or ">" not in s:
        return _lines(html.unescape(s)), ""
    parser = _Text()
    try:
        parser.feed(s[:MAX_HTML])
        parser.close()
    except (AssertionError, ValueError):  # badly broken markup: keep what was read
        pass
    return _lines("".join(parser.parts)), parser.title


def html_to_text(s: str) -> str:
    return parse_html(s)[0]


def clean(s: str) -> str:
    return " ".join(html.unescape(s or "").split()).strip()


def location_key(location: str) -> str:
    loc = clean(location).lower()
    if not loc or "remote" in loc:
        return "remote" if "remote" in loc else ""
    city = re.split(r"[,/|(]", loc)[0].strip()
    return CITY_ALIASES.get(city, city)


REGION_ALIASES = {"united states of america": "us", "united states": "us", "usa": "us", "u s a": "us", "u s": "us",
                  "united kingdom": "uk", "u k": "uk"}
NOT_A_REGION = re.compile(r"\b(?:fully|remote|hybrid|anywhere|worldwide|global|wfh|work from home|first|friendly|only|"
                          r"based|within|in|the|or|and)\b")


def remote_key(location: str) -> str:
    """location_key, keeping the country or region of a remote job: "remote:india", "remote:us", plain "remote"."""
    key = location_key(location)
    if key != "remote":
        return key
    loc = " ".join(re.sub(r"[^a-z0-9]+", " ", clean(location).lower()).split())
    for name, short in REGION_ALIASES.items():
        loc = re.sub(rf"\b{name}\b", short, loc)
    words = NOT_A_REGION.sub(" ", loc).split()
    if "india" in words:  # "Remote, Bengaluru, India" is the same posting as "Remote (India)"
        return "remote:india"
    return f"remote:{' '.join(sorted(set(words)))}" if words else "remote"


def company_key(company: str) -> str:
    c = clean(company).lower()
    c = re.sub(r"[.,]|\b(?:pvt|private|ltd|limited|inc|llc|technologies|technology|india)\b", " ", c)
    return " ".join(c.split())


def title_key(title: str) -> str:
    t = clean(title).lower().replace("&", "and")
    t = re.sub(r"[^a-z0-9+#/ ]", " ", t)
    return " ".join(t.split())


def job_id(company: str, title: str, location: str) -> str:
    """SHA-256 of normalised company, title and location (city only, so one job seen on two boards merges; remote
    jobs keep their country)."""
    key = f"{company_key(company)}|{title_key(title)}|{remote_key(location)}"
    return hashlib.sha256(key.encode()).hexdigest()[:32]


def min_experience(text: str) -> float | None:
    for pat in (EXP_RANGE, EXP_PLUS, EXP_LOOSE, EXP_YRS):
        if m := pat.search(text):
            v = float(m.group(1))
            if v <= 40:
                return v
    return None


def normalise(raw: RawJob) -> Candidate:
    title = clean(raw.title)
    company = clean(raw.company)
    location = clean(raw.location)
    text = html_to_text(raw.description or "")
    return Candidate(
        id=job_id(company, title, location), title=title, company=company, location=location, jd_text=text,
        posted_at=raw.posted_at, salary=clean(raw.salary), links=[(raw.source, raw.url.strip())],
        min_experience=min_experience(f"{title}\n{text}"),
    )


def dedupe(cands: list[Candidate]) -> list[Candidate]:
    """Merge candidates with the same id: keep the longest JD and every link."""
    by_id: dict[str, Candidate] = {}
    for c in cands:
        cur = by_id.get(c.id)
        if cur is None:
            by_id[c.id] = c
            continue
        for link in c.links:
            if link not in cur.links:
                cur.links.append(link)
        if len(c.jd_text) > len(cur.jd_text):
            cur.jd_text = c.jd_text
        if cur.min_experience is None:
            cur.min_experience = c.min_experience
        if c.posted_at and (cur.posted_at is None or c.posted_at < cur.posted_at):
            cur.posted_at = c.posted_at
        cur.salary = cur.salary or c.salary
    return list(by_id.values())
