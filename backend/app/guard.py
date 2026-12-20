"""Fabrication guard: port of src/fix/fabricationGuard.ts (spec section 6 rules 1-3)."""
import re
from collections.abc import Callable
from dataclasses import dataclass

from .schemas import Resume
from .text import match_keyword, resume_to_text


@dataclass
class GuardResult:
    ok: bool
    violations: list[str]


# Standalone numeric tokens only: the lookbehind rejects digits glued to a word (K8s, S3, EC2, Python3, OAuth2).
_NUM_RE = re.compile(r"(?<![A-Za-z0-9_])(\d[\d,]*(?:\.\d+)?)\s*([kKmMbB](?![A-Za-z0-9_]))?")


def _fmt(v: float) -> str:
    v = round(v * 1e6) / 1e6
    return str(int(v)) if v == int(v) else repr(v)


def extract_numbers(text: str) -> list[str]:
    """Numeric values found in text; "28 %"/"28%" and "12k"/"12,000" are normalised; "$3M", "30+", "1.5" work."""
    out: list[str] = []
    for m in _NUM_RE.finditer(text):
        try:
            v = float(m.group(1).replace(",", "").rstrip("."))
        except ValueError:
            continue
        u = (m.group(2) or "").lower()
        v *= {"k": 1e3, "m": 1e6, "b": 1e9}.get(u, 1)
        out.append(_fmt(v))
    return out


def _norm(s: str) -> str:
    s = re.sub(r"[.,;:]+$", "", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def _norm_date(s: str) -> str:
    s = re.sub(r"\b(current|now|ongoing|today)\b", "present", _norm(s), count=1)
    return re.sub(r"\s*[–—-]\s*", "-", s)


def _strings(r: Resume) -> list[str]:
    out = [f"{r.name} {r.headline} {r.summary}"]
    out += [i for g in r.skills for i in g.items]
    for e in r.experience:
        out += [e.title, e.company, e.location or "", e.start, e.end, *e.bullets]
    for p in r.projects:
        out += [p.name, *p.stack, p.url or "", *p.bullets]
    for e in r.education:
        out += [e.degree, e.school, e.start, e.end, e.cgpa or ""]
    out += [*r.certifications, r.email, r.phone, *(link.url for link in r.links)]
    return out


def _compare(label: str, inp: list[str], out: list[str], fn: Callable[[str], str], violations: list[str]) -> None:
    # Keep the first original-cased spelling of each normalised value so messages show the real name.
    a: dict[str, str] = {}
    b: dict[str, str] = {}
    for s in inp:
        if fn(s):
            a.setdefault(fn(s), s.strip())
    for s in out:
        if fn(s):
            b.setdefault(fn(s), s.strip())
    for k, orig in b.items():
        if k not in a:
            violations.append(f'New {label} not in the original resume: "{orig}"')
    for k, orig in a.items():
        if k not in b:
            violations.append(f'Original {label} missing from the rewrite: "{orig}"')


def _all_skills(r: Resume) -> list[str]:
    return [*(i for g in r.skills for i in g.items), *(s for p in r.projects for s in p.stack)]


def check_fabrication(
    original: Resume,
    output: Resume,
    ticked_skills: list[str] | None = None,
    synonyms: list | None = None,
) -> GuardResult:
    """Skills are allowed if: in the input skills/stacks, ticked, a synonym of one of those, or stated in the original text.

    `synonyms` items need `.term` and `.synonyms` (the JD's keywordsWithSynonyms).
    """
    ticked_skills = ticked_skills or []
    synonyms = synonyms or []
    violations: list[str] = []

    # Rule 1: numbers
    known = {n for s in _strings(original) for n in extract_numbers(s)}
    bad: list[str] = []
    for s in _strings(output):
        for n in extract_numbers(s):
            if n not in known and n not in bad:
                bad.append(n)
    violations += [f"New number not in the original resume: {n}" for n in bad]

    # Rule 2: identity sets
    eo, en = original.experience, output.experience
    _compare("employer", [e.company for e in eo], [e.company for e in en], _norm, violations)
    _compare("job title", [e.title for e in eo], [e.title for e in en], _norm, violations)
    _compare(
        "date",
        [*(d for e in eo for d in (e.start, e.end)), *(d for e in original.education for d in (e.start, e.end))],
        [*(d for e in en for d in (e.start, e.end)), *(d for e in output.education for d in (e.start, e.end))],
        _norm_date, violations,
    )
    _compare("school", [e.school for e in original.education], [e.school for e in output.education], _norm, violations)
    _compare("degree", [e.degree for e in original.education], [e.degree for e in output.education], _norm, violations)
    _compare("certification", original.certifications, output.certifications, _norm, violations)
    _compare("project", [p.name for p in original.projects], [p.name for p in output.projects], _norm, violations)
    _compare("link", [link.url for link in original.links], [link.url for link in output.links], _norm, violations)
    for f in ("name", "email", "phone"):
        if _norm(getattr(original, f)) != _norm(getattr(output, f)):
            violations.append(f'Contact field "{f}" was changed.')

    # Rule 3: skills
    allowed = [*_all_skills(original), *ticked_skills]
    original_text = resume_to_text(original)
    seen: set[str] = set()
    for skill in (s.strip() for s in _all_skills(output)):
        if not skill or skill in seen:
            continue
        seen.add(skill)
        if any(_norm(a) == _norm(skill) for a in allowed):
            continue
        related = [
            x for g in synonyms
            if any(_norm(y) == _norm(skill) for y in [g.term, *g.synonyms])
            for x in [g.term, *g.synonyms]
        ]
        if any(_norm(a) == _norm(x) for a in allowed for x in related):
            continue
        if match_keyword(original_text, skill):
            continue
        violations.append(f'Skill not in the original resume or the confirmed list: "{skill}"')

    return GuardResult(ok=not violations, violations=violations)
