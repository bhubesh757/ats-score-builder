import json
import time

import httpx
import pytest

from app.jobradar.models import JobRadarSettings
from app.jobradar.pipeline.agents import AgentContext
from app.jobradar.plugins import custom
from app.jobradar.plugins.base import PluginError
from app.jobradar.plugins.custom.regex import search_all
from app.jobradar.plugins.custom.rss import feed_items
from app.jobradar.sources.base import SourceError
from app.jobradar.store import Store
from app.mock_llm import MockLLM
from tests.plugin_util import NOW, context, fixture
from tests.test_plugin_steps import cand


def definition(spec, **kw):
    return {"name": "Mine", "description": "", "configSchema": {"type": "object", "properties": {
        "q": {"type": "string", "default": "python"}}}, "secrets": [], "allowedHosts": [], "spec": spec, **kw}


def make(template, spec, **kw):
    issues, defn, parsed = custom.validate(template, definition(spec, **kw))
    assert not issues, issues
    return custom.make("custom.mine", template, 1, defn, parsed)


def ctx_for(plugin, handler, store=None, secrets=None, llm=None, cap=40, **kw):
    store = store or Store()
    settings = JobRadarSettings()
    settings.llm.maxCallsPerRun = cap
    agent = AgentContext(store=store, run_id=None, settings=settings, now=NOW, llm=llm or MockLLM(), model="mock",
                         log=lambda *a, **k: None)
    return context(handler, secrets=secrets, network=plugin.manifest.network, cache=store, agent=agent, **kw)


HIMALAYAS = {"method": "GET", "url": "https://himalayas.app/jobs/api/search",
             "query": {"q": "{{config.q}}", "country": "IN", "empty": ""}, "items": "jobs[*]",
             "fields": {"title": "title", "url": "applicationLink", "company": "companyName",
                        "location": "locationRestrictions[*]", "description": "description", "postedAt": "pubDate"},
             "pagination": {"type": "page", "param": "page", "start": 1, "maxPages": 2}}


async def test_http_json_maps_pages_and_omits_empty_params():
    p, seen = make("http_json", HIMALAYAS), []

    def h(req):
        seen.append(req.url)
        return httpx.Response(200, json=fixture("himalayas"))

    jobs = await p.fetch(p.configure({}), ctx_for(p, h), NOW)
    assert len(jobs) == 6 and jobs[0].posted_at and jobs[0].source == "custom.mine"
    assert dict(seen[1].params) == {"q": "python", "country": "IN", "page": "2"}
    assert p.manifest.network == ["himalayas.app"] and p.manifest.kind == "source"


async def test_http_json_cursor_post_and_url_templates():
    p = make("http_json", {
        "method": "POST", "url": "https://api.example.com/jobs", "headers": {"X-Key": "{{secrets.key}}"},
        "body": {"q": "{{config.q}}", "cursor": "{{cursor}}"}, "items": "data",
        "fields": {"title": "name", "url": {"template": "https://x.com/j/{{item.id}}"}},
        "pagination": {"type": "cursor", "param": "", "nextPath": "next", "maxPages": 5}},
        secrets=[{"name": "key", "label": "Key"}])
    seen = []

    def h(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"data": [{"name": "SRE", "id": "a b"}], "next": "c2"})

    jobs = await p.fetch(p.configure({}), ctx_for(p, h, secrets={"key": "k"}), NOW)
    assert [x["cursor"] for x in seen] == ["", "c2"] and jobs[0].url == "https://x.com/j/a%20b"
    with pytest.raises(PluginError) as e:
        await p.fetch(p.configure({}), ctx_for(p, h), NOW)
    assert e.value.code == "auth"


async def test_http_json_items_errors():
    p = make("http_json", {**HIMALAYAS, "items": "nothing[*]"})
    with pytest.raises(PluginError) as e:
        await p.fetch(p.configure({}), ctx_for(p, lambda r: httpx.Response(200, json={"jobs": []})), NOW)
    assert e.value.text == "items path matched nothing"
    with pytest.raises(SourceError) as e:
        await p.fetch(p.configure({}), ctx_for(p, lambda r: httpx.Response(200, content=b"x" * 30_000_000)), NOW)
    assert e.value.code == "too_large"


@pytest.mark.parametrize("template,spec,extra,path", [
    ("http_json", {**HIMALAYAS, "fields": {"title": "t"}}, {}, "spec.fields.url"),
    ("http_json", {**HIMALAYAS, "url": ""}, {}, "spec.url"),
    ("http_json", {**HIMALAYAS, "url": "https://{{config.q}}.com/"}, {}, "spec.url"),
    ("http_json", {**HIMALAYAS, "query": {"a": "{{secrets.nope}}"}}, {}, "spec.query.a"),
    ("http_json", {**HIMALAYAS, "headers": {"Cookie": "x"}}, {}, "spec.headers.Cookie"),
    ("http_json", HIMALAYAS, {"name": ""}, "name"),
    ("http_json", HIMALAYAS, {"configSchema": {"type": "object", "properties": {"q": {"type": "date"}}}},
     "configSchema.properties.q.type"),
    ("rule", {"when": {"field": "title", "op": "regex", "value": "("}, "action": "reject", "label": "x"}, {},
     "spec.when.value"),
    ("ai", {"prompt": "{{secrets.k}}", "output": "score"}, {"secrets": [{"name": "k", "label": "K"}]}, "spec.prompt"),
    ("webhook", {"url": "{{secrets.u}}", "body": {}}, {"secrets": [{"name": "u", "label": "U"}]}, "allowedHosts"),
])
def test_validation_paths(template, spec, extra, path):
    issues, defn, _ = custom.validate(template, definition(spec, **extra))
    assert defn is None and path in [p for p, _ in issues], issues


RSS = b"""<?xml version="1.0"?><rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>
<item><title>Acme: Python Engineer</title><link>https://x.com/1</link><region>Anywhere</region>
<description>&lt;p&gt;Python&lt;/p&gt;</description><pubDate>Wed, 30 Dec 2026 10:00:00 +0000</pubDate></item>
</channel></rss>"""
ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>SRE</title>
<link rel="self" href="https://x.com/self"/><link href="https://x.com/2"/><summary>s</summary>
<updated>2026-12-30T10:00:00Z</updated></entry></feed>"""


async def test_rss_and_atom():
    p = make("rss", {"url": "https://x.com/feed", "titleSplit": {"separator": ":", "company": "before"}})
    j = (await p.fetch({}, ctx_for(p, lambda r: httpx.Response(200, content=RSS)), NOW))[0]
    assert (j.company, j.title, j.location, j.url) == ("Acme", "Python Engineer", "Anywhere", "https://x.com/1")
    assert j.posted_at.day == 30 and j.description == "<p>Python</p>"
    j = (await p.fetch({}, ctx_for(p, lambda r: httpx.Response(200, content=ATOM)), NOW))[0]
    assert j.url == "https://x.com/2" and j.posted_at


@pytest.mark.parametrize("xml", [
    b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa">]><rss><channel><item><title>&a;</title></item></channel></rss>',
    b'<!DOCTYPE rss SYSTEM "http://evil.example/x.dtd"><rss/>',
    b"<html><body>no</body></html>", b"not xml",
])
def test_unsafe_or_wrong_xml_is_refused(xml):
    with pytest.raises(PluginError) as e:
        feed_items(xml)
    assert e.value.code == "parse"


def rule(when, action="reject", label="x"):
    return make("rule", {"when": when, "action": action, "label": label})


async def run_step(p, items, config=None, **kw):
    return await p.apply(p.configure(config or {}), ctx_for(p, lambda r: None, **kw), items)


async def test_rule_conditions_and_actions():
    senior = cand("1", title="Senior Engineer")
    junior = cand("2", title="Junior Engineer", location="Remote", posted_at=None)
    p = rule({"all": [{"field": "title", "op": "contains", "value": ["senior", "staff"]},
                      {"not": {"field": "location", "op": "isRemote"}}]})
    out = await run_step(p, [senior, junior])
    assert [c.decision for c in out] == ["rejected", "review"] and out[0].reject_reason == "rule: x"
    out = await run_step(rule({"field": "title", "op": "regex", "value": "^jun"}, "tag", "newbie"), [junior])
    assert out[0].tags == ["newbie"]
    fresh = cand("3", decision="match", posted_at=None)
    out = await run_step(rule({"field": "ageDays", "op": "lt", "value": 3}, "flag", "old"), [fresh])
    assert out[0].decision == "review" and "old: not checkable" in out[0].review_flags


def test_catastrophic_pattern_is_killed():
    t0 = time.monotonic()
    with pytest.raises(PluginError) as e:
        search_all(r"(a+)+$", ["a" * 60 + "!"])
    assert e.value.code == "timeout" and time.monotonic() - t0 < 10


class FakeModel:
    model = "fake"

    def __init__(self, label):
        self.label, self.calls = label, []

    async def generate_json(self, *, system, prompt, model_cls, **_):
        self.calls.append(prompt)
        return model_cls.model_validate({"label": self.label, "reason": "because"})


AI = {"prompt": "Is {{job.title}} a backend role?", "output": "label", "labels": ["yes", "no"],
      "rejectLabels": ["no"], "maxCalls": 2}


async def test_ai_step_caps_calls_caches_and_discards_bad_labels():
    p, store, llm = make("ai", AI), Store(), FakeModel("no")
    items = [cand(str(i), title=f"Dev {i}") for i in range(3)]
    out = await run_step(p, items, store=store, llm=llm)
    assert len(llm.calls) == 2 and [c.decision for c in out] == ["rejected", "rejected", "review"]
    await run_step(p, [cand("0", title="Dev 0")], store=store, llm=llm)
    assert len(llm.calls) == 2  # cached
    bad = FakeModel("maybe")
    out = await run_step(p, [cand("9")], llm=bad)
    assert out[0].decision == "review" and not out[0].tags
    out = await run_step(p, [cand("8")], llm=FakeModel("yes"), cap=0)
    assert out[0].decision == "review" and not out[0].tags


def webhook(**kw):
    return make("webhook", {"url": "{{secrets.u}}", "body": {"text": "{{job.title}} {{job.url}}"}, **kw},
                secrets=[{"name": "u", "label": "U"}], allowedHosts=["hooks.example.com"])


SECRET_URL = "https://hooks.example.com/T0KEN"


async def test_webhook_sends_each_job_once_and_retries_failures_later():
    p, store, seen, status = webhook(), Store(), [], [500]

    def h(req):
        seen.append(json.loads(req.content))
        return httpx.Response(status[0])

    items = [cand("1", decision="match"), cand("2", decision="review")]

    async def emit(**kw):
        return await p.emit({}, ctx_for(p, h, store=store, secrets={"u": SECRET_URL}, **kw), items)

    with pytest.raises(SourceError):
        await emit()
    status[0] = 204
    assert (await emit()).delivered == 1 and (await emit()).delivered == 0 and len(seen) == 2
    preview = await emit(preview=True)
    assert preview.preview == [{"text": "Python Developer https://x/1"}] and len(seen) == 2
    assert (await emit(preview=True, send=True)).delivered == 1 and len(seen) == 3


async def test_webhook_secret_url_must_be_on_an_allowed_host():
    p = webhook()
    ctx = ctx_for(p, lambda r: httpx.Response(200), secrets={"u": "https://evil.example.com/x"})
    with pytest.raises(SourceError) as e:
        await p.emit({}, ctx, [cand("1", decision="match")])
    assert e.value.code == "blocked"


def mcp_server(sse, seen, result):
    def h(req):
        if req.method == "DELETE":
            seen.append("DELETE")
            return httpx.Response(200)
        m = json.loads(req.content)
        seen.append(m["method"])
        assert req.headers["accept"] == "application/json, text/event-stream"
        assert req.headers["authorization"] == "Bearer tok"
        if "id" not in m:
            return httpx.Response(202)
        if m["method"] != "initialize":
            assert req.headers["mcp-session-id"] == "s1" and req.headers["mcp-protocol-version"] == "2025-06-18"
        body = {"initialize": {"protocolVersion": "2025-06-18"}, "tools/list": {"tools": [{"name": "search"}]},
                "tools/call": result}[m["method"]]
        reply = {"jsonrpc": "2.0", "id": m["id"], "result": body}
        headers = {"mcp-session-id": "s1"}
        if sse:
            text = f'data: {{"jsonrpc":"2.0","method":"notifications/x"}}\n\nevent: message\ndata: {json.dumps(reply)}\n\n'
            return httpx.Response(200, headers={**headers, "content-type": "text/event-stream"}, content=text)
        return httpx.Response(200, headers=headers, json=reply)

    return h


def mcp(**spec):
    base = {"url": "https://mcp.example.com/mcp", "headers": {"Authorization": "Bearer {{secrets.t}}"},
            "tool": "search", "arguments": {"q": "{{config.q}}"}, "mode": "source", "items": "jobs[*]",
            "fields": {"title": "title", "url": "url"}}
    return make("mcp", {**base, **spec}, secrets=[{"name": "t", "label": "Token"}])


@pytest.mark.parametrize("sse", [False, True])
async def test_mcp_source(sse):
    jobs = [{"title": "SRE", "url": "https://x/1"}]
    result = {"content": [{"type": "text", "text": json.dumps({"jobs": jobs})}]}
    p, seen = mcp(), []
    out = await p.fetch(p.configure({}), ctx_for(p, mcp_server(sse, seen, result), secrets={"t": "tok"}), NOW)
    assert [j.title for j in out] == ["SRE"]
    assert seen == ["initialize", "notifications/initialized", "tools/list", "tools/call", "DELETE"]


async def test_mcp_step_and_tool_errors():
    p = mcp(mode="step", items="", fields=None, arguments={"t": "{{job.title}}"},
            step={"resultPath": "verdict", "rejectWhen": ["bad"], "maxCalls": 1})
    server = mcp_server(False, [], {"structuredContent": {"verdict": "bad"}, "content": []})
    out = await p.apply({}, ctx_for(p, server, secrets={"t": "tok"}), [cand("1"), cand("2")])
    assert [c.decision for c in out] == ["rejected", "review"] and p.manifest.kind == "step"
    server = mcp_server(False, [], {"isError": True, "content": [{"type": "text", "text": "boom"}]})
    with pytest.raises(PluginError):
        await p.apply({}, ctx_for(p, server, secrets={"t": "tok"}), [cand("1")])
