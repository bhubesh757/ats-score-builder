"""Outreach drafts: a code guard for model output and an honest template used as the fallback (and by the mock provider).

The app never sends anything. These are drafts the user copies into their own mail or LinkedIn.
"""
from .guard import extract_numbers
from .schemas import JD, LINKEDIN_NOTE_MAX, EmailDraft, Outreach, Resume
from .text import match_keyword, resume_to_text


def matched_skills(resume: Resume, jd: JD, limit: int = 3) -> list[str]:
    """Resume skills that the JD asks for, in JD order (must-haves first); falls back to the first resume skills."""
    text = resume_to_text(resume)
    terms = [*jd.mustHave, *(k.term for k in jd.keywordsWithSynonyms), *jd.niceToHave]
    out: list[str] = []
    for t in terms:
        t = t.strip()
        if t and len(t) <= 40 and t.lower() not in (x.lower() for x in out) and match_keyword(text, t):
            out.append(t)
        if len(out) >= limit:
            return out
    for g in resume.skills:
        for s in g.items:
            if s and s.lower() not in (x.lower() for x in out):
                out.append(s)
            if len(out) >= limit:
                return out
    return out


def _join(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _first_name(resume: Resume) -> str:
    parts = resume.name.split()
    if not parts:
        return "[Your name]"
    return parts[0].title() if parts[0].isupper() else parts[0]


def _a(title: str) -> str:
    return f"an {title}" if title[:1].lower() in "aeiou" else f"a {title}"


def _bullet_clause(b: str) -> str:
    b = b.strip().rstrip(".")
    return b[:1].lower() + b[1:] if b else b


def template_outreach(
    resume: Resume, jd: JD, company: str = "", referrer: str = "", job_url: str = "", job_id: str = "",
) -> Outreach:
    """Deterministic drafts built only from the resume and JD."""
    ref = referrer.strip() or "[Referrer name]"
    comp = company.strip() or (jd.company or "").strip() or "[Company]"
    role = jd.title.strip() or "the open role"
    first = _first_name(resume)
    full = resume.name.strip() or "[Your name]"
    if full.isupper():
        full = full.title()
    cur = resume.experience[0] if resume.experience else None
    who = f"working as {_a(cur.title)} at {cur.company}" if cur else (f"working as {_a(resume.headline)}" if resume.headline else "an engineer")
    skills = matched_skills(resume, jd)
    proof = next((b for e in resume.experience for b in e.bullets if b.strip()), "")
    link = job_url.strip() or "[Job link]"
    idpart = f" (job ID {job_id.strip()})" if job_id.strip() else ""

    match_line = f"My background matches what the role asks for: {_join(skills)}." if skills else ""
    proof_line = f"At {cur.company}, I {_bullet_clause(proof)}." if proof and cur else ""
    middle = " ".join(x for x in (match_line, proof_line) if x)
    paragraphs = [
        f"Hi {ref},",
        f"I'm {full}, currently {who}. I'm applying for the {role} role at {comp}{idpart} and would be grateful if you would consider referring me.",
        middle,
        f"The job link is {link}. I've attached my resume tailored to this role, and I'm happy to share anything else that would help.",
        f"Thank you for your time,\n{first}",
    ]
    body = "\n\n".join(p for p in paragraphs if p)

    def note_for(sk: list[str]) -> str:
        mid = f" My background is in {_join(sk)}." if sk else ""
        return f"Hi {ref}, I'm applying for the {role} role at {comp}.{mid} Would you be open to a quick chat or a referral? Thanks, {first}"

    sk = list(skills)
    note = note_for(sk)
    while len(note) > LINKEDIN_NOTE_MAX and sk:
        sk.pop()
        note = note_for(sk)
    note = note[:LINKEDIN_NOTE_MAX]

    message = (
        f"Hi {ref}, thanks for connecting. I'm {full}, currently {who}, and I'm applying for the {role} role at {comp}{idpart}. "
        + (f"The role asks for {_join(skills)}, which is the core of my current work. " if skills else "")
        + (f"Most recently I {_bullet_clause(proof)}. " if proof else "")
        + f"If you think I'd be a fit, would you be willing to refer me? The job link is {link}, and I can send my resume right away. "
        + f"Thank you, {first}"
    )
    return Outreach(
        referralEmail=EmailDraft(subject=f"Referral request: {role} at {comp}", body=body),
        linkedinNote=note,
        linkedinMessage=message,
    )


def check_outreach(resume: Resume, jd: JD, out: Outreach, extra_text: str = "") -> list[str]:
    """Violations in model-written drafts; empty when they are acceptable."""
    v: list[str] = []
    known = set(extract_numbers(resume_to_text(resume)))
    known |= set(extract_numbers(" ".join([
        jd.title, jd.company or "", jd.seniority, *jd.mustHave, *jd.niceToHave, *jd.responsibilities,
        str(jd.yearsRequired or ""), extra_text,
    ])))
    texts = {
        "email subject": out.referralEmail.subject, "email body": out.referralEmail.body,
        "LinkedIn note": out.linkedinNote, "LinkedIn message": out.linkedinMessage,
    }
    for label, t in texts.items():
        if not t.strip():
            v.append(f"The {label} is empty.")
        bad = [n for n in dict.fromkeys(extract_numbers(t)) if n not in known]
        v += [f"New number in the {label} that is not in the resume or JD: {n}" for n in bad]
    if len(out.linkedinNote) > LINKEDIN_NOTE_MAX:
        v.append(f"The LinkedIn note is {len(out.linkedinNote)} characters; the limit is {LINKEDIN_NOTE_MAX}.")
    return v
