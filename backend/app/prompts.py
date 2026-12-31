import json
from dataclasses import dataclass, field

from .context import MAX_JD_CHARS, MAX_RESUME_CHARS, clean_text, prune, resume_for_model
from .schemas import JD, Resume

SYSTEM_RULES = """You are an ATS and resume analysis engine. Output JSON only, matching the schema.
Never invent facts. Use only information present in the provided resume text.
If something is unclear or absent, say so in the notes field instead of guessing."""


@dataclass
class Prompt:
    system: str
    prompt: str


def _j(v) -> str:
    """Compact JSON like JS JSON.stringify (no spaces, non-ASCII kept)."""
    return json.dumps(v, separators=(",", ":"), ensure_ascii=False)


def resume_to_json_prompt(resume_text: str) -> Prompt:
    """P1: resume text to JSON."""
    return Prompt(SYSTEM_RULES, f'''Convert this resume text into the Resume schema. Preserve wording exactly. Do not summarise or fix anything.

RESUME TEXT:
"""
{clean_text(resume_text, MAX_RESUME_CHARS)}
"""''')


def jd_analysis_prompt(jd_text: str) -> Prompt:
    """P2: JD analysis."""
    return Prompt(SYSTEM_RULES, f'''From this job description extract: title, seniority, years required, must-have and nice-to-have skills, responsibilities. For each important keyword give 1-4 synonyms and a weight 1-3 (3 = explicitly required).
Keywords must be short skills, tools or domain terms (for example "Kubernetes", "design systems"), not full sentences.

JOB DESCRIPTION:
"""
{clean_text(jd_text, MAX_JD_CHARS)}
"""''')


def requirements_fit_prompt(resume: Resume, jd: JD) -> Prompt:
    """P3: requirements fit (also returns a 0-1 title/domain relevance)."""
    return Prompt(SYSTEM_RULES, f'''For each must-have in JD.mustHave, return `met | partial | not_met` and quote the exact resume line that supports it, or null. Do not infer beyond the text.
Also return titleDomainRelevance: a number from 0 to 1 for how similar the candidate's job titles and domain are to the JD title "{jd.title}" and responsibilities.

JD.mustHave:
{_j(jd.mustHave)}

JD.title: {jd.title}
JD.responsibilities: {_j(jd.responsibilities)}

RESUME (JSON, contact details omitted):
{_j(resume_for_model(resume))}''')


@dataclass
class FixerContext:
    resume: Resume
    jd: JD
    missing: list[dict] = field(default_factory=list)
    top_fixes: list[str] = field(default_factory=list)
    ticked_skills: list[str] = field(default_factory=list)
    violations: list[str] = field(default_factory=list)


def fixer_prompt(ctx: FixerContext) -> Prompt:
    """P4: fixer."""
    violations = ""
    if ctx.violations:
        joined = "\n- ".join(ctx.violations)
        violations = f"\n\nYOUR PREVIOUS REWRITE WAS REJECTED by the fabrication guard for these reasons. Fix them and do not repeat them:\n- {joined}"
    return Prompt(SYSTEM_RULES, f'''Rewrite the resume JSON to better match this JD. Allowed: rephrase, reorder, trim, add keywords that the resume already supports. Forbidden: new employers, titles, dates, numbers, skills, certifications. Keep it to one page of content. Return the full Resume JSON plus a `changes` array of `{{field, before, after, reason}}`.

Extra rules enforced by code (a rewrite that breaks them is rejected):
- Every number or percentage you write must already appear in the input resume. Do not compute new years of experience.
- Employers, job titles, dates, schools, degrees, certifications, project names and links must stay exactly as in the input.
- Skills may only come from the input skills, the CONFIRMED SKILLS list, or a plain synonym of one of them.

JD (JSON):
{_j(prune(ctx.jd.model_dump(mode="json", exclude_none=True)))}

KEYWORDS STILL MISSING (evidenceInResume=true means the resume supports it in meaning, so you may phrase it using JD terminology; false means do NOT add it):
{_j(ctx.missing)}

SCORER SUGGESTIONS:
{_j(ctx.top_fixes)}

CONFIRMED SKILLS (the user says they truly have these; you may add them to skills and use them in wording):
{_j(ctx.ticked_skills)}

INPUT RESUME (JSON; email, phone and links are omitted on purpose and restored by code: return them empty):
{_j(resume_for_model(ctx.resume))}{violations}''')


def outreach_prompt(
    resume: Resume, jd: JD, company: str, referrer: str, job_url: str, job_id: str, violations: list[str] | None = None,
) -> Prompt:
    """P5: referral request email + LinkedIn connection note + LinkedIn message, written as the candidate."""
    retry = ""
    if violations:
        joined = "\n- ".join(violations)
        retry = f"\n\nYOUR PREVIOUS DRAFTS WERE REJECTED for these reasons. Fix them:\n- {joined}"
    return Prompt(SYSTEM_RULES, f'''Write three short outreach drafts that the candidate will send themselves to ask an employee for a referral for this role.
Write in the first person as the candidate, plain and polite, with no flattery or cliches.

1. referralEmail: subject and body. Body 90-160 words: greeting to the referrer, who the candidate is (current title and employer from the resume), the role and company, two or three concrete matches between the resume and the JD, a clear ask for a referral, a thank-you and the candidate's first name.
2. linkedinNote: a connection-request note of at most 280 characters.
3. linkedinMessage: a LinkedIn message of 60-120 words for after they connect.

Rules enforced by code (drafts that break them are rejected):
- Use only facts from the resume. Never invent experience, employers, numbers, skills or a past connection with the referrer.
- Every number you write must already appear in the resume or the JD.
- linkedinNote must be 300 characters or fewer.
- If the referrer name is empty, write "[Referrer name]". If the job link is empty, write "[Job link]".

ROLE: {jd.title}
COMPANY: {company or "[Company]"}
REFERRER NAME: {referrer}
JOB LINK: {job_url}
JOB ID: {job_id}

JD (JSON):
{_j(prune(jd.model_dump(mode="json", exclude_none=True, exclude={"keywordsWithSynonyms"})))}

RESUME (JSON, contact details omitted):
{_j(resume_for_model(resume))}{retry}''')
