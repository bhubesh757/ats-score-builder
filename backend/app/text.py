"""Ports of src/score/stem.ts, src/score/keywords.ts and src/lib/resumeText.ts (needed by the guard)."""
import re
from functools import lru_cache

from .schemas import Resume

_SUFFIXES = [
    "ational", "ations", "ation", "ators", "ator", "ating", "ated", "ates", "ate",
    "ments", "ment", "ings", "ing", "ied", "ies", "ers", "er", "ed", "es", "s", "ly",
]


@lru_cache(maxsize=100_000)
def stem(word: str) -> str:
    w = word.lower()
    if len(w) <= 3 or re.search(r"[+#\d]", w):
        return w
    for _ in range(2):  # two passes: "engineering" -> "engineer" -> "engin"
        for suf in _SUFFIXES:
            if not w.endswith(suf) or len(w) - len(suf) < 3:
                continue
            if suf == "s" and re.search(r"(?:ss|us|is)$", w):
                continue
            w = w[: -len(suf)] + "y" if suf in ("ies", "ied") else w[: -len(suf)]
            break
    if len(w) > 3 and w.endswith("e"):
        w = w[:-1]
    return w


def tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:\+\+|#|\+)?", text.lower())


def _joined(tokens) -> str:
    """Tokens hold no spaces, so a substring of this is a contiguous run of whole tokens."""
    return f" {' '.join(tokens)} "


@lru_cache(maxsize=4096)
def _needle(term: str) -> tuple[str, str] | None:
    t = tokenize(term)
    return (_joined(t), _joined(stem(x) for x in t)) if t else None


@lru_cache(maxsize=512)
def _haystack(text: str) -> tuple[str, str]:
    """A text is usually asked about many terms in a row, so it is tokenised once."""
    raw = tokenize(text)
    return _joined(raw), _joined(map(stem, raw))


def first_keyword(text: str, terms: list[str]) -> str | None:
    """The first term found in the text (exact or stemmed contiguous phrase). The text is read once, however many
    terms there are."""
    exact, stemmed = _haystack(text)
    for term in terms:
        n = _needle(term)
        if n and (n[0] in exact or n[1] in stemmed):
            return term
    return None


def match_keyword(text: str, term: str, synonyms: list[str] | None = None) -> bool:
    """Case-insensitive exact or stemmed contiguous-phrase match of the term or any synonym."""
    return first_keyword(text, [term, *(synonyms or [])]) is not None


def resume_to_text(r: Resume) -> str:
    lines: list[str] = []
    if r.name:
        lines.append(r.name)
    if r.headline:
        lines.append(r.headline)
    contact = "  |  ".join(x for x in [r.email, r.phone, *(link.url for link in r.links)] if x)
    if contact:
        lines.append(contact)
    if r.summary:
        lines += ["", "SUMMARY", r.summary]
    if r.skills:
        lines += ["", "SKILLS"]
        for g in r.skills:
            lines.append(f"{g.group}: {', '.join(g.items)}" if g.group else ", ".join(g.items))
    if r.experience:
        lines += ["", "EXPERIENCE"]
        for e in r.experience:
            loc = f" | {e.location}" if e.location else ""
            lines.append(f"{e.title} | {e.company}{loc} | {e.start} - {e.end}")
            lines += [f"- {b}" for b in e.bullets]
    if r.projects:
        lines += ["", "PROJECTS"]
        for p in r.projects:
            stack = f" ({', '.join(p.stack)})" if p.stack else ""
            url = f" {p.url}" if p.url else ""
            lines.append(f"{p.name}{stack}{url}")
            lines += [f"- {b}" for b in p.bullets]
    if r.education:
        lines += ["", "EDUCATION"]
        for e in r.education:
            cgpa = f" | {e.cgpa}" if e.cgpa else ""
            lines.append(f"{e.degree} | {e.school} | {e.start} - {e.end}{cgpa}")
    if r.certifications:
        lines += ["", "CERTIFICATIONS", *(f"- {c}" for c in r.certifications)]
    return "\n".join(lines)
