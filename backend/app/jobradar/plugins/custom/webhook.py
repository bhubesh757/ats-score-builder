"""An output that posts matching jobs to a URL, once per job (FLOW-SPEC 4.6)."""
from __future__ import annotations

from ...models import Candidate
from .. import template
from ..base import EmitResult, PluginContext
from .common import CustomPlugin, guard_args, job_values


class WebhookOutput(CustomPlugin):
    def _payloads(self, config: dict, secrets: dict, jobs: list[Candidate]) -> list[tuple[list[Candidate], object]]:
        values = {"config": config, "secrets": secrets}
        if self.spec.mode == "batch":
            if not jobs:
                return []
            rows = [job_values(c) for c in jobs]
            return [(jobs, template.render_json(self.spec.body, {**values, "jobs": rows}))]
        return [([c], template.render_json(self.spec.body, {**values, "job": job_values(c)})) for c in jobs]

    async def _post(self, ctx: PluginContext, config: dict, body: object) -> None:
        spec = self.spec
        values = {"config": config, "secrets": ctx.secrets}
        await ctx.source.send(
            "POST", template.render_url(spec.url, values), headers=template.render_headers(spec.headers, values),
            json=body, max_redirects=0, **guard_args(spec.headers, spec.url, spec.body))

    async def emit(self, config: dict, ctx: PluginContext, items: list[Candidate]) -> EmitResult:
        assert ctx.agent is not None
        store, spec = ctx.agent.store, self.spec
        wanted = [c for c in items if c.decision in spec.onlyDecisions
                  and (ctx.preview or not store.delivered(ctx.flow_id, ctx.instance_id, c.id))][: spec.maxPerRun]
        if ctx.preview:
            masked = {name: "***" for name in (s.name for s in self.manifest.secrets)}
            shown = [body for _, body in self._payloads(config, masked, wanted)]
            sent = 0
            if ctx.send and shown:
                self.require_secrets(ctx)
                await self._post(ctx, config, self._payloads(config, ctx.secrets, wanted)[0][1])
                sent = 1
            return EmitResult(delivered=sent, note="sent one message" if sent else "nothing was sent", preview=shown)
        if not wanted:
            return EmitResult(note="no new jobs to send")
        self.require_secrets(ctx)
        delivered = 0
        for jobs, body in self._payloads(config, ctx.secrets, wanted):
            await self._post(ctx, config, body)  # a failure stops here; unsent jobs are tried next run
            for c in jobs:
                store.add_delivery(ctx.flow_id, ctx.instance_id, c.id)
            delivered += len(jobs)
        return EmitResult(delivered=delivered, note=f"{delivered} sent")
