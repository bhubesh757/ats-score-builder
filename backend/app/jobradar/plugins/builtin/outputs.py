"""Built-in outputs: save jobs, keep a daily digest, shortlist the best for tailoring (FLOW-SPEC 3)."""
from __future__ import annotations

import asyncio
import time
from zoneinfo import ZoneInfo

from ...applyforge import ApplyForgeClient, ApplyForgeError
from ...insights import digest, mark_digest_sent
from ...pipeline.agents import StoreAgent
from ..base import EmitResult, Manifest, Plugin, PluginContext, PluginError
from .sources import boolean, integer, schema, text


class Output(Plugin):
    def __init__(self, id: str, name: str, description: str, config: dict):
        self.manifest = Manifest(id=id, name=name, kind="output", description=description, configSchema=config)


class StoreOutput(Output):
    def __init__(self):
        super().__init__("store", "Store", "Save jobs so they appear in Jobs.", schema())

    async def emit(self, config, ctx: PluginContext, items):
        assert ctx.agent is not None
        if ctx.preview:
            return EmitResult(note=f"would save {len(items)} jobs", preview={"jobs": len(items)})
        agent, t0 = StoreAgent(), time.perf_counter()
        await agent.run(ctx.agent, items)
        ctx.records.append((agent.name, agent.status, len(items), len(items), 0,
                            int((time.perf_counter() - t0) * 1000), agent.note))
        return EmitResult(delivered=len(items), note=agent.note)


class DailyDigest(Output):
    def __init__(self):
        super().__init__("daily_digest", "Daily digest", "Keep a summary of new matches, once a day.",
                         schema(timezone=text("Timezone", "Asia/Kolkata", maxLength=60),
                                markSent=boolean("Mark these as sent")))

    def check(self, config):
        try:
            ZoneInfo(config["timezone"])
        except Exception:  # noqa: BLE001 - any unusable zone name
            return "timezone", "unknown timezone"
        return None

    async def emit(self, config, ctx: PluginContext, items):
        assert ctx.agent is not None
        store = ctx.agent.store
        summary = await asyncio.to_thread(digest, store)
        if ctx.preview:
            return EmitResult(note=summary["subject"], preview=summary["text"])
        day = ctx.now.astimezone(ZoneInfo(config["timezone"])).date().isoformat()
        if store.get_kv("digest_day") == day:
            return EmitResult(note="today's digest is already saved")
        store.set_kv("digest_latest", summary)
        store.set_kv("digest_day", day)
        if config["markSent"]:
            mark_digest_sent(store, ctx.now)
        return EmitResult(delivered=summary["count"], note=summary["subject"])


class Tailor(Output):
    def __init__(self):
        super().__init__("tailor", "Shortlist for tailoring", "Shortlist this run's best new matches.",
                         schema(minScore=integer("Lowest score", 70, 0, 100), maxPerRun=integer("Most per run", 5, 1, 20),
                                sendToApplyForge=boolean("Also send to ApplyForge")))

    async def emit(self, config, ctx: PluginContext, items):
        assert ctx.agent is not None
        store = ctx.agent.store
        best = sorted((c for c in items if c.decision == "match" and c.score >= config["minScore"]),
                      key=lambda c: -c.score)
        picked = []
        for c in best:
            job = store.get_job(c.id)
            if job and job["status"] == "new" and len(picked) < config["maxPerRun"]:
                picked.append(job)
        if ctx.preview:
            return EmitResult(note=f"would shortlist {len(picked)} jobs",
                              preview=[{"title": j["title"], "company": j["company"]} for j in picked])
        failed = ""
        for job in picked:
            store.set_status(job["id"], "shortlisted", ctx.now)
            if config["sendToApplyForge"] and ctx.app is not None:
                try:
                    af_id = await ApplyForgeClient.from_settings(ctx.app).send(job)
                except ApplyForgeError as e:
                    failed = e.message
                    ctx.warn(e.message)
                    continue
                store.set_job_fields(job["id"], applyforge_job_id=af_id)
                store.set_status(job["id"], "sent_to_applyforge", ctx.now)
        if failed:
            raise PluginError("server", failed)
        return EmitResult(delivered=len(picked), note=f"{len(picked)} shortlisted")


OUTPUTS = [StoreOutput(), DailyDigest(), Tailor()]
