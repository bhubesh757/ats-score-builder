"""Deterministic match score (repeatable and free): skills 40, experience 20, title 15, domain 15, company 10.

Thresholds: >= match -> "match", >= review -> "review", else "rejected". A job with a review flag (unknown age,
experience or location, or a stretch on experience) is capped at "review".
"""
from __future__ import annotations

from ...mock_llm import VOCAB
from ...text import match_keyword
from ..models import Candidate, Filters, Requirements
from .filters import ROLE_SYNONYMS, _norm, any_role, company_in

WEIGHTS = {"skills": 40, "experience": 20, "title": 15, "domain": 15, "company": 10}


def _syn(term: str) -> list[str]:
    return VOCAB.get(term, [])


def user_has(term: str, skills: list[str]) -> bool:
    text = ", ".join(skills)
    if match_keyword(text, term, _syn(term)):
        return True
    return any(match_keyword(term, s, _syn(s)) for s in skills)


def job_terms(c: Candidate) -> tuple[list[str], list[str]]:
    r = c.requirements or Requirements()
    must = list(dict.fromkeys(r.must_have))
    nice = [t for t in dict.fromkeys(r.nice_to_have) if t not in must]
    return must, nice


def score_candidate(c: Candidate, f: Filters) -> Candidate:
    if c.decision == "rejected":
        return c
    must, nice = job_terms(c)
    terms = must + nice
    text = f"{c.title}\n{c.jd_text}"
    if terms:
        total = 2 * len(must) + len(nice)
        have = [t for t in terms if user_has(t, f.skills)]
        got = sum(2 if t in must else 1 for t in have)
        skills_pts = round(WEIGHTS["skills"] * got / total) if total else 0
        c.matched = have
        c.missing = [t for t in terms if t not in have]
    else:
        # No JD text (an alert email gives only title, company, place): neutral half points.
        c.matched = [s for s in f.skills if match_keyword(text, s, _syn(s))]
        c.missing = []
        skills_pts = WEIGHTS["skills"] // 2
    if c.min_experience is None:
        exp_pts = 10
    elif c.min_experience <= f.maxMinExperience:
        exp_pts = 20
    elif c.min_experience <= f.stretchExperience:
        exp_pts = 10
    else:
        exp_pts = 0
    if f.roles and any_role(c.title, f.roles):
        title_pts = 15
    else:
        words = set(_norm(c.title).split())
        keys = {w for r in f.roles for p in ROLE_SYNONYMS.get(_norm(r), [_norm(r)]) for w in p.split() if len(w) > 2}
        title_pts = 7 if words & keys else 0
    if c.jd_text.strip():
        hits = sum(1 for s in f.skills if match_keyword(text, s, _syn(s)))
        domain_pts = round(WEIGHTS["domain"] * min(1.0, hits / 4))
    else:
        domain_pts = 7
    if f.companiesAllow:
        company_pts = 10 if company_in(c.company, f.companiesAllow) else 0
    else:
        company_pts = 5
    c.breakdown = {"skills": skills_pts, "experience": exp_pts, "title": title_pts, "domain": domain_pts,
                   "company": company_pts}
    c.score = max(0, min(100, sum(c.breakdown.values())))
    if c.score >= f.thresholds.match and not c.review_flags:
        c.decision = "match"
    elif c.score >= f.thresholds.review:
        c.decision = "review"
    else:
        c.decision, c.reject_reason = "rejected", f"score {c.score} is below {f.thresholds.review}"
    c.reason = match_reason(c)
    return c


def match_reason(c: Candidate) -> str:
    parts = []
    if c.matched:
        parts.append("Matched " + ", ".join(c.matched[:6]))
    if c.missing:
        parts.append("missing " + ", ".join(c.missing[:5]))
    if not c.jd_text.strip():
        parts.append("no JD text in the alert; open the link")
    s = "; ".join(parts) if parts else "No skills found in the JD"
    if c.review_flags and c.decision != "rejected":
        s += f" (review: {', '.join(c.review_flags)})"
    return s
