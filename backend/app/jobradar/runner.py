"""Runs the agent workflow once: creates the run, takes the database lock, records sources, steps and logs.

Run lifecycle: queued -> running -> success | partial | failed; a scheduled tick while another run is active
is recorded as skipped; a run cut off by a restart becomes interrupted on the next start.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

import httpx

from ..config import Settings
from ..llm import LLMClient, make_client, provider_configured
from ..store import KeyBox
from .flows import Flow, PluginInstance, merged_filters
from .models import Candidate, JobRadarSettings, LlmSettings, RawJob
from .pipeline.agents import AgentContext, FetchAgent, NormaliseAgent, run_workflow, triage_reserve
from .plugins import registry
from .plugins.base import Plugin, PluginContext
from .plugins.netguard import SafeHttp
from .plugins.schema import with_defaults
from .plugins.secrets import SecretStore, redact
from .sources.base import Source, SourceContext, SourceError
from .store import LockBusy, Store, utcnow

log = logging.getLogger("ats.jobradar")


def secrets_from(app: Settings) -> dict[str, str]:
    return {k: v for k, v in {
        "ADZUNA_APP_ID": app.ADZUNA_APP_ID, "ADZUNA_APP_KEY": app.ADZUNA_APP_KEY,
        "GMAIL_ACCESS_TOKEN": app.GMAIL_ACCESS_TOKEN,
        "JOOBLE_API_KEY": app.JOOBLE_API_KEY, "JSEARCH_API_KEY": app.JSEARCH_API_KEY,
    }.items() if v}


SOURCE_TIMEOUT, PARALLEL_SOURCES = 180.0, 6
CUSTOM_MAX_BYTES = 5_000_000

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
        self.sources_factory = sources_factory  # test seam: replaces a flow's sources when given
        self.resolver = None  # test seam: fake DNS
        self.secrets = SecretStore(store, KeyBox(app.SETTINGS_SECRET))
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

    # ---------- what a plugin gets ----------

    def safe_http(self, transport=None) -> SafeHttp:
        return SafeHttp(transport or self.transport, self.resolver,
                        allow_private=self.app.JOBRADAR_ALLOW_PRIVATE_NETWORKS, allow_http=self.app.JOBRADAR_ALLOW_HTTP)

    def plugin_secrets(self, plugin: Plugin) -> dict[str, str]:
        """This plugin's saved secrets, with the server's environment as the fallback."""
        env = {name: getattr(self.app, key) for name, key in plugin.env.items() if getattr(self.app, key, "")}
        return {**env, **self.secrets.values(plugin.manifest.id)}

    def plugin_context(
        self, plugin: Plugin, *, instance_id: str, log: Callable[[str, str], None], agent: AgentContext | None = None,
        secrets: dict[str, str] | None = None, transport=None, flow_id: str = "default", preview: bool = False,
        send: bool = False, cache: bool = True,
    ) -> PluginContext:
        values = self.plugin_secrets(plugin) if secrets is None else secrets
        src = SourceContext(transport=transport or self.transport, sleep=self.sleep, cache=self.store if cache else None,
                            cache_scope=f"{plugin.manifest.id}@{plugin.manifest.version}",
                            allowed_hosts=list(plugin.manifest.network))
        src.http = self.safe_http(transport)
        if plugin.manifest.origin == "custom":
            src.max_bytes = CUSTOM_MAX_BYTES

        def safe_log(level: str, message: str) -> None:
            log(level, redact(message, [*values.values(), *src.secrets.values()]))

        def warn(message: str) -> None:
            safe_log("warning", message)

        src.warn = warn
        return PluginContext(source=src, http=src.http, secrets=values, agent=agent, log=safe_log, warn=warn,
                             now=self.now(), instance_id=instance_id, preview=preview, send=send, flow_id=flow_id,
                             app=self.app)

    def failure(self, e: Exception, ctx: PluginContext | None) -> tuple[str, str]:
        """(code, text) for a plugin that raised; secrets never get into the text."""
        secrets = [*ctx.secrets.values(), *ctx.source.secrets.values()] if ctx else []
        if isinstance(e, SourceError):
            return e.code, redact(e.text, secrets)
        kind = getattr(e, "kind", None)  # a model error
        if kind:
            return "llm", f"the model call failed ({kind})"
        return "error", f"unexpected {type(e).__name__}"

    # ---------- runs ----------

    def begin(self, trigger: str, flow_id: str = "default") -> int:
        """Creates the run and takes the lock. Raises LockBusy (the run is recorded as skipped)."""
        run_id = self.store.create_run(trigger, "queued", self.now(), flow_id)
        try:
            self.store.take_lock(run_id, self.now())
        except LockBusy:
            self.store.update_run(run_id, status="skipped", finished_at=self.now(), error="another run is active")
            raise
        return run_id

    def start_background(self, trigger: str, flow_id: str = "default") -> int:
        run_id = self.begin(trigger, flow_id)
        task = asyncio.get_running_loop().create_task(self.execute(run_id))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return run_id

    async def run_once(self, trigger: str = "manual", flow_id: str = "default") -> int:
        run_id = self.begin(trigger, flow_id)
        await self.execute(run_id)
        return run_id

    async def execute(self, run_id: int) -> None:
        store, now = self.store, self.now()
        store.update_run(run_id, status="running", started_at=now)
        store.purge_logs(30, now)

        def write_log(level: str, stage: str, message: str, source: str = "") -> None:
            store.add_log(run_id, level, stage, message, source, self.now())

        try:
            flow = store.get_flow(store.get_run(run_id)["flow_id"])
            if flow is None:
                store.update_run(run_id, status="failed", finished_at=self.now(), error="the flow no longer exists")
                return
            await self._run_flow(run_id, flow, now, write_log)
        except Exception as e:
            log.error("job radar run failed type=%s", type(e).__name__)
            write_log("error", "run", f"pipeline error: {type(e).__name__}")
            store.update_run(run_id, status="failed", finished_at=self.now(), error=f"pipeline error: {type(e).__name__}")
        finally:
            store.release_lock(run_id)

    async def _run_flow(self, run_id: int, flow: Flow, now: datetime, write_log) -> None:
        store, plugins = self.store, registry(self.store)
        llm, model = await self.llm()
        enabled = [i for i in flow.instances if i.enabled]
        filters = await asyncio.to_thread(merged_filters, enabled, plugins)
        settings = JobRadarSettings(filters=filters, llm=LlmSettings(maxCallsPerRun=flow.llm.maxCallsPerRun))
        ctx = AgentContext(store=store, run_id=run_id, settings=settings, now=now, llm=llm, model=model,
                           log=write_log, flow_id=flow.id, rechecks=[])
        kind_of = {i.instanceId: plugins[i.pluginId].manifest.kind if i.pluginId in plugins else "step"
                   for i in enabled}
        source_instances = [i for i in enabled if kind_of[i.instanceId] == "source"]

        # 1. sources
        gate = asyncio.Semaphore(PARALLEL_SOURCES)
        if self.sources_factory is not None:
            src_ctx = SourceContext(transport=self.transport, sleep=self.sleep, secrets=secrets_from(self.app),
                                    http=self.safe_http(), warn=lambda m: write_log("warning", "fetch", m))
            sources: list = self.sources_factory(store.get_settings(), src_ctx)
            step_ids = [(s.name, s.name) for s in sources]
        else:
            sources, step_ids, used = [], [], set()
            for i in source_instances:
                label = "gmail" if i.instanceId == "d-gmail" else i.pluginId
                if label in used:
                    label = f"{i.pluginId}:{i.instanceId}"
                used.add(label)
                sources.append(_FlowSource(self, plugins.get(i.pluginId), i, label, flow.id, write_log, gate))
                step_ids.append((i.instanceId, i.pluginId))
        write_log("info", "run", f"started; {len(sources)} sources; model {model}")
        if any(i.pluginId == "ai_triage" for i in enabled):
            most = flow.llm.maxCallsPerRun
            ctx.triage_reserve = triage_reserve(most)
            write_log("info", "run", f"model calls: up to {most}; {ctx.triage_reserve} kept for AI triage, "
                                     f"{most - ctx.triage_reserve} for the steps before it")
        if not sources:
            store.update_run(run_id, status="failed", finished_at=self.now(), error="no sources are turned on")
            write_log("error", "run", "no sources are turned on")
            return
        last_ok = store.last_success_at(flow.id)
        floor = now - timedelta(days=filters.maxAgeDays)
        since = (last_ok - timedelta(days=1)) if last_ok and last_ok - timedelta(days=1) > floor else floor
        items: list[Candidate] = await run_workflow(ctx, [FetchAgent(sources), NormaliseAgent()], [since])
        seq = 0
        for (instance_id, plugin_id), result in zip(step_ids, ctx.source_results, strict=True):
            seq += 1
            store.add_run_step(run_id, seq, _step(
                instance_id, plugin_id, "source", "ok" if result["status"] == "ok" else "failed", 0, result["fetched"],
                ms=result["durationMs"], code=result["errorCode"], text=result["errorText"]))

        # 2. steps, then 3. outputs
        records: list[tuple] = []
        step_failed = store_failed = False
        ordered = sorted((i for i in enabled if kind_of[i.instanceId] != "source"),
                         key=lambda i: kind_of[i.instanceId] == "output")
        for inst in ordered:
            plugin, kind = plugins.get(inst.pluginId), kind_of[inst.instanceId]
            pctx, t0, calls = None, time.perf_counter(), ctx.llm_calls
            alive = sum(1 for c in items if c.decision != "rejected")
            before = await asyncio.to_thread(copy.deepcopy, items) if kind == "step" else items
            status, code, text, out = "ok", "", "", 0
            try:
                if plugin is None:
                    raise SourceError("config", "this plugin no longer exists")
                config = await asyncio.to_thread(plugin.configure, inst.config)
                pctx = self.plugin_context(plugin, instance_id=inst.instanceId, agent=ctx, flow_id=flow.id,
                                           log=lambda level, m, p=inst.pluginId: write_log(level, p, m))
                if kind == "step":
                    items = await plugin.apply(config, pctx, items)
                    out = sum(1 for c in items if c.decision != "rejected")
                    if plugin.filter_step and hasattr(plugin, "check_one"):
                        ctx.rechecks.append(lambda c, p=plugin, cfg=config: p.check_one(cfg, c, now))
                else:
                    emitted = await plugin.emit(config, pctx, items)
                    out, pctx.note = emitted.delivered, emitted.note
            except Exception as e:  # one failing plugin must not stop the others
                status, step_failed = "failed", True
                code, text = self.failure(e, pctx)
                write_log("error", inst.pluginId, f"{code}: {text}")
                if kind == "step":
                    items = before  # the input passes on unchanged
                    out = alive
                    if plugin is None or plugin.filter_step:
                        _hold_back(items)
                elif inst.pluginId == "store":
                    store_failed = True
            seq += 1
            note = pctx.note if pctx else ""
            store.add_run_step(run_id, seq, _step(
                inst.instanceId, inst.pluginId, kind, status, alive if kind == "step" else len(items), out,
                calls=ctx.llm_calls - calls, ms=int((time.perf_counter() - t0) * 1000), code=code, text=text,
                note=note))
            if pctx:
                records += pctx.records
        self._record_agents(run_id, ctx, records, write_log)

        failed = sum(1 for r in ctx.source_results if r["status"] == "failed")
        status, error = "success", ""
        if failed == len(ctx.source_results):
            status, error = "failed", "all sources failed"
        elif store_failed:
            status, error = "failed", "jobs could not be saved"
        elif failed or step_failed:
            status = "partial"
        matched = ctx.counts.get("matched", sum(1 for c in items if c.decision == "match"))
        store.update_run(run_id, status=status, finished_at=self.now(), fetched=ctx.counts.get("fetched", 0),
                         new_jobs=ctx.counts.get("new_jobs", 0), matched=matched, error=error)
        write_log("info", "run", f"{status}: {ctx.counts.get('new_jobs', 0)} new, {matched} matched, "
                                 f"{ctx.llm_calls} model calls")

    def _record_agents(self, run_id: int, ctx: AgentContext, records: list[tuple], write_log) -> None:
        """The Runs page's agent steps; neighbouring rule filters show as one "filter" step."""
        merged: list[list] = []
        for r in records:
            if merged and r[0] == "filter" and merged[-1][0] == "filter":
                last = merged[-1]
                last[3], last[5], last[6] = r[3], last[5] + r[5], f"{last[6]}; {r[6]}"
            else:
                merged.append(list(r))
        for seq, (agent, status, n_in, n_out, calls, ms, note) in enumerate(merged, 3):  # after fetch and normalise
            write_log("info", agent, f"{status}: {note}".strip(": "))
            self.store.add_agent_step(run_id, seq, agent, ctx.model, status, n_in, n_out, calls, ms, note)


def _step(instance_id: str, plugin_id: str, kind: str, status: str, items_in: int, items_out: int, *, calls: int = 0,
          ms: int = 0, code: str = "", text: str = "", note: str = "") -> dict:
    return {"instanceId": instance_id, "pluginId": plugin_id, "kind": kind, "status": status, "itemsIn": items_in,
            "itemsOut": items_out, "llmCalls": calls, "durationMs": ms, "errorCode": code, "errorText": text,
            "note": note}


def _hold_back(items: list[Candidate]) -> None:
    """A filter failed: nothing may be called a match on the strength of a check that did not run."""
    for c in items:
        if "filter failed" not in c.review_flags:
            c.review_flags.append("filter failed")
        if c.decision == "match":
            c.decision = "review"


class _FlowSource:
    """One source instance of a flow, shaped like the classes in sources/ so FetchAgent can run it."""

    def __init__(self, runner: Runner, plugin: Plugin | None, instance: PluginInstance, label: str, flow_id: str,
                 write_log, gate: asyncio.Semaphore):
        self.runner, self.plugin, self.instance, self.name = runner, plugin, instance, label
        self.flow_id, self.write_log, self.gate = flow_id, write_log, gate

    async def fetch(self, since: datetime) -> list[RawJob]:
        if self.plugin is None:
            raise SourceError("config", "this plugin no longer exists")
        ctx = self.runner.plugin_context(
            self.plugin, instance_id=self.instance.instanceId, flow_id=self.flow_id,
            log=lambda level, m: self.write_log(level, "fetch", m, self.name))
        try:
            given, errors = await asyncio.to_thread(self.plugin.clean, self.instance.config)
            if errors:
                raise SourceError("config", f"{errors[0][0]}: {errors[0][1]}")
            config = with_defaults(self.plugin.manifest.configSchema, given)
            async with self.gate:
                return await asyncio.wait_for(self.plugin.fetch(config, ctx, since), SOURCE_TIMEOUT)
        except TimeoutError:
            raise SourceError("timeout", f"the source took more than {SOURCE_TIMEOUT:.0f} seconds") from None
        except Exception as e:
            raise SourceError(*self.runner.failure(e, ctx)) from None
