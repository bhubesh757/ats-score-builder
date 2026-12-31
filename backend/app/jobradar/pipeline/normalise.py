"""Normalise raw jobs: plain text, tidy fields, stable id, experience from the JD."""
from __future__ import annotations

import hashlib
import html
import re

from ..models import Candidate, RawJob

TAGS = re.compile(r"<[^>]+>")
CITY_ALIASES = {"bangalore": "bengaluru", "gurgaon": "gurugram", "bombay": "mumbai", "madras": "chennai",
                "new delhi": "delhi", "trivandrum": "thiruvananthapuram"}
# "2-5 years", "2 to 5 yrs", "3+ years", "minimum 2 years", "at least 4 years"
EXP_RANGE = re.compile(r"(\d{1,2}(?:\.\d)?)\s*(?:-|–|to)\s*\d{1,2}\s*\+?\s*(?:years?|yrs?)", re.I)
EXP_PLUS = re.compile(r"(?:(?:minimum|min\.?|at least)\s+(?:of\s+)?)?(\d{1,2}(?:\.\d)?)\s*\+?\s*(?:years?|yrs?)(?:\s+of)?(?:\s+[\w-]+){0,3}\s+experience", re.I)
EXP_LOOSE = re.compile(r"(?:experience|exp)[^.\n]{0,20}?(\d{1,2})\s*\+?\s*(?:years?|yrs?)", re.I)
EXP_YRS = re.compile(r"(\d{1,2})\s*(?:-|to)\s*\d{1,2}\s*yrs", re.I)


def html_to_text(s: str) -> str:
    if "<" in s and ">" in s:
        s = re.sub(r"<br\s*/?>|</(?:p|div|li|h\d|tr|ul|ol)>", "\n", s, flags=re.I)
        s = re.sub(r"<li[^>]*>", "\n- ", s, flags=re.I)
        s = TAGS.sub(" ", s)
    s = html.unescape(s)
    lines = [" ".join(ln.split()) for ln in s.splitlines()]
    return "\n".join(ln for ln in lines if ln).strip()


def clean(s: str) -> str:
    return " ".join(html.unescape(s or "").split()).strip()


def location_key(location: str) -> str:
    loc = clean(location).lower()
    if not loc or "remote" in loc:
        return "remote" if "remote" in loc else ""
    city = re.split(r"[,/|(]", loc)[0].strip()
    return CITY_ALIASES.get(city, city)


def company_key(company: str) -> str:
    c = clean(company).lower()
    c = re.sub(r"[.,]|\b(?:pvt|private|ltd|limited|inc|llc|technologies|technology|india)\b", " ", c)
    return " ".join(c.split())


def title_key(title: str) -> str:
    t = clean(title).lower().replace("&", "and")
    t = re.sub(r"[^a-z0-9+#/ ]", " ", t)
    return " ".join(t.split())


def job_id(company: str, title: str, location: str) -> str:
    """SHA-256 of normalised company, title and location (city only, so one job seen on two boards merges)."""
    key = f"{company_key(company)}|{title_key(title)}|{location_key(location)}"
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
