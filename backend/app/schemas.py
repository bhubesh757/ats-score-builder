"""Pydantic models (the source of truth for validating model output) and the plain JSON Schemas sent to Gemini.

Field names match the TypeScript zod schemas the browser already uses, so the JSON shapes are identical.
"""
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator


def _none_to_empty(v: Any) -> Any:
    return "" if v is None else v


def _none_to_list(v: Any) -> Any:
    return [] if v is None else v


Str = Annotated[str, BeforeValidator(_none_to_empty)]
StrList = Annotated[list[str], BeforeValidator(_none_to_list)]


class Link(BaseModel):
    label: Str = ""
    url: Str = ""


class SkillGroup(BaseModel):
    group: Str = ""
    items: StrList = []


class Experience(BaseModel):
    title: Str = ""
    company: Str = ""
    location: str | None = None
    start: Str = ""
    end: Str = ""
    bullets: StrList = []


class Project(BaseModel):
    name: Str = ""
    stack: StrList = []
    url: str | None = None
    bullets: StrList = []


class Education(BaseModel):
    degree: Str = ""
    school: Str = ""
    start: Str = ""
    end: Str = ""
    cgpa: str | None = None


class Resume(BaseModel):
    name: Str = ""
    email: Str = ""
    phone: Str = ""
    links: list[Link] = []
    headline: Str = ""
    summary: Str = ""
    skills: list[SkillGroup] = []
    experience: list[Experience] = []
    projects: list[Project] = []
    education: list[Education] = []
    certifications: StrList = []


def _clamp_weight(v: Any) -> int:
    n = float(v)
    return 3 if n >= 2.5 else 2 if n >= 1.5 else 1


class KeywordSyn(BaseModel):
    term: str
    synonyms: StrList = []
    weight: Annotated[int, BeforeValidator(_clamp_weight)] = 1


class JD(BaseModel):
    title: Str = ""
    company: str | None = None
    seniority: Str = ""
    yearsRequired: float | None = None
    mustHave: StrList = []
    niceToHave: StrList = []
    responsibilities: StrList = []
    keywordsWithSynonyms: list[KeywordSyn] = []


class FitItem(BaseModel):
    requirement: str
    status: Literal["met", "partial", "not_met"]
    evidence: str | None = None


class Fit(BaseModel):
    items: list[FitItem] = []
    titleDomainRelevance: float = 0
    notes: Str = ""

    @field_validator("titleDomainRelevance", mode="before")
    @classmethod
    def _clamp(cls, v: Any) -> float:
        return min(1.0, max(0.0, float(v if v is not None else 0)))


class Change(BaseModel):
    field: Str = ""
    before: Str = ""
    after: Str = ""
    reason: Str = ""


class FixerOutput(BaseModel):
    resume: Resume
    changes: list[Change] = []


# ---------- request / response bodies ----------

MAX_TEXT = 50_000


class _Req(BaseModel):
    model_config = ConfigDict(extra="ignore")
    model: str | None = Field(default=None, max_length=120)


class StructureReq(_Req):
    resumeText: str = Field(min_length=1, max_length=MAX_TEXT)


class JdReq(_Req):
    jdText: str = Field(min_length=1, max_length=MAX_TEXT)


class TestKeyReq(_Req):
    pass


class Ping(BaseModel):
    ok: bool


PING_JSON_SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}


class TestKeyResp(BaseModel):
    ok: bool
    provider: str
    model: str
    keySource: str
    latencyMs: int


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    provider: str | None = Field(default=None, max_length=40)
    model: str | None = Field(default=None, max_length=120)
    target: int | None = Field(default=None, ge=50, le=100)
    apiKey: str | None = Field(default=None, max_length=300)
    keys: dict[str, Annotated[str, Field(max_length=300)]] | None = Field(default=None, max_length=20)


class PackIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    company: str = Field(default="", max_length=200)
    roleTitle: str = Field(default="", max_length=200)
    scoreBefore: int | None = Field(default=None, ge=0, le=100)
    scoreAfter: int | None = Field(default=None, ge=0, le=100)
    data: dict


class AnalyzeReq(_Req):
    resumeText: str = Field(min_length=1, max_length=MAX_TEXT)
    jdText: str = Field(min_length=1, max_length=MAX_TEXT)


class FitReq(_Req):
    resume: Resume
    jd: JD


class MissingKeyword(BaseModel):
    model_config = ConfigDict(extra="ignore")
    term: str
    evidenceInResume: bool = False


class ReportIn(BaseModel):
    """Only the parts of the browser's score report the fixer prompt needs; the rest is ignored."""

    model_config = ConfigDict(extra="ignore")
    missingKeywords: list[MissingKeyword] = []
    topFixes: list[str] = []


class RewriteReq(_Req):
    resume: Resume
    # The guard compares against the user's untouched resume; defaults to `resume` for a first iteration.
    original: Resume | None = None
    jd: JD
    report: ReportIn = ReportIn()
    tickedSkills: list[Annotated[str, Field(max_length=200)]] = Field(default=[], max_length=100)


class Guard(BaseModel):
    ok: bool
    violations: list[str]


class RewriteResp(BaseModel):
    resume: Resume
    changes: list[Change]
    guard: Guard


class AnalyzeResp(BaseModel):
    resume: Resume
    jd: JD
    fit: Fit


# ---------- plain JSON Schemas (type/properties/required/items/enum only) ----------

JS = dict[str, Any]


def _s() -> JS:
    return {"type": "string"}


def _n() -> JS:
    return {"type": "number"}


def _a(items: JS) -> JS:
    return {"type": "array", "items": items}


def _o(properties: dict[str, JS], required: list[str] | None = None) -> JS:
    return {"type": "object", "properties": properties, "required": list(properties) if required is None else required}


RESUME_JSON_SCHEMA: JS = _o({
    "name": _s(), "email": _s(), "phone": _s(),
    "links": _a(_o({"label": _s(), "url": _s()})),
    "headline": _s(), "summary": _s(),
    "skills": _a(_o({"group": _s(), "items": _a(_s())})),
    "experience": _a(_o(
        {"title": _s(), "company": _s(), "location": _s(), "start": _s(), "end": _s(), "bullets": _a(_s())},
        ["title", "company", "start", "end", "bullets"],
    )),
    "projects": _a(_o(
        {"name": _s(), "stack": _a(_s()), "url": _s(), "bullets": _a(_s())},
        ["name", "stack", "bullets"],
    )),
    "education": _a(_o(
        {"degree": _s(), "school": _s(), "start": _s(), "end": _s(), "cgpa": _s()},
        ["degree", "school", "start", "end"],
    )),
    "certifications": _a(_s()),
})

JD_JSON_SCHEMA: JS = _o({
    "title": _s(), "company": _s(), "seniority": _s(), "yearsRequired": _n(),
    "mustHave": _a(_s()), "niceToHave": _a(_s()), "responsibilities": _a(_s()),
    "keywordsWithSynonyms": _a(_o({"term": _s(), "synonyms": _a(_s()), "weight": _n()})),
}, ["title", "seniority", "mustHave", "niceToHave", "responsibilities", "keywordsWithSynonyms"])

FIT_JSON_SCHEMA: JS = _o({
    "items": _a(_o(
        {"requirement": _s(), "status": {"type": "string", "enum": ["met", "partial", "not_met"]}, "evidence": _s()},
        ["requirement", "status"],
    )),
    "titleDomainRelevance": _n(),
    "notes": _s(),
}, ["items", "titleDomainRelevance"])

FIXER_JSON_SCHEMA: JS = _o({
    "resume": RESUME_JSON_SCHEMA,
    "changes": _a(_o({"field": _s(), "before": _s(), "after": _s(), "reason": _s()})),
})


# ---------- outreach (P5): referral email + LinkedIn drafts ----------

LINKEDIN_NOTE_MAX = 300  # LinkedIn's limit for a connection-request note


class EmailDraft(BaseModel):
    subject: Str = ""
    body: Str = ""


class Outreach(BaseModel):
    referralEmail: EmailDraft = EmailDraft()
    linkedinNote: Str = ""
    linkedinMessage: Str = ""


class OutreachReq(_Req):
    resume: Resume
    jd: JD
    company: str | None = Field(default=None, max_length=120)
    referrerName: str | None = Field(default=None, max_length=80)
    jobUrl: str | None = Field(default=None, max_length=500)
    jobId: str | None = Field(default=None, max_length=80)


class OutreachResp(Outreach):
    guard: Guard
    source: Literal["ai", "template"]


OUTREACH_JSON_SCHEMA: JS = _o({
    "referralEmail": _o({"subject": _s(), "body": _s()}),
    "linkedinNote": _s(),
    "linkedinMessage": _s(),
})
