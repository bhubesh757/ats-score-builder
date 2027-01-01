"""Lever public postings API: https://api.lever.co/v0/postings/{company}?mode=json"""
from __future__ import annotations

from datetime import UTC, datetime

from ..models import RawJob
from .base import SourceContext, SourceError

API = "https://api.lever.co/v0/postings"


def parse_lever(data: list, company: str) -> list[RawJob]:
    if not isinstance(data, list):
        raise SourceError("parse", f"lever {company}: unexpected response shape")
    out = []
    for p in data:
        if not p.get("hostedUrl") or not p.get("text"):
            continue
        parts = [p.get("descriptionPlain") or p.get("description") or ""]
        for lst in p.get("lists") or []:
            parts.append(f"{lst.get('text', '')}\n{lst.get('content', '')}")
        parts.append(p.get("additionalPlain") or "")
        created = p.get("createdAt")
        out.append(RawJob(
            source="lever", url=p["hostedUrl"], title=p["text"], company=company,
            location=((p.get("categories") or {}).get("location") or "").strip(),
            description="\n".join(x for x in parts if x),
            posted_at=datetime.fromtimestamp(created / 1000, UTC) if isinstance(created, (int, float)) else None,
            external_id=str(p.get("id", "")),
        ))
    return out


class LeverSource:
    name = "lever"

    def __init__(self, companies: list[str], ctx: SourceContext):
        self.companies, self.ctx = companies, ctx

    async def fetch(self, since: datetime) -> list[RawJob]:
        out: list[RawJob] = []
        errors = []
        for c in self.companies:
            try:
                out += parse_lever(await self.ctx.get_json(f"{API}/{c}", params={"mode": "json"}), c)
            except SourceError as e:
                if e.code in ("rate_limited", "auth"):
                    raise
                errors.append(e)
                self.ctx.warn(f"lever company {c}: {e.text}")
        if errors and len(errors) == len(self.companies):
            raise errors[0]
        return out
