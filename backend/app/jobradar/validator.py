"""JD validity, ghost-job, scam red-flag, salary normalization (INR LPA), bucketing, and 'why not higher' engine.

Nothing is silently dropped: every job receives a transparent 0-100% score, an explicit validity state,
a smart bucket, and actionable reasons explaining its placement.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from .models import Filters
from .store import parse_dt

DIRECT_SOURCES = {"greenhouse", "lever", "ashby", "workable", "smartrecruiters", "recruitee", "website_scan"}

# Approximate FX rates for comparing compensation in INR LPA across global/remote boards.
FX_TO_INR = {"INR": 1.0, "USD": 85.0, "EUR": 92.0, "GBP": 108.0}
_CURRENCY_RE = (
    ("INR", re.compile(r"₹|\bINR\b|\bRs\.?(?=[\s\d])|\bLPA\b|\blakhs?\b|\bcrores?\b", re.I)),
    ("USD", re.compile(r"\$|\bUSD\b", re.I)),
    ("EUR", re.compile(r"€|\bEUR\b", re.I)),
    ("GBP", re.compile(r"£|\bGBP\b", re.I)),
)
_NUM_UNIT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(k\b|lpa\b|lakhs?\b|l\b|cr\b|crores?\b|m\b)?", re.I)
_UNIT_MULT = {"k": 1e3, "l": 1e5, "lpa": 1e5, "lakh": 1e5, "lakhs": 1e5, "cr": 1e7, "crore": 1e7, "crores": 1e7, "m": 1e6}

_SCAM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("fee_request", re.compile(r"\b(registration fee|security deposit|pay to apply|processing fee|training fee)\b", re.I)),
    ("messaging_only", re.compile(r"\b(whatsapp only|telegram only|dm on telegram|contact on whatsapp)\b", re.I)),
    ("personal_email", re.compile(r"\b[\w.+-]+@(gmail|yahoo|hotmail|outlook)\.com\b", re.I)),
    ("unrealistic_pay", re.compile(r"\bearn\s+(?:₹|rs\.?|\$)?\s*\d+[k,]?\s*(?:per|a|/)\s*(?:day|week)\b", re.I)),
)

_NON_JOB_CUES = re.compile(
    r"\b(responsibilit|requirement|qualification|what you'?ll|you will|apply|experience|skills|role|about the job|"
    r"what we look for|nice to have|preferred|tech stack|compensation|benefits)\b", re.I
)
_CLOSED_TEXT = re.compile(
    r"\b(this (?:job|position|role|opening) (?:has been|is) (?:filled|closed|expired|no longer available)|"
    r"no longer accepting applications|applications? (?:are )?closed)\b", re.I
)
_AGENCY_CUES = re.compile(
    r"\b(staffing|recruitment agency|manpower|placement services|hiring for our client|confidential client)\b", re.I
)

_WORK_REMOTE = re.compile(r"\b(remote|work from home|wfh|telecommute|anywhere|distributed)\b", re.I)
_WORK_HYBRID = re.compile(r"\bhybrid\b", re.I)
_WORK_ONSITE = re.compile(r"\b(on-?site|in-?office|work from office|wfo)\b", re.I)


def detect_work_mode(location: str, jd_text: str = "") -> str:
    loc = (location or "").lower()
    if _WORK_HYBRID.search(loc):
        return "hybrid"
    if _WORK_REMOTE.search(loc):
        return "remote"
    if _WORK_ONSITE.search(loc):
        return "onsite"
    snippet = (jd_text or "")[:1200].lower()
    if _WORK_HYBRID.search(snippet):
        return "hybrid"
    if re.search(r"\b(100%\s*remote|fully\s*remote|remote\s*first|remote\s*role|work\s*from\s*home)\b", snippet):
        return "remote"
    if _WORK_ONSITE.search(snippet):
        return "onsite"
    return "unknown"


def normalize_salary_lpa(raw: str) -> str:
    """Best-effort display string normalized to INR LPA (e.g. '₹18–26 LPA', '≈ ₹42.5 LPA (USD)')."""
    text = (raw or "").strip()[:200]
    if not text:
        return ""
    currency = next((code for code, pat in _CURRENCY_RE if pat.search(text)), "")
    if not currency:
        return ""
    found = [(float(n.replace(",", "")), _UNIT_MULT.get(u.lower(), 0)) for n, u in _NUM_UNIT.findall(text)]
    found = [(n, u) for n, u in found if n > 0]
    if not found:
        return ""
    shared_unit = max((u for _, u in found), default=0)
    vals = []
    for n, u in found[:2]:
        v = n * (u or (shared_unit if n < 1000 else 0) or 1)
        if re.search(r"(?:/|per|a)\s*month|monthly", text, re.I):
            v *= 12
        elif re.search(r"(?:/|per|an)\s*hour|hourly", text, re.I):
            v *= 2080
        vals.append(v)
    inr_lpa = [round(v * FX_TO_INR[currency] / 1e5, 1) for v in vals]
    # Filter obvious parsing garbage (e.g. "5 years" or tiny numbers)
    if max(inr_lpa) < 0.5 or max(inr_lpa) > 500:
        return ""
    lo, hi = min(inr_lpa), max(inr_lpa)
    fmt = lambda x: f"{int(x)}" if x == int(x) else f"{x:.1f}"
    body = f"₹{fmt(lo)} LPA" if lo == hi else f"₹{fmt(lo)}–{fmt(hi)} LPA"
    return body if currency == "INR" else f"≈ {body} ({currency})"


def detect_scam_flags(text: str) -> list[str]:
    flags: list[str] = []
    labels = {
        "fee_request": "Asks for a fee or deposit",
        "messaging_only": "WhatsApp/Telegram-only contact",
        "personal_email": "Uses a personal email address",
        "unrealistic_pay": "Unrealistic short-term pay claim",
    }
    sample = (text or "")[:8000]
    for key, pat in _SCAM_PATTERNS:
        if pat.search(sample):
            flags.append(labels[key])
    return flags


def is_direct_apply(sources: list[str]) -> bool:
    return any(s.lower() in DIRECT_SOURCES for s in sources)


def validate_and_classify(
    job: dict[str, Any],
    filters: Filters,
    now: datetime,
    *,
    valid_through: str | None = None,
    match_cutoff: int = 75,
    good_cutoff: int = 50,
    stretch_cutoff: int = 30,
) -> dict[str, Any]:
    """Compute validity, bucket, ghost risk, scam flags, normalized salary, work mode, and improvement hints."""
    title = (job.get("title") or "").strip()
    company = (job.get("company") or "").strip()
    location = (job.get("location") or "").strip()
    jd_text = (job.get("jd_text") or "").strip()
    salary_raw = (job.get("salary") or "").strip()
    score = int(job.get("score") or 0)
    decision = job.get("decision") or "review"
    reject_reason = (job.get("reject_reason") or "").strip()
    closed = bool(job.get("closed"))
    min_exp = job.get("min_experience")
    missing = list(job.get("missing") or [])
    links = job.get("links") or []
    sources = list(dict.fromkeys(x.get("source", "") for x in links if x.get("source")))
    posted = parse_dt(job.get("posted_at"))
    first_seen = parse_dt(job.get("first_seen_at"))
    ref_date = posted or first_seen
    age_days = max(0, int((now - ref_date).total_seconds() // 86400)) if ref_date else None
    words = len(jd_text.split())
    combined = f"{title}\n{company}\n{jd_text}"

    checks: list[dict[str, str]] = []
    warnings: list[str] = []
    errors: list[str] = []
    ghost = 0

    # 1. Link & closed status
    if closed:
        errors.append("Posting appears closed (404/410)")
        checks.append({"status": "error", "code": "closed", "label": "Posting link returned closed / gone"})
    elif links:
        checks.append({"status": "ok", "code": "link", "label": f"Active link across {len(sources)} source(s)"})
    else:
        warnings.append("No apply link")
        checks.append({"status": "warn", "code": "no_link", "label": "No apply link captured"})

    # 2. Schema validThrough expiry
    vt = parse_dt(valid_through) if valid_through else None
    if vt and vt < now:
        errors.append(f"Expired on {vt.date().isoformat()}")
        checks.append({"status": "error", "code": "expired", "label": f"validThrough expired on {vt.date().isoformat()}"})

    # 3. Closed phrase inside JD text
    if jd_text and _CLOSED_TEXT.search(jd_text[:2500]):
        errors.append("JD states posting is closed/filled")
        checks.append({"status": "error", "code": "closed_text", "label": "JD text says position is closed or filled"})

    # 4. JD completeness & job-page check
    needs_jd = False
    if not jd_text or words < 25:
        needs_jd = True
        warnings.append("Missing full JD (stub/alert)")
        checks.append({"status": "warn", "code": "stub_jd", "label": f"Short or missing JD ({words} words) — open link to verify"})
    else:
        cue_hits = len(set(m.group(0).lower() for m in _NON_JOB_CUES.finditer(jd_text[:6000])))
        if cue_hits < 2 and words < 120:
            errors.append("Not a job posting (missing role cues)")
            checks.append({"status": "error", "code": "non_job", "label": "Looks like a blog/info page rather than a job posting"})
        else:
            checks.append({"status": "ok", "code": "jd_ok", "label": f"Valid job description ({words} words)"})

    # 5. Blocked phrases / company
    blocked_hit = None
    low_comb = combined.lower()
    for bw in filters.blockWords:
        if bw.strip() and bw.strip().lower() in low_comb:
            blocked_hit = bw.strip()
            break
    if blocked_hit:
        errors.append(f"Blocked phrase: '{blocked_hit}'")
        checks.append({"status": "error", "code": "blocked", "label": f"Matches blocked phrase: '{blocked_hit}'"})

    # 6. Scam / red-flag detection
    scam_flags = detect_scam_flags(combined)
    for sf in scam_flags:
        errors.append(sf)
        checks.append({"status": "error", "code": "scam", "label": f"Red flag: {sf}"})

    # 7. Agency / staffing notice
    is_agency = bool(_AGENCY_CUES.search(combined[:3000]))
    if is_agency:
        ghost += 15
        warnings.append("Third-party staffing/agency listing")
        checks.append({"status": "warn", "code": "agency", "label": "Mentions staffing/recruitment agency"})

    # 8. Ghost-job & freshness scoring
    direct = is_direct_apply(sources)
    if direct:
        checks.append({"status": "ok", "code": "direct", "label": "Direct company/ATS source verified"})
    else:
        ghost += 15
    if age_days is None:
        ghost += 20
        warnings.append("Posted date unknown")
        checks.append({"status": "warn", "code": "no_date", "label": "Posted date not provided"})
    elif age_days > 45:
        ghost += 50
        warnings.append(f"Likely ghost job (open {age_days} days)")
        checks.append({"status": "warn", "code": "stale", "label": f"Open {age_days} days — high ghost-job risk"})
    elif age_days > 30:
        ghost += 35
        warnings.append(f"Aging listing ({age_days} days old)")
        checks.append({"status": "warn", "code": "aging", "label": f"Open {age_days} days — verify still hiring"})
    elif age_days <= 1:
        checks.append({"status": "ok", "code": "fresh", "label": "Fresh listing (posted within 24–48h)"})
    else:
        checks.append({"status": "ok", "code": "recent", "label": f"Posted {age_days} days ago"})

    if not salary_raw:
        ghost += 10
        checks.append({"status": "warn", "code": "no_salary", "label": "Salary range unlisted"})
    ghost = max(0, min(100, ghost))

    # 9. Experience alignment check
    if min_exp is not None:
        if min_exp <= filters.maxMinExperience:
            checks.append({"status": "ok", "code": "exp_ok", "label": f"Experience fits ({min_exp:g}+ yrs ≤ {filters.maxMinExperience:g})"})
        elif min_exp <= filters.stretchExperience:
            warnings.append(f"Stretch: asks {min_exp:g}+ yrs")
            checks.append({"status": "warn", "code": "exp_stretch", "label": f"Stretch experience: asks {min_exp:g}+ yrs (your max {filters.maxMinExperience:g})"})
        else:
            warnings.append(f"High experience: {min_exp:g}+ yrs")
            checks.append({"status": "warn", "code": "exp_high", "label": f"Asks {min_exp:g}+ yrs (above stretch limit {filters.stretchExperience:g})"})

    # Determine validity state
    if errors:
        validity = "invalid"
        validity_reason = errors[0]
    elif needs_jd:
        validity = "needs_jd"
        validity_reason = "Alert/stub only — open link for full JD"
    elif warnings:
        validity = "caution"
        validity_reason = warnings[0]
    else:
        validity = "valid"
        validity_reason = "Verified JD matching checks"

    # Bucket assignment: NEVER hides any job
    if validity == "invalid":
        bucket = "invalid"
    elif validity == "needs_jd":
        bucket = "needs_jd"
    elif score >= match_cutoff:
        bucket = "strong"
    elif score >= good_cutoff:
        bucket = "good"
    elif score >= stretch_cutoff:
        bucket = "stretch"
    else:
        bucket = "low"

    # Actionable "Why not higher?" hints
    why_not_higher: list[str] = []
    if bucket != "strong":
        if missing:
            why_not_higher.append(f"Add or highlight: {', '.join(missing[:3])}")
        if min_exp is not None and min_exp > filters.maxMinExperience:
            why_not_higher.append(f"Asks {min_exp:g}+ yrs (above your {filters.maxMinExperience:g} yr preference)")
        if decision == "rejected" and reject_reason:
            why_not_higher.append(f"Filter note: {reject_reason}")
        if needs_jd:
            why_not_higher.append("Missing full JD text — scan this link to score skills accurately")
        if age_days is not None and age_days > 30:
            why_not_higher.append(f"Listing is {age_days} days old — check company site first")
        if not why_not_higher and score < match_cutoff:
            why_not_higher.append(f"{match_cutoff - score}% below Strong Match threshold")

    date_group = ref_date.date().isoformat() if ref_date else "unknown"
    return {
        "validity": validity,
        "validityReason": validity_reason,
        "bucket": bucket,
        "checks": checks[:10],
        "ghostScore": ghost,
        "scamFlags": scam_flags,
        "isAgency": is_agency,
        "directApply": direct,
        "workMode": detect_work_mode(location, jd_text),
        "salaryLpa": normalize_salary_lpa(salary_raw),
        "whyNotHigher": why_not_higher[:4],
        "dateGroup": date_group,
        "ageDays": age_days,
    }


# The text checks cost about 4 ms a job (9 s for 2,000 jobs on a small server), so each result is remembered until
# something it was computed from changes. One entry per job.
_CACHE: dict[str, tuple[tuple, dict[str, Any]]] = {}
_INPUTS = ("title", "company", "location", "jd_text", "salary", "score", "decision", "reject_reason", "closed",
           "min_experience", "posted_at", "first_seen_at")


def validate_cached(job: dict[str, Any], filters: Filters, now: datetime) -> dict[str, Any]:
    """validate_and_classify, computed again only when the job, the filters or the job's age in days changed."""
    ref = parse_dt(job.get("posted_at")) or parse_dt(job.get("first_seen_at"))
    key = (
        hash(tuple(job.get(k) for k in _INPUTS)),
        hash(tuple(job.get("missing") or ())),
        hash(tuple(x.get("source") for x in job.get("links") or ())),
        filters.model_dump_json(),
        max(0, int((now - ref).total_seconds() // 86400)) if ref else None,
    )
    hit = _CACHE.get(job["id"])
    if hit is None or hit[0] != key:
        hit = _CACHE[job["id"]] = (key, validate_and_classify(job, filters, now))
    return hit[1]

