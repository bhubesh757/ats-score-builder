"""Context engineering: send each model call only what it needs, compactly.

- clean_text: normalises whitespace in pasted resume/JD text and caps its length (pasted JDs often carry pages of
  blank lines, tabs and non-breaking spaces that cost tokens and add nothing).
- prune: drops empty values (None, "", [], {}) from the JSON put in a prompt.
- resume_for_model: the resume without contact details (email, phone, links). The model never needs them to judge
  fit or rewrite bullets, so they are not sent to the provider at all; restore_contact puts the originals back.
"""
import re
from typing import Any

from .schemas import Resume

MAX_RESUME_CHARS = 20_000
MAX_JD_CHARS = 12_000
CONTACT_FIELDS = ("email", "phone", "links")

_SPACES = re.compile(r"[ \t\u00a0\u2000-\u200b\u202f\u205f\u3000]+")


def clean_text(text: str, limit: int) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [_SPACES.sub(" ", line).strip() for line in text.split("\n")]
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if len(out) > limit:
        cut = out.rfind("\n", 0, limit)
        out = out[: cut if cut > limit * 0.8 else limit].rstrip() + "\n[…truncated]"
    return out


def prune(v: Any) -> Any:
    if isinstance(v, dict):
        d = {k: prune(x) for k, x in v.items()}
        return {k: x for k, x in d.items() if x not in (None, "", [], {})}
    if isinstance(v, list):
        items = [prune(x) for x in v]
        return [x for x in items if x not in (None, "", [], {})]
    return v


def resume_for_model(resume: Resume) -> dict:
    return prune(resume.model_dump(mode="json", exclude_none=True, exclude=set(CONTACT_FIELDS)))


def restore_contact(rewritten: Resume, original: Resume) -> Resume:
    return rewritten.model_copy(update={f: getattr(original, f) for f in CONTACT_FIELDS})
