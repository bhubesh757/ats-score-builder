from __future__ import annotations

import asyncio
import hashlib
import json as jsonlib
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol

import httpx

from ..models import JobRadarSettings, RawJob

if TYPE_CHECKING:
    from ..plugins.netguard import SafeHttp

USER_AGENT = "JobRadar/1.0 (+personal job search tool)"


class SourceError(Exception):
    """code: timeout | server | rate_limited | auth | parse | config | not_found | network | blocked | too_large"""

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

    http: SafeHttp | None = None  # the guarded client; built from `transport` when not given
    allowed_hosts: list[str] | None = None  # None: any public host (paste a link, check links)
    max_bytes: int = 25_000_000
    cache: Any = None  # the Store, for requests with a `ttl`
    cache_scope: str = ""  # "plugin id@version": one plugin's cached answers are never given to another

    def client(self) -> SafeHttp:
        if self.http is None:
            from ..plugins.netguard import SafeHttp

            self.http = SafeHttp(self.transport)
        return self.http

    async def get(self, url: str, *, params: dict | None = None, headers: dict | None = None,
                  **kw: Any) -> httpx.Response:
        """GET with retry: timeout/5xx retried 3 times with backoff; 429 and 401/403 are not retried."""
        return await self.send("GET", url, params=params, headers=headers, **kw)

    async def send(self, method: str, url: str, *, params: dict | None = None, headers: dict | None = None,
                   json: Any = None, data: Any = None, ttl: int = 0, retries: int | None = None, **guard: Any) -> httpx.Response:
        """A guarded request with the source error codes. `ttl` seconds: reuse a cached successful answer."""
        h = {"User-Agent": USER_AGENT, **(headers or {})}
        key = ""
        if ttl and self.cache is not None:
            # Headers can hold credentials, so an answer is only reused for a request that sends the same ones.
            sent = hashlib.sha256(jsonlib.dumps(sorted((k.lower(), v) for k, v in h.items())).encode()).hexdigest()
            key = hashlib.sha256(jsonlib.dumps(
                [self.cache_scope, sent, method, url, params, json, data], sort_keys=True).encode()).hexdigest()
            body = self.cache.cache_get(key, ttl)
            if body is not None:
                return httpx.Response(200, content=body, request=httpx.Request(method, url))
        # Only reads are repeated; a POST is sent once.
        retries = (self.retries if method == "GET" else 0) if retries is None else retries
        guard.setdefault("allowed_hosts", self.allowed_hosts)
        guard.setdefault("max_bytes", self.max_bytes)
        delay = 1.0
        for attempt in range(retries + 1):
            try:
                res = await self.client().request(method, url, params=params, headers=h, json=json, data=data,
                                                  timeout=self.timeout, **guard)
            except httpx.TimeoutException:
                err = SourceError("timeout", "request timed out")
            except httpx.HTTPError as e:
                err = SourceError("network", f"network error ({type(e).__name__})")
            except SourceError as e:
                if e.code != "timeout":
                    raise
                err = e
            else:
                if res.is_success:
                    if key:
                        self.cache.cache_put(key, res.content)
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
            if attempt == retries:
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
