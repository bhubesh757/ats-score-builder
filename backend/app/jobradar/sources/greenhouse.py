"""Greenhouse public job board API: https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"""
from __future__ import annotations

import html
from datetime import datetime

from ..models import RawJob
from .base import SourceContext, SourceError
from .util import parse_time

API = "https://boards-api.greenhouse.io/v1/boards"


def parse_greenhouse(data: dict, board: str) -> list[RawJob]:
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise SourceError("parse", f"greenhouse {board}: unexpected response shape")
    out = []
    for j in data["jobs"]:
        if not j.get("absolute_url") or not j.get("title"):
            continue
        out.append(RawJob(
            source="greenhouse", url=j["absolute_url"], title=j["title"],
            company=(j.get("company_name") or board).strip(),
            location=((j.get("location") or {}).get("name") or "").strip(),
            description=html.unescape(j.get("content") or ""),  # Greenhouse sends escaped HTML
            posted_at=parse_time(j.get("first_published") or j.get("updated_at")),
            external_id=str(j.get("id", "")),
        ))
    return out


class GreenhouseSource:
    name = "greenhouse"

    def __init__(self, boards: list[str], ctx: SourceContext):
        self.boards, self.ctx = boards, ctx

    async def fetch(self, since: datetime) -> list[RawJob]:
        out: list[RawJob] = []
        errors: list[SourceError] = []
        for b in self.boards:
            try:
                out += parse_greenhouse(await self.ctx.get_json(f"{API}/{b}/jobs", params={"content": "true"}), b)
            except SourceError as e:
                if e.code in ("rate_limited", "auth"):
                    raise
                errors.append(e)
                self.ctx.warn(f"greenhouse board {b}: {e.text}")
        if errors and not out and len(errors) == len(self.boards):
            raise errors[0]
        return out
