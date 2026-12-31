"""Rule filters, run before scoring, in the design's order:
blocked company or word, age, location, role, experience, allowed company.

A failed rule rejects the job and records which rule did it ("why rejected"). A rule that can't be checked
(no posted date, no experience in the JD, no location) adds a review flag instead: such a job can reach "review"
but never "match".
"""
from __future__ import annotations

import re
from datetime import datetime

from ...text import match_keyword
from ..models import Candidate, Filters
from .normalise import company_key

INDIAN_CITIES = {
    "bengaluru", "bangalore", "hyderabad", "chennai", "pune", "mumbai", "navi mumbai", "delhi", "new delhi", "gurugram",
    "gurgaon", "noida", "kolkata", "ahmedabad", "kochi", "coimbatore", "thiruvananthapuram", "trivandrum", "jaipur",
    "indore", "chandigarh", "mysuru", "mysore", "nagpur", "vadodara", "bhubaneswar", "visakhapatnam", "madurai",
    "telangana", "karnataka", "tamil nadu", "maharashtra", "kerala", "haryana", "uttar pradesh", "west bengal",
}

ROLE_SYNONYMS: dict[str, list[str]] = {
    "sre": ["site reliability", "reliability engineer", "sre"],
    "sde": ["software development engineer", "software engineer", "sde", "software developer", "backend engineer",
            "backend developer"],
    "ai engineer": ["ai engineer", "ai/ml engineer", "ml engineer", "machine learning engineer", "llm engineer",
                    "applied ai", "ai developer"],
    "genai engineer": ["genai", "gen ai", "generative ai", "llm engineer"],
    "python developer": ["python developer", "python engineer", "python"],
    "devops engineer": ["devops", "platform engineer"],
}


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9/+ ]", " ", s.lower()).split())


def role_matches(title: str, role: str) -> bool:
    t = f" {_norm(title)} "
    for phrase in ROLE_SYNONYMS.get(_norm(role), [_norm(role)]):
        if f" {phrase} " in t or (len(phrase) > 4 and phrase in t):
            return True
    return False


def any_role(title: str, roles: list[str]) -> bool:
    return not roles or any(role_matches(title, r) for r in roles)


def location_ok(location: str, allowed: list[str]) -> bool | None:
    """True / False, or None when the job has no location to check."""
    if not allowed:
        return True
    loc = location.lower()
    if not loc.strip():
        return None
    for a in allowed:
        al = a.lower().strip()
        if not al:
            continue
        if "remote" in al:
            if "remote" in loc and ("india" in loc or re.fullmatch(r"\W*(?:fully\s+)?remote\W*", loc)):
                return True
            continue
        if al in loc:
            return True
        if al == "india" and any(c in loc for c in INDIAN_CITIES):
            return True
    return False


def company_in(company: str, names: list[str]) -> bool:
    ck = company_key(company)
    for n in names:
        nk = company_key(n)
        if nk and (ck == nk or re.search(rf"\b{re.escape(nk)}\b", ck)):
            return True
    return False


def apply_filters(c: Candidate, f: Filters, now: datetime) -> Candidate:
    """Sets c.decision='rejected' + c.reject_reason, or adds review flags. Returns c."""
    c.review_flags = []

    def reject(reason: str) -> Candidate:
        c.decision, c.reject_reason = "rejected", reason
        return c

    if company_in(c.company, f.companiesBlock):
        return reject(f"blocked company: {c.company}")
    hay = f"{c.title}\n{c.jd_text}"
    for w in f.blockWords:
        if w and match_keyword(hay, w):
            return reject(f"blocked word: {w}")
    if c.posted_at is None:
        c.review_flags.append("posted date unknown")
    else:
        age = (now - c.posted_at).total_seconds() / 86400
        if age > f.maxAgeDays:
            return reject(f"posted {int(age)} days ago (limit {f.maxAgeDays})")
    loc = location_ok(c.location, f.locations)
    if loc is False:
        return reject(f"location {c.location} is not in {', '.join(f.locations)}")
    if loc is None:
        c.review_flags.append("location unknown")
    if not any_role(c.title, f.roles):
        return reject("title is not one of your roles")
    if c.min_experience is None:
        c.review_flags.append("experience not stated")
    elif c.min_experience > f.stretchExperience:
        return reject(f"asks {c.min_experience:g}+ years (your stretch limit is {f.stretchExperience:g})")
    elif c.min_experience > f.maxMinExperience:
        c.review_flags.append(f"stretch: asks {c.min_experience:g} years")
    if f.companiesAllow and not company_in(c.company, f.companiesAllow):
        return reject("company is not in your allow list")
    c.decision, c.reject_reason = "review", ""
    return c
