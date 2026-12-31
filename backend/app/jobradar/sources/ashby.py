"""Ashby public job board API: https://api.ashbyhq.com/posting-api/job-board/{name}"""
from __future__ import annotations

from datetime import datetime

from ..models import RawJob
from .base import SourceContext, SourceError
from .util import parse_time

API = "https://api.ashbyhq.com/posting-api/job-board"


def parse_ashby(data: dict, board: str) -> list[RawJob]:
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise SourceError("parse", f"ashby {board}: unexpected response shape")
    out = []
    for j in data["jobs"]:
        if j.get("isListed") is False or not j.get("jobUrl") or not j.get("title"):
            continue
        loc = j.get("location") or ""
        if j.get("isRemote") and "remote" not in loc.lower():
            loc = f"{loc} (Remote)".strip()
        comp = (j.get("compensation") or {}).get("compensationTierSummary") or ""
        out.append(RawJob(
            source="ashby", url=j["jobUrl"], title=j["title"], company=board, location=loc,
            description=j.get("descriptionPlain") or j.get("descriptionHtml") or "",
            posted_at=parse_time(j.get("publishedAt")), salary=comp, external_id=str(j.get("id", "")),
        ))
    return out


class AshbySource:
    name = "ashby"

    def __init__(self, boards: list[str], ctx: SourceContext):
        self.boards, self.ctx = boards, ctx

    async def fetch(self, since: datetime) -> list[RawJob]:
        out: list[RawJob] = []
        errors = []
        for b in self.boards:
            try:
                out += parse_ashby(await self.ctx.get_json(f"{API}/{b}", params={"includeCompensation": "true"}), b)
            except SourceError as e:
                if e.code in ("rate_limited", "auth"):
                    raise
                errors.append(e)
                self.ctx.warn(f"ashby board {b}: {e.text}")
        if errors and len(errors) == len(self.boards):
            raise errors[0]
        return out
