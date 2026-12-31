from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

import httpx

from ..models import JobRadarSettings, RawJob

USER_AGENT = "JobRadar/1.0 (+personal job search tool)"


class SourceError(Exception):
    """code: timeout | server | rate_limited | auth | parse | config | not_found | network"""

    def __init__(self, code: str, text: str):
        super().__init__(text)
        self.code, self.text = code, text


@dataclass
class SourceContext:
    transport: httpx.AsyncBaseTransport | None = None
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    timeout: float = 20.0
    retries: int = 3
    secrets: dict[str, str] = field(default_factory=dict)  # never logged
    warn: Callable[[str], None] = lambda _m: None  # per-item problems (e.g. one email that won't parse)

    async def get(self, url: str, *, params: dict | None = None, headers: dict | None = None) -> httpx.Response:
        """GET with retry: timeout/5xx retried 3 times with backoff; 429 and 401/403 are not retried."""
        h = {"User-Agent": USER_AGENT, **(headers or {})}
        delay = 1.0
        for attempt in range(self.retries + 1):
            try:
                async with httpx.AsyncClient(transport=self.transport, timeout=self.timeout, follow_redirects=True) as c:
                    res = await c.get(url, params=params, headers=h)
            except httpx.TimeoutException:
                err = SourceError("timeout", "request timed out")
            except httpx.HTTPError as e:
                err = SourceError("network", f"network error ({type(e).__name__})")
            else:
                if res.is_success:
                    return res
                if res.status_code == 429:
                    raise SourceError("rate_limited", "429 rate limit; source paused until the next run")
                if res.status_code in (401, 403):
                    raise SourceError("auth", f"{res.status_code}: access refused; reconnect this source")
                if res.status_code == 404:
                    raise SourceError("not_found", "404: board or feed not found; check the name in settings")
                if res.status_code < 500:
                    raise SourceError("http", f"HTTP {res.status_code}")
                err = SourceError("server", f"HTTP {res.status_code}")
            if attempt == self.retries:
                raise err
            await self.sleep(delay)
            delay *= 2
        raise SourceError("network", "unreachable")  # pragma: no cover

    async def get_json(self, url: str, **kw: Any) -> Any:
        res = await self.get(url, **kw)
        try:
            return res.json()
        except ValueError:
            raise SourceError("parse", "response was not valid JSON") from None


class Source(Protocol):
    name: str

    async def fetch(self, since: datetime) -> Iterable[RawJob]: ...


def build_sources(settings: JobRadarSettings, ctx: SourceContext) -> list[Source]:
    from .adzuna import AdzunaSource
    from .ashby import AshbySource
    from .gmail_alerts import GmailAlertsSource
    from .greenhouse import GreenhouseSource
    from .lever import LeverSource
    from .samples import SampleSource

    s = settings.sources
    out: list[Source] = []
    if s.samples.enabled:
        out.append(SampleSource())
    if s.greenhouse:
        out.append(GreenhouseSource(s.greenhouse, ctx))
    if s.lever:
        out.append(LeverSource(s.lever, ctx))
    if s.ashby:
        out.append(AshbySource(s.ashby, ctx))
    if s.adzuna.enabled:
        out.append(AdzunaSource(s.adzuna, ctx))
    if s.gmail.enabled:
        out.append(GmailAlertsSource(s.gmail.query, ctx))
    return out
