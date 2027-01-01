"""Rule filters, run before scoring, in the design's order:
blocked company or word, age, location, role, experience, allowed company.

A failed rule rejects the job and records which rule did it ("why rejected"). A rule that can't be checked
(no posted date, no experience in the JD, no location) adds a review flag instead: such a job can reach "review"
but never "match".
"""
from __future__ import annotations

import re
from datetime import datetime

from ...text import first_keyword
from ..models import Candidate, Filters
from .normalise import company_key

INDIAN_CITIES = {
    "bengaluru", "bangalore", "hyderabad", "chennai", "pune", "mumbai", "navi mumbai", "delhi", "new delhi", "gurugram",
    "gurgaon", "noida", "kolkata", "ahmedabad", "kochi", "coimbatore", "thiruvananthapuram", "trivandrum", "jaipur",
    "indore", "chandigarh", "mysuru", "mysore", "nagpur", "vadodara", "bhubaneswar", "visakhapatnam", "madurai",
    "telangana", "karnataka", "tamil nadu", "maharashtra", "kerala", "haryana", "uttar pradesh", "west bengal",
}

ROLE_SYNONYMS: dict[str, list[str]] = {
    "sre": ["site reliability", "reliability engineer", "sre", "production engineer"],
    "sde": ["software development engineer", "software engineer", "sde", "software developer", "backend engineer",
            "backend developer", "full stack", "fullstack"],
    "software engineer": ["software engineer", "software developer", "sde", "software development engineer",
                          "backend engineer", "full stack", "fullstack", "application engineer"],
    "backend engineer": ["backend engineer", "backend developer", "back-end engineer", "back end engineer",
                         "api engineer", "server engineer", "software engineer"],
    "frontend engineer": ["frontend engineer", "frontend developer", "front-end engineer", "front end engineer",
                          "ui engineer", "react developer"],
    "full stack engineer": ["full stack", "fullstack", "full-stack", "software engineer"],
    "ai engineer": ["ai engineer", "ai/ml engineer", "ml engineer", "machine learning engineer", "llm engineer",
                    "applied ai", "ai developer", "generative ai", "genai"],
    "genai engineer": ["genai", "gen ai", "generative ai", "llm engineer", "ai engineer", "applied ai"],
    "ml engineer": ["ml engineer", "machine learning engineer", "ai/ml engineer", "applied scientist", "ai engineer"],
    "data engineer": ["data engineer", "analytics engineer", "etl developer", "data platform"],
    "python developer": ["python developer", "python engineer", "python"],
    "devops engineer": ["devops", "platform engineer", "cloud engineer", "infrastructure engineer", "sre"],
    "cloud engineer": ["cloud engineer", "aws engineer", "azure engineer", "gcp engineer", "devops", "platform engineer"],
    "platform engineer": ["platform engineer", "devops", "infrastructure engineer", "sre"],
    "qa engineer": ["qa engineer", "quality assurance", "sdet", "test engineer", "automation engineer"],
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


def _has_word(text: str, phrase: str) -> bool:
    """`phrase` in `text` as whole words, so "india" is not found in "indiana"."""
    return phrase in text and re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", text) is not None


GLOBAL_REMOTE = re.compile(r"\b(?:worldwide|anywhere|global|international|apac|wfh|work from home)\b")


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
            if "remote" in loc and (
                _has_word(loc, "india")
                or re.fullmatch(r"\W*(?:fully\s+)?remote\W*", loc)
                or GLOBAL_REMOTE.search(loc)
                or any(_has_word(loc, c) for c in INDIAN_CITIES)
            ):
                return True
            if "work from home" in loc or "wfh" in loc:
                return True
            continue
        if _has_word(loc, al):
            return True
        if al == "india" and any(_has_word(loc, c) for c in INDIAN_CITIES):
            return True
    return False


def company_in(company: str, names: list[str]) -> bool:
    ck = company_key(company)
    for n in names:
        nk = company_key(n)
        if nk and (ck == nk or re.search(rf"\b{re.escape(nk)}\b", ck)):
            return True
    return False


# Each check returns the reason to reject, or None, and may add a review flag.

def check_block(c: Candidate, f: Filters, now: datetime) -> str | None:
    if company_in(c.company, f.companiesBlock):
        return f"blocked company: {c.company}"
    word = first_keyword(f"{c.title}\n{c.jd_text}", f.blockWords) if f.blockWords else None
    return f"blocked word: {word}" if word else None


def check_age(c: Candidate, f: Filters, now: datetime) -> str | None:
    if c.posted_at is None:
        c.review_flags.append("posted date unknown")
        return None
    age = (now - c.posted_at).total_seconds() / 86400
    return f"posted {int(age)} days ago (limit {f.maxAgeDays})" if age > f.maxAgeDays else None


def check_location(c: Candidate, f: Filters, now: datetime) -> str | None:
    loc = location_ok(c.location, f.locations)
    if loc is False:
        return f"location {c.location} is not in {', '.join(f.locations)}"
    if loc is None:
        c.review_flags.append("location unknown")
    return None


def check_role(c: Candidate, f: Filters, now: datetime) -> str | None:
    return None if any_role(c.title, f.roles) else "title is not one of your roles"


def check_experience(c: Candidate, f: Filters, now: datetime) -> str | None:
    if c.min_experience is None:
        c.review_flags.append("experience not stated")
    elif c.min_experience > f.stretchExperience:
        return f"asks {c.min_experience:g}+ years (your stretch limit is {f.stretchExperience:g})"
    elif c.min_experience > f.maxMinExperience:
        c.review_flags.append(f"stretch: asks {c.min_experience:g} years")
    return None


def check_allow(c: Candidate, f: Filters, now: datetime) -> str | None:
    if f.companiesAllow and not company_in(c.company, f.companiesAllow):
        return "company is not in your allow list"
    return None


CHECKS = (check_block, check_age, check_location, check_role, check_experience, check_allow)
# Flags the checks above add; a later re-check removes them before running again.
CHECK_FLAGS = ("posted date unknown", "location unknown", "experience not stated", "stretch:")


def run_checks(c: Candidate, f: Filters, now: datetime, checks=CHECKS) -> bool:
    """Runs the checks in order; on the first failure rejects the job. True when it passed."""
    for check in checks:
        reason = check(c, f, now)
        if reason:
            c.decision, c.reject_reason = "rejected", reason
            return False
    return True


def apply_filters(c: Candidate, f: Filters, now: datetime) -> Candidate:
    """Sets c.decision='rejected' + c.reject_reason, or adds review flags. Returns c."""
    c.review_flags = []
    if run_checks(c, f, now):
        c.decision, c.reject_reason = "review", ""
    return c
