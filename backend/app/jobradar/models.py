"""Plain data types and the settings schema (camelCase, like the rest of the ATS API)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Decision = Literal["match", "review", "rejected"]
JobStatus = Literal[
    "new", "shortlisted", "dismissed", "sent_to_applyforge", "applied", "assessment", "interview", "offer", "rejected",
]
RunStatus = Literal["queued", "running", "success", "partial", "failed", "interrupted", "skipped"]

# Allowed moves for a job's status. A run never changes a status you set.
TRANSITIONS: dict[str, set[str]] = {
    "new": {"shortlisted", "dismissed"},
    "dismissed": {"new"},
    "shortlisted": {"new", "dismissed", "sent_to_applyforge"},
    "sent_to_applyforge": {"applied", "shortlisted"},
    "applied": {"assessment", "interview", "rejected"},
    "assessment": {"interview", "rejected"},
    "interview": {"offer", "rejected"},
    "offer": set(),
    "rejected": set(),
}


@dataclass
class RawJob:
    """What a source returns, before normalising."""
    source: str
    url: str
    title: str
    company: str = ""
    location: str = ""
    description: str = ""  # plain text or HTML
    posted_at: datetime | None = None
    salary: str = ""
    external_id: str = ""


@dataclass
class Requirements:
    must_have: list[str] = field(default_factory=list)
    nice_to_have: list[str] = field(default_factory=list)
    min_experience: float | None = None
    from_llm: bool = False

    def to_dict(self) -> dict:
        return {"mustHave": self.must_have, "niceToHave": self.nice_to_have, "minExperience": self.min_experience,
                "fromLlm": self.from_llm}

    @classmethod
    def from_dict(cls, d: dict | None) -> Requirements | None:
        if not d:
            return None
        return cls(list(d.get("mustHave") or []), list(d.get("niceToHave") or []), d.get("minExperience"),
                   bool(d.get("fromLlm")))


@dataclass
class Candidate:
    """One normalised job moving through the pipeline."""
    id: str
    title: str
    company: str
    location: str
    jd_text: str
    posted_at: datetime | None
    salary: str
    links: list[tuple[str, str]]  # (source, url)
    min_experience: float | None = None
    requirements: Requirements | None = None
    decision: Decision = "review"
    reject_reason: str = ""
    score: int = 0
    breakdown: dict[str, int] = field(default_factory=dict)
    matched: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    reason: str = ""
    review_flags: list[str] = field(default_factory=list)  # why it can't be a "match" yet (unknown age, ...)
    tags: list[str] = field(default_factory=list)  # labels from custom steps, shown in the reason

    @property
    def sources(self) -> list[str]:
        return list(dict.fromkeys(s for s, _ in self.links))


# ---------- settings ----------

class _M(BaseModel):
    model_config = ConfigDict(extra="ignore")


def _clean_list(v):
    if v is None:
        return []
    if isinstance(v, str):
        v = v.replace("\n", ",").split(",")
    return [str(x).strip() for x in v if str(x).strip()][:200]


class Thresholds(_M):
    match: int = Field(70, ge=0, le=100)
    review: int = Field(50, ge=0, le=100)


class Filters(_M):
    roles: list[str] = ["SRE", "SDE", "AI Engineer", "GenAI Engineer", "Python Developer"]
    maxMinExperience: float = Field(2, ge=0, le=40)
    stretchExperience: float = Field(3, ge=0, le=40)
    locations: list[str] = ["India", "Remote India"]
    companiesAllow: list[str] = []
    companiesBlock: list[str] = ["Accenture"]
    blockWords: list[str] = ["campus only", "final year students"]
    maxAgeDays: int = Field(3, ge=1, le=60)
    skills: list[str] = ["Python", "PowerShell", "MCP", "REST API", "LangChain", "LangGraph"]
    thresholds: Thresholds = Thresholds()

    @field_validator("roles", "locations", "companiesAllow", "companiesBlock", "blockWords", "skills", mode="before")
    @classmethod
    def _lists(cls, v):
        return _clean_list(v)


class AdzunaSettings(_M):
    enabled: bool = False
    country: str = Field("in", pattern=r"^[a-z]{2}$")
    what: str = Field("python developer", max_length=200)
    where: str = Field("India", max_length=100)
    maxDaysOld: int = Field(3, ge=1, le=60)
    pages: int = Field(1, ge=1, le=5)


class GmailSettings(_M):
    enabled: bool = False
    query: str = Field(
        "from:(jobalerts-noreply@linkedin.com OR jobs-noreply@linkedin.com OR naukrialerts@naukri.com OR info@naukri.com)",
        max_length=500,
    )


class SamplesSettings(_M):
    enabled: bool = False  # made-up jobs: only for demos and tests; real installs use real sources


class Sources(_M):
    samples: SamplesSettings = SamplesSettings()
    greenhouse: list[str] = []
    lever: list[str] = []
    ashby: list[str] = []
    adzuna: AdzunaSettings = AdzunaSettings()
    gmail: GmailSettings = GmailSettings()

    @field_validator("greenhouse", "lever", "ashby", mode="before")
    @classmethod
    def _slugs(cls, v):
        out = _clean_list(v)
        for s in out:
            if not all(c.isalnum() or c in "-_." for c in s):
                raise ValueError(f"invalid board name: {s!r}")
        return out


class Schedule(_M):
    hours: list[int] = [0, 6, 12, 18]
    timezone: str = "Asia/Kolkata"

    @field_validator("hours")
    @classmethod
    def _hours(cls, v):
        hs = sorted({int(h) for h in v})
        if not hs or any(h < 0 or h > 23 for h in hs):
            raise ValueError("hours must be 1-24 values between 0 and 23")
        return hs

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v):
        from zoneinfo import ZoneInfo

        try:
            ZoneInfo(v)
        except Exception:
            raise ValueError(f"unknown timezone {v!r}") from None
        return v


class LlmSettings(_M):
    maxCallsPerRun: int = Field(40, ge=0, le=500)
    triageReview: bool = True


class JobRadarSettings(_M):
    filters: Filters = Filters()
    sources: Sources = Sources()
    schedule: Schedule = Schedule()
    llm: LlmSettings = LlmSettings()
