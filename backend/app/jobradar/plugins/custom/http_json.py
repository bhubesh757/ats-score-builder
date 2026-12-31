"""A job source over any JSON API, described by a form (FLOW-SPEC 4.2)."""
from __future__ import annotations

from datetime import datetime

from .. import pathlang, template
from ..base import PluginContext, PluginError
from .common import CustomPlugin, guard_args, map_jobs, request_values


class HttpJsonSource(CustomPlugin):
    async def fetch(self, config: dict, ctx: PluginContext, since: datetime) -> list:
        self.require_secrets(ctx)
        spec, page_of = self.spec, self.spec.pagination
        fields = dict(spec.fields)
        out: list = []
        cursor, seen = "", set()
        for n in range(1 if page_of.type == "none" else page_of.maxPages):
            values = {**request_values(config, ctx, since), "page": page_of.start + n, "cursor": cursor}
            query = {k: template.render(v, values) for k, v in spec.query.items()}
            query = {k: v for k, v in query.items() if v != ""}
            if page_of.type == "page" and page_of.param:
                query[page_of.param] = page_of.start + n
            if page_of.type == "cursor" and page_of.param and cursor:
                query[page_of.param] = cursor
            res = await ctx.source.send(
                spec.method, template.render_url(spec.url, values), params=query or None,
                headers=template.render_headers(spec.headers, values),
                json=template.render_json(spec.body, values) if spec.method == "POST" else None,
                ttl=spec.minIntervalSeconds, **guard_args(spec.headers, spec.url, spec.query, spec.body))
            try:
                data = res.json()
            except ValueError:
                raise PluginError("parse", "response was not valid JSON") from None
            batch = pathlang.items(spec.items, data)
            if batch is None and n == 0:
                raise PluginError("parse", "items path matched nothing")
            if not batch:
                break
            out += map_jobs(batch, fields, self.manifest.id, config)
            if len(out) >= spec.maxItems:
                break
            if page_of.type == "cursor":
                cursor = pathlang.scalar(page_of.nextPath, data)
                if not cursor or cursor in seen:
                    break
                seen.add(cursor)
        return out[: spec.maxItems]
