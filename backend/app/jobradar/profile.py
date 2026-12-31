"""Profile agent: reads a resume and suggests the skills list and years of experience for the filters."""
from __future__ import annotations

import re
from datetime import date

from .. import mock_llm
from ..llm import LLMClient, LLMError
from ..schemas import Resume

_YEAR = re.compile(r"(19|20)\d{2}")


def years_of_experience(r: Resume, today: date | None = None) -> float | None:
    today = today or date.today()
    months = 0
    for e in r.experience:
        s = _YEAR.search(e.start or "")
        if not s:
            continue
        end = today.year if (not e.end or "present" in e.end.lower()) else int(_YEAR.search(e.end).group(0)) if _YEAR.search(e.end) else today.year
        months += max(0, (end - int(s.group(0))) * 12)
    return round(months / 12, 1) if months else None


def skills_of(r: Resume) -> list[str]:
    out: list[str] = []
    for g in r.skills:
        out += [i.strip() for i in g.items if i.strip()]
    return list(dict.fromkeys(out))[:40]


async def profile_from_resume(llm: LLMClient | None, resume_text: str, structure) -> dict:
    resume: Resume | None = None
    if llm is not None:
        try:
            resume = await structure(llm, resume_text)
        except (LLMError, ValueError):
            resume = None
    if resume is None:
        resume = mock_llm.structure(resume_text)
    return {"skills": skills_of(resume), "years": years_of_experience(resume)}
