"""Runs the agent workflow once: creates the run, takes the database lock, records sources, steps and logs.

Run lifecycle: queued -> running -> success | partial | failed; a scheduled tick while another run is active
is recorded as skipped; a run cut off by a restart becomes interrupted on the next start.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

import httpx

from ..config import Settings
from ..llm import LLMClient, make_client, provider_configured
from .models import JobRadarSettings
from .pipeline.agents import AgentContext, default_agents, run_workflow
from .sources.base import Source, SourceContext, build_sources
from .store import LockBusy, Store, utcnow

log = logging.getLogger("ats.jobradar")


def secrets_from(app: Settings) -> dict[str, str]:
    return {k: v for k, v in {
        "ADZUNA_APP_ID": app.ADZUNA_APP_ID, "ADZUNA_APP_KEY": app.ADZUNA_APP_KEY,
        "GMAIL_ACCESS_TOKEN": app.GMAIL_ACCESS_TOKEN,
    }.items() if v}


SavedKey = tuple[str, str | None, str]  # (provider id, model or None, plain key)


def client_from_saved(app: Settings, saved: SavedKey, transport=None) -> tuple[LLMClient, str]:
    """A client on the user's saved key (from Preferences), with the same automatic model fallback as the ATS app."""
    from ..llm import FallbackLLM
    from ..providers import get_provider, make_provider_client, openrouter_model

    pid, model, key = saved
    p = get_provider(app, pid)
    if p is None:
        raise ValueError(f"unknown provider {pid}")
    chosen = (model or p.default_model).strip()
    if p.id == "openrouter":
        chosen = openrouter_model(chosen)
    elif p.kind == "gemini":
        chosen = chosen.removeprefix("google/").removeprefix("models/")
    models = [chosen] + ([m for m in p.fallback_models if m != chosen][: app.MAX_FALLBACKS] if app.MODEL_FALLBACK else [])
    quick = app.model_copy(update={"REQUEST_TIMEOUT": min(app.REQUEST_TIMEOUT, app.FALLBACK_TIMEOUT)})
    clients = [make_provider_client(quick if i < len(models) - 1 else app, p, m, key, transport=transport)
               for i, m in enumerate(models)]
    return (FallbackLLM(clients) if len(clients) > 1 else clients[0]), f"{p.id}/{chosen}"


def llm_for(app: Settings) -> tuple[LLMClient | None, str]:
    """The one LLM client every agent in a run shares (same provider and model as the ATS app)."""
    if not provider_configured(app):
        return None, "none"
    client = make_client(app, None)
    return client, getattr(client, "model", app.LLM_PROVIDER)


class Runner:
    def __init__(
        self, store: Store, app: Settings, *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        now: Callable[[], datetime] = utcnow,
        sources_factory: Callable[[JobRadarSettings, SourceContext], list[Source]] | None = None,
        llm_factory: Callable[[Settings], tuple[LLMClient | None, str]] | None = None,
        key_lookup: Callable[[], Awaitable[SavedKey | None]] | None = None,
    ):
        self.store, self.app = store, app
        self.transport, self.sleep, self.now = transport, sleep, now
        self.sources_factory = sources_factory or build_sources
        self.llm_factory = llm_factory or llm_for
        # Set by the app: returns the user's saved key (Preferences), which Job Radar prefers over a server key.
        self.key_lookup = key_lookup
        self.llm_provider = app.LLM_PROVIDER  # provider id of the client llm() last returned (for status)
        self.tasks: set[asyncio.Task] = set()

    async def llm(self) -> tuple[LLMClient | None, str]:
        if self.key_lookup is not None:
            try:
                saved = await self.key_lookup()
            except Exception as e:  # noqa: BLE001 - storage down: fall back to the server's own key
                log.warning("jobradar: saved key lookup failed type=%s", type(e).__name__)
                saved = None
            if saved:
                try:
                    client, model = client_from_saved(self.app, saved, self.transport)
                    self.llm_provider = saved[0]
                    return client, model
                except Exception as e:  # noqa: BLE001 - e.g. a provider no longer offered: use the server key
                    log.warning("jobradar: saved key unusable type=%s", type(e).__name__)
        self.llm_provider = self.app.LLM_PROVIDER
        return self.llm_factory(self.app)

    def begin(self, trigger: str) -> int:
        """Creates the run and takes the lock. Raises LockBusy (the run is recorded as skipped)."""
        run_id = self.store.create_run(trigger, "queued", self.now())
        try:
            self.store.take_lock(run_id, self.now())
        except LockBusy:
            self.store.update_run(run_id, status="skipped", finished_at=self.now(), error="another run is active")
            raise
        return run_id

    def start_background(self, trigger: str) -> int:
        run_id = self.begin(trigger)
        task = asyncio.get_running_loop().create_task(self.execute(run_id))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return run_id

    async def run_once(self, trigger: str = "manual") -> int:
        run_id = self.begin(trigger)
        await self.execute(run_id)
        return run_id

    async def execute(self, run_id: int) -> None:
        store, now = self.store, self.now()
        settings = store.get_settings()
        store.update_run(run_id, status="running", started_at=now)
        store.purge_logs(30, now)

        def write_log(level: str, stage: str, message: str, source: str = "") -> None:
            store.add_log(run_id, level, stage, message, source, self.now())

        try:
            llm, model = await self.llm()
            ctx_src = SourceContext(transport=self.transport, sleep=self.sleep, secrets=secrets_from(self.app),
                                    warn=lambda m: write_log("warning", "fetch", m))
            sources = self.sources_factory(settings, ctx_src)
            write_log("info", "run", f"started; {len(sources)} sources; model {model}")
            if not sources:
                store.update_run(run_id, status="failed", finished_at=self.now(), error="no sources are turned on")
                write_log("error", "run", "no sources are turned on")
                return
            last_ok = store.last_success_at()
            floor = now - timedelta(days=settings.filters.maxAgeDays)
            since = (last_ok - timedelta(days=1)) if last_ok and last_ok - timedelta(days=1) > floor else floor
            ctx = AgentContext(store=store, run_id=run_id, settings=settings, now=now, llm=llm, model=model,
                               log=write_log)
            await run_workflow(ctx, default_agents(sources), [since])
            failed = sum(1 for r in ctx.source_results if r["status"] == "failed")
            status = "failed" if failed == len(ctx.source_results) else "partial" if failed else "success"
            store.update_run(run_id, status=status, finished_at=self.now(), fetched=ctx.counts.get("fetched", 0),
                             new_jobs=ctx.counts.get("new_jobs", 0), matched=ctx.counts.get("matched", 0),
                             error="all sources failed" if status == "failed" else "")
            write_log("info", "run", f"{status}: {ctx.counts.get('new_jobs', 0)} new, "
                                     f"{ctx.counts.get('matched', 0)} matched, {ctx.llm_calls} model calls")
        except Exception as e:
            log.error("job radar run failed type=%s", type(e).__name__)
            write_log("error", "run", f"pipeline error: {type(e).__name__}")
            store.update_run(run_id, status="failed", finished_at=self.now(), error=f"pipeline error: {type(e).__name__}")
        finally:
            store.release_lock(run_id)
