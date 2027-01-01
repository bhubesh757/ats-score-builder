"""The "Test" button: runs one plugin on real data without writing jobs, runs, deliveries or statuses."""
from __future__ import annotations

import asyncio
import time
from datetime import timedelta
from typing import Any

from ..flows import PluginInstance, merged_filters
from ..insights import candidate_from_row
from ..models import Candidate, JobRadarSettings, LlmSettings, RawJob
from ..pipeline.agents import AgentContext
from ..pipeline.normalise import html_to_text
from ..runner import SOURCE_TIMEOUT, Runner
from ..sources.base import SourceError
from .base import Plugin
from .secrets import mask

SAMPLE_JOBS = 20
LOOK_BACK = timedelta(days=60)


def _raw_sample(j: RawJob) -> dict:
    return {"source": j.source, "url": j.url, "title": j.title, "company": j.company, "location": j.location,
            "description": html_to_text(j.description or "")[:500],
            "postedAt": j.posted_at.isoformat() if j.posted_at else None, "salary": j.salary, "decision": None,
            "note": ""}


def _sample(c: Candidate) -> dict:
    source, url = c.links[0] if c.links else ("", "")
    return {"source": source, "url": url, "title": c.title, "company": c.company, "location": c.location,
            "description": c.jd_text[:500], "postedAt": c.posted_at.isoformat() if c.posted_at else None,
            "salary": c.salary, "decision": c.decision,
            "note": (c.reject_reason if c.decision == "rejected"
                     else "; ".join([*c.tags, *c.review_flags]))}


def _stored(job: dict, fresh: bool) -> Candidate:
    """`fresh`: a step is shown every job undecided, so an earlier rejection does not hide it."""
    c = candidate_from_row(job)
    c.score, c.breakdown = job["score"], job["breakdown"] or {}
    c.matched, c.missing = job["matched"] or [], job["missing"] or []
    if not fresh:
        c.decision, c.reject_reason, c.reason = job["decision"], job["reject_reason"] or "", job["reason"] or ""
    return c


def _masked(value: Any, secrets: list[str]) -> Any:
    if isinstance(value, str):
        return mask(value, secrets)
    if isinstance(value, dict):
        return {k: _masked(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [_masked(v, secrets) for v in value]
    return value


async def run_test(runner: Runner, plugin: Plugin, config: dict, *, limit: int, send: bool,
                   secrets: dict[str, str] | None = None, transport=None, cache: bool = True) -> dict:
    """A TestResult. `config` is already validated and filled with defaults."""
    store, logs = runner.store, []
    ctx = runner.plugin_context(plugin, instance_id="test", preview=True, send=send, secrets=secrets,
                                transport=transport, cache=cache, log=lambda level, m: logs.append({"level": level, "message": m}))
    kind = plugin.manifest.kind
    items: list[dict] = []
    preview, error, t0 = None, None, time.perf_counter()
    try:
        if kind == "source":
            jobs = await asyncio.wait_for(plugin.fetch(config, ctx, ctx.now - LOOK_BACK), SOURCE_TIMEOUT)
            items = await asyncio.to_thread(lambda: [_raw_sample(j) for j in jobs])
        else:
            rows = store.recent_jobs(SAMPLE_JOBS)
            if not rows:
                raise SourceError("config", "Run a flow first to get sample jobs")
            candidates = [_stored(j, fresh=kind == "step") for j in rows]
            llm, model = await runner.llm()
            instance = PluginInstance(instanceId="test", pluginId=plugin.manifest.id, config=config)
            default = store.get_flow("default")
            filters = await asyncio.to_thread(merged_filters, [instance], {plugin.manifest.id: plugin})
            settings = JobRadarSettings(filters=filters,
                                        llm=LlmSettings(maxCallsPerRun=default.llm.maxCallsPerRun))
            ctx.agent = AgentContext(store=store, run_id=None, settings=settings, now=ctx.now, llm=llm, model=model,
                                     log=lambda level, stage, m, source="": ctx.log(level, m), rechecks=[])
            if kind == "step":
                items = [_sample(c) for c in await plugin.apply(config, ctx, candidates)]
                if ctx.note:
                    ctx.log("info", ctx.note)
            else:
                items = [_sample(c) for c in candidates]
                result = await plugin.emit(config, ctx, candidates)
                preview = result.preview
                if result.note:
                    ctx.log("info", result.note)
    except TimeoutError:
        error = {"code": "timeout", "message": "the plugin took too long"}
    except Exception as e:  # a failing plugin is a test result, not a server error
        code, text = runner.failure(e, ctx)
        error = {"code": code, "message": text}
    hidden = [*ctx.secrets.values(), *ctx.source.secrets.values()]
    return {"ok": error is None, "error": error, "total": len(items), "items": _masked(items[:limit], hidden),
            "preview": _masked(preview, hidden), "logs": _masked(logs[:100], hidden),
            "durationMs": int((time.perf_counter() - t0) * 1000), "llmCalls": ctx.llm_calls}
