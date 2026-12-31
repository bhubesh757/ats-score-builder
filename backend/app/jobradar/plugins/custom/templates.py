"""The starter definition shown for each template in the plugin builder."""
from __future__ import annotations

from .models import SPECS, TEMPLATES, kind_of

EMPTY = {"type": "object", "properties": {}}


def _starter(name: str, spec: dict, *, config: dict = EMPTY, secrets: list | None = None,
             hosts: list | None = None) -> dict:
    return {"name": name, "description": "", "configSchema": config, "secrets": secrets or [],
            "allowedHosts": hosts or [], "spec": spec}


STARTERS = {
    "http_json": ("HTTP JSON", "Read jobs from a JSON API.", _starter("My API source", {
        "method": "GET", "url": "https://himalayas.app/jobs/api/search",
        "query": {"q": "{{config.q}}", "country": "IN"}, "items": "jobs[*]",
        "fields": {"title": "title", "url": "applicationLink", "company": "companyName",
                   "location": "locationRestrictions[*]", "description": "description", "postedAt": "pubDate"},
        "pagination": {"type": "page", "param": "page", "start": 1, "maxPages": 2},
    }, config={"type": "object", "properties": {"q": {"type": "string", "title": "Keyword", "default": "python"}}})),
    "rss": ("RSS/Atom", "Read jobs from a feed.", _starter("My feed", {
        "url": "https://weworkremotely.com/categories/remote-programming-jobs.rss",
        "titleSplit": {"separator": ":", "company": "before"}})),
    "rule": ("Rule", "Reject, keep or tag jobs by a condition.", _starter("My rule", {
        "when": {"all": [{"field": "title", "op": "contains", "value": ["senior", "staff"]}]},
        "action": "reject", "label": "too senior"})),
    "ai": ("AI", "Ask your model about each job.", _starter("My AI step", {
        "prompt": "Is {{job.title}} a backend role?", "output": "label", "labels": ["yes", "no"],
        "rejectLabels": ["no"], "maxCalls": 20})),
    "webhook": ("Webhook", "Post matching jobs to a URL.", _starter("My webhook", {
        "url": "{{secrets.webhookUrl}}", "body": {"text": "{{job.title}} {{job.url}}"}, "mode": "per_job",
        "onlyDecisions": ["match"], "maxPerRun": 10,
    }, secrets=[{"name": "webhookUrl", "label": "Webhook URL", "required": True}], hosts=["discord.com"])),
    "mcp": ("MCP server", "Call a tool on a streamable HTTP MCP server.", _starter("My MCP source", {
        "url": "https://example.com/mcp", "tool": "search_jobs", "arguments": {"since": "{{since}}"},
        "mode": "source", "items": "jobs[*]", "fields": {"title": "title", "url": "url"}})),
}


def template_list() -> list[dict]:
    out = []
    for tid in TEMPLATES:
        name, description, starter = STARTERS[tid]
        out.append({"template": tid, "name": name, "description": description, "kind": kind_of(tid, starter["spec"]),
                    "starter": starter, "jsonSchema": SPECS[tid].model_json_schema()})
    return out
