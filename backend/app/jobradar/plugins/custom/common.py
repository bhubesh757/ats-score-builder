"""Shared by the custom plugin types: the base class, template values, guarded requests and field mapping."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from ...models import Candidate, RawJob
from ...sources.util import parse_time
from .. import pathlang, template
from ..base import MAX_DESCRIPTION, Manifest, Plugin, PluginContext, PluginError, SecretSpec
from ..schema import Matcher
from .models import Definition, TemplateField, kind_of, network
from .regex import budgeted_match


class CustomPlugin(Plugin):
    def __init__(self, plugin_id: str, template_id: str, version: int, defn: Definition, spec: Any):
        self.spec = spec
        self.manifest = Manifest(
            id=plugin_id, name=defn.name, kind=kind_of(template_id, defn.spec), origin="custom",
            description=defn.description, version=version, configSchema=defn.configSchema,
            secrets=[SecretSpec(**s.model_dump()) for s in defn.secrets], network=network(defn))

    def matcher(self) -> Matcher:
        return budgeted_match()  # a configSchema pattern is user-written too; one time budget per clean()

    def require_secrets(self, ctx: PluginContext) -> None:
        missing = [s.name for s in self.manifest.secrets if s.required and not ctx.secrets.get(s.name)]
        if missing:
            raise PluginError("auth", f"set the secret {', '.join(missing)}")


def request_values(config: dict, ctx: PluginContext, since: datetime) -> dict:
    return {"config": config, "secrets": ctx.secrets, "since": since.isoformat(), "sinceEpoch": int(since.timestamp())}


def job_values(c: Candidate, jd_chars: int = 3000) -> dict:
    return {"title": c.title, "company": c.company, "location": c.location, "jdText": c.jd_text[:jd_chars],
            "salary": c.salary, "url": c.links[0][1] if c.links else "", "sources": c.sources, "score": c.score,
            "decision": c.decision, "postedAt": c.posted_at.isoformat() if c.posted_at else ""}


def guard_args(headers: dict[str, str], *payload: Any) -> dict:
    """Tells the HTTP guard which parts hold secrets, so a redirect cannot carry them to another host."""
    return {"secret_headers": [k for k, v in headers.items() if template.secret_names(v)],
            "secret_payload": bool(template.secret_names(list(payload)))}


def add_tag(c: Candidate, text: str) -> None:
    c.tags.append(text)
    c.reason = ". ".join(x for x in (c.reason, text) if x)


def _value(item: Any, field: Any, values: dict, is_url: bool = False) -> str:
    if field is None:
        return ""
    if not isinstance(field, TemplateField):
        return pathlang.scalar(field, item)
    scope = dict(values)
    for name in template.names(field.template):
        if name.startswith("item."):
            scope[name] = pathlang.scalar(name[5:], item)
    if is_url and not field.template.startswith("{{"):
        return template.render_url(field.template, scope)
    return template.render(field.template, scope)


def map_jobs(items: list, fields: dict[str, Any], source: str, config: dict) -> list[RawJob]:
    out = []
    values = {"config": config}
    for item in items:
        v = {name: _value(item, field, values, name == "url") for name, field in fields.items()}
        url, title = v.get("url", "").strip(), v.get("title", "").strip()
        if not title or not url.startswith(("http://", "https://")):
            continue
        posted = v.get("postedAt", "")
        try:
            when = parse_time(float(posted) if posted.replace(".", "", 1).isdigit() and len(posted) >= 9 else posted)
        except (ValueError, OverflowError, OSError):
            when = None
        out.append(RawJob(
            source=source, url=url, title=title[:500], company=v.get("company", ""), location=v.get("location", ""),
            description=v.get("description", "")[:MAX_DESCRIPTION], posted_at=when, salary=v.get("salary", ""),
            external_id=v.get("externalId", "")))
    return out
