"""A job source over an RSS or Atom feed (FLOW-SPEC 4.3). A feed with a DTD is refused, so no entities are expanded."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime
from xml.parsers import expat

from .. import template
from ..base import PluginContext, PluginError
from .common import CustomPlugin, guard_args, map_jobs, request_values

MAX_BYTES = 5_000_000
DEFAULTS = {"title": "title", "url": "link|guid", "description": "encoded|description|content|summary",
            "postedAt": "pubDate|published|updated", "location": "region|location", "company": "company|creator"}


def _refuse(*_):
    raise PluginError("parse", "the feed declares a DTD or entities, which is not accepted")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def feed_items(data: bytes) -> list[dict]:
    """Each item as {element name without namespace: text}; the first of a repeated name wins."""
    if len(data) > MAX_BYTES:
        raise PluginError("too_large", "the feed is larger than 5 MB")
    checker = expat.ParserCreate()
    checker.StartDoctypeDeclHandler = _refuse
    checker.EntityDeclHandler = _refuse
    try:
        checker.Parse(data, True)
        root = ET.fromstring(data)
    except (expat.ExpatError, ET.ParseError, ValueError, LookupError):
        raise PluginError("parse", "the response is not a valid XML feed") from None
    kind = _local(root.tag)
    if kind == "feed":
        elements = [e for e in root if _local(e.tag) == "entry"]
    elif kind in ("rss", "RDF"):
        elements = [e for e in root.iter() if _local(e.tag) == "item"]
    else:
        raise PluginError("parse", "the response is not an RSS or Atom feed")
    out = []
    for element in elements:
        item: dict[str, str] = {}
        for child in element:
            name = _local(child.tag)
            if kind == "feed" and name == "link":
                value = child.get("href", "") if child.get("rel") in (None, "alternate") else ""
            else:
                value = "".join(child.itertext()).strip()
            if value:
                item.setdefault(name, value)
        out.append(item)
    return out


class RssSource(CustomPlugin):
    async def fetch(self, config: dict, ctx: PluginContext, since: datetime) -> list:
        self.require_secrets(ctx)
        spec = self.spec
        values = request_values(config, ctx, since)
        res = await ctx.source.send("GET", template.render_url(spec.url, values), **guard_args({}, spec.url))
        fields = {**DEFAULTS, **{k: v for k, v in (spec.fields or {}) if v is not None}}
        jobs = map_jobs(feed_items(res.content), fields, self.manifest.id, config)
        split = spec.titleSplit
        for j in jobs:
            if split and split.separator in j.title:
                if split.company == "before":
                    company, title = j.title.split(split.separator, 1)
                else:
                    title, company = j.title.rsplit(split.separator, 1)
                if title.strip() and company.strip():
                    j.title, j.company = title.strip(), company.strip()
        return jobs[: spec.maxItems]
