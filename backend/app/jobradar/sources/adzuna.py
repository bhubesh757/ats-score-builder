"""Adzuna search API (needs ADZUNA_APP_ID and ADZUNA_APP_KEY; show "Jobs by Adzuna" where results appear).

Free tier is small (a third-party guide says about 1,000 calls a month), so `pages` defaults to 1 per run.
"""
from __future__ import annotations

from datetime import datetime

from ..models import AdzunaSettings, RawJob
from .base import SourceContext, SourceError
from .util import parse_time

API = "https://api.adzuna.com/v1/api/jobs"


def parse_adzuna(data: dict) -> list[RawJob]:
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise SourceError("parse", "adzuna: unexpected response shape")
    out = []
    for r in data["results"]:
        url = r.get("redirect_url")
        if not url or not r.get("title"):
            continue
        lo, hi = r.get("salary_min"), r.get("salary_max")
        salary = f"{int(lo):,}-{int(hi):,}" if lo and hi else ""
        out.append(RawJob(
            source="adzuna", url=url, title=r["title"],
            company=((r.get("company") or {}).get("display_name") or "").strip(),
            location=((r.get("location") or {}).get("display_name") or "").strip(),
            description=r.get("description") or "", posted_at=parse_time(r.get("created")),
            salary=salary, external_id=str(r.get("id", "")),
        ))
    return out


class AdzunaSource:
    name = "adzuna"

    def __init__(self, cfg: AdzunaSettings, ctx: SourceContext):
        self.cfg, self.ctx = cfg, ctx

    async def fetch(self, since: datetime) -> list[RawJob]:
        app_id, app_key = self.ctx.secrets.get("ADZUNA_APP_ID"), self.ctx.secrets.get("ADZUNA_APP_KEY")
        if not app_id or not app_key:
            raise SourceError("config", "Adzuna is on but ADZUNA_APP_ID / ADZUNA_APP_KEY are not set on the server")
        out: list[RawJob] = []
        for page in range(1, self.cfg.pages + 1):
            data = await self.ctx.get_json(f"{API}/{self.cfg.country}/search/{page}", params={
                "app_id": app_id, "app_key": app_key, "results_per_page": 50, "what": self.cfg.what,
                "where": self.cfg.where, "max_days_old": self.cfg.maxDaysOld, "content-type": "application/json",
            })
            batch = parse_adzuna(data)
            out += batch
            if len(batch) < 50:
                break
        return out
