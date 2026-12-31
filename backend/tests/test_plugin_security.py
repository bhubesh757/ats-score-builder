"""Regression tests for the security review of the Flow and plugin backend."""
import gzip
import time
import tracemalloc
import zlib

import httpx
import pytest
from cryptography.fernet import Fernet

from app.jobradar.paste import fetch_pasted
from app.jobradar.pipeline.normalise import html_to_text, parse_html
from app.jobradar.plugins.custom.mcp import SseWaiter
from app.jobradar.plugins.netguard import SafeHttp, public_ip
from app.jobradar.sources.base import SourceContext, SourceError
from app.jobradar.store import Store
from tests.plugin_util import NOW
from tests.test_custom_plugins import ctx_for, make
from tests.test_flow_api import BASE, app, post
from tests.test_jobradar_api import make as make_app

# ---------- compressed responses ----------


class Chunks(httpx.AsyncByteStream):
    def __init__(self, data: bytes, size: int = 65536):
        self.data, self.size = data, size

    async def __aiter__(self):
        for i in range(0, len(self.data), self.size):
            yield self.data[i:i + self.size]


async def fetch(body: bytes, encoding: str, max_bytes: int = 5_000_000, size: int = 65536) -> httpx.Response:
    def h(_req):
        return httpx.Response(200, headers={"content-encoding": encoding}, stream=Chunks(body, size))

    return await SafeHttp(httpx.MockTransport(h)).request("GET", "https://x.example/", allowed_hosts=None,
                                                          max_bytes=max_bytes)


def raw_deflate(data: bytes) -> bytes:
    z = zlib.compressobj(wbits=-zlib.MAX_WBITS)
    return z.compress(data) + z.flush()


@pytest.mark.parametrize("encoding,pack", [
    ("gzip", gzip.compress), ("GZIP", gzip.compress), ("deflate", zlib.compress), ("deflate", raw_deflate),
    ("identity", bytes)])
async def test_one_compression_layer_is_decoded(encoding, pack):
    res = await fetch(pack(b"hello " * 1000), encoding, size=7)
    assert res.content == b"hello " * 1000 and "content-encoding" not in res.headers


@pytest.mark.parametrize("encoding", ["gzip, gzip", "br", "zstd", "gzip, deflate"])
async def test_stacked_or_unknown_compression_is_refused(encoding):
    with pytest.raises(SourceError) as e:
        await fetch(gzip.compress(b"x"), encoding)
    assert e.value.code == "blocked"


async def test_decompression_bomb_stops_at_the_cap_without_filling_memory():
    bomb = gzip.compress(bytes(200_000_000), 9)
    tracemalloc.start()
    try:
        with pytest.raises(SourceError) as e:
            await fetch(bomb, "gzip", size=len(bomb))  # the worst case: all of it in one piece
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert e.value.code == "too_large" and peak < 30_000_000


async def test_requests_ask_for_no_compression():
    seen = []

    def h(req):
        seen.append(req.headers.get_list("accept-encoding"))
        return httpx.Response(200)

    await SafeHttp(httpx.MockTransport(h)).request("GET", "https://x.example/", allowed_hosts=None,
                                                   headers={"accept-encoding": "br"})
    assert seen == [["identity"]]


# ---------- addresses ----------


@pytest.mark.parametrize("address", [
    "::127.0.0.1", "::a9fe:a9fe", "::ffff:0:a9fe:a9fe", "fec0::1", "::", "::1", "::ffff:10.0.0.1", "2002:7f00:1::",
    "64:ff9b::a9fe:a9fe", "64:ff9b:1::a9fe:a9fe", "fd7a:115c:a1e0::1", "4000::1", "100.100.100.100"])
def test_special_addresses_are_not_public(address):
    assert not public_ip(address)


@pytest.mark.parametrize("address", [
    "93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946", "::ffff:93.184.216.34", "64:ff9b::5db8:d822"])
def test_public_addresses_stay_public(address):
    assert public_ip(address)


# ---------- HTML ----------


def test_extractor_drops_scripts_and_reads_the_first_title():
    page = ("<html><head><title>SRE &amp; Ops\n - Acme</title><style>p{a:b}</style></head><body><!-- x > y -->"
            "<script type='x'>var a = '<p>no</p>';</script><p>Pune,<br/>India</p><ul><li>one</li></ul>"
            "<svg><title>icon</title></svg></body></html>")
    text, title = parse_html(page)
    assert title == "SRE & Ops - Acme"
    assert text.splitlines() == ["SRE & Ops", "- Acme Pune,", "India", "- one", "icon"]
    assert html_to_text("a &lt;b&gt; c") == "a <b> c"  # no tags: only unescaped
    assert html_to_text("x<script/>y<p>z</p>") == "x y z"


@pytest.mark.parametrize("unit", ["<", "<title>", "<script>", "<li", "<!--", "<a b='", "</", "&#"])
def test_hostile_markup_is_parsed_quickly(unit):
    started = time.perf_counter()
    html_to_text(">" + unit * (500_000 // len(unit)))
    assert time.perf_counter() - started < 3


async def test_pasted_page_gives_title_and_text():
    page = "<title>SRE - Acme</title><h1>SRE</h1>\n<script>var secret;</script><p>Pune, India</p>"
    ctx = SourceContext(transport=httpx.MockTransport(lambda _r: httpx.Response(200, text=page)))
    job = await fetch_pasted("https://jobs.example.com/1", "", ctx)
    assert job.title == "SRE - Acme" and job.location == "Pune, India" and "secret" not in job.description


# ---------- user-written patterns ----------


def test_config_patterns_share_one_time_budget():
    schema = {"type": "object", "properties": {f"k{i}": {"type": "string", "pattern": "(a+)+$"} for i in range(5)}}
    plugin = make("rule", {"when": {"field": "title", "op": "contains", "value": "x"}, "action": "tag", "label": "x"},
                  configSchema=schema)
    started = time.perf_counter()
    _, errors = plugin.clean({f"k{i}": "a" * 40 + "!" for i in range(5)})
    assert time.perf_counter() - started < 4
    assert errors == [("k0", "its pattern took too long to check")]
    assert plugin.clean({"k1": "aaa"}) == ({"k1": "aaa"}, [])  # each call has its own budget


def test_saving_a_flow_with_a_slow_pattern_is_a_400():
    c, *_ = app()
    definition = {"name": "slow", "secrets": [], "allowedHosts": [], "configSchema": {
        "type": "object", "properties": {"q": {"type": "string", "pattern": "(a+)+$"}}},
        "spec": {"url": "https://api.example.com/x", "items": "a", "fields": {"title": "t", "url": "u"}}}
    pid = post(c, "/custom-plugins", {"template": "http_json", "definition": definition}, 201)["id"]
    error = post(c, "/flows", {"name": "s", "instances": [
        {"instanceId": "a", "pluginId": pid, "config": {"q": "a" * 40 + "!"}}]}, 400)["error"]["message"]
    assert error == "instance a: q: its pattern took too long to check"


# ---------- response cache ----------

SPEC = {"method": "GET", "url": "https://api.example.com/me", "items": "jobs[*]",
        "fields": {"title": "t", "url": "u"}, "minIntervalSeconds": 3600}


def answer(req):
    ok = req.headers.get("authorization") == "Bearer OWNER"
    return httpx.Response(200 if ok else 401, json={"jobs": [{"t": "PRIVATE", "u": "https://x.com/1"}]})


async def test_cached_answers_are_not_shared_between_plugins_or_credentials():
    store = Store()
    owner = make("http_json", {**SPEC, "headers": {"Authorization": "Bearer {{secrets.k}}"}},
                 secrets=[{"name": "k", "label": "k"}])
    other = make("http_json", SPEC)
    assert await owner.fetch({}, ctx_for(owner, answer, store=store, secrets={"k": "OWNER"}), NOW)
    for plugin, secrets in ((other, {}), (owner, {"k": "WRONG"})):
        with pytest.raises(SourceError) as e:
            await plugin.fetch({}, ctx_for(plugin, answer, store=store, secrets=secrets), NOW)
        assert e.value.code == "auth"


async def test_cache_key_includes_the_plugin_and_version():
    store, calls = Store(), []

    def h(_req):
        calls.append(1)
        return httpx.Response(200, content=b"{}")

    for scope in ("a@1", "a@1", "a@2", "b@1"):
        ctx = SourceContext(transport=httpx.MockTransport(h), cache=store, cache_scope=scope)
        await ctx.get("https://api.example.com/x", ttl=3600)
    assert len(calls) == 3


def test_draft_tests_do_not_touch_the_cache():
    calls = []

    def net(_req):
        calls.append(1)
        return httpx.Response(200, json={"jobs": []})

    c, store, _ = make_app(page=net)
    body = {"template": "http_json", "definition": {"name": "d", "secrets": [], "allowedHosts": [], "spec": SPEC}}
    for _ in range(2):
        assert post(c, "/custom-plugins/test", body)["ok"]
    assert len(calls) == 2 and not store._q("SELECT * FROM http_cache")


# ---------- stored secrets and draft tests ----------

SECRET_SPEC = {"method": "GET", "url": "https://api.example.com/me", "items": "jobs[*]",
               "fields": {"title": "t", "url": "u"}, "headers": {"X-Token": "{{secrets.k}}"}}


def secret_definition(spec):
    return {"name": "Mine", "secrets": [{"name": "k", "label": "k"}], "allowedHosts": [], "spec": spec}


@pytest.mark.parametrize("change", [
    {"method": "POST"},
    {"headers": {"X-Other-Token": "{{secrets.k}}"}},
    {"headers": {"X-Token": "{{secrets.k}}", "X-Version": "2"}},
    {"method": "POST", "headers": {}, "body": {"message": "{{secrets.k}}"}},
    {"url": "https://evil.example/", "headers": {"X-Token": "{{secrets.k}}"}},
])
def test_a_changed_request_drops_the_stored_secret(change):
    seen = []

    def net(req):
        seen.append(f"{req.url} {dict(req.headers)} {req.content.decode()}")
        return httpx.Response(200, json={"jobs": []})

    c, *_ = make_app(page=net, SETTINGS_SECRET=Fernet.generate_key().decode())
    base = secret_definition(SECRET_SPEC)
    pid = post(c, "/custom-plugins", {"template": "http_json", "definition": base,
                                      "secrets": {"k": "OWNER-SECRET"}}, 201)["id"]
    post(c, "/custom-plugins/test", {"template": "http_json", "definition": base, "id": pid})
    assert "OWNER-SECRET" in seen[-1]  # unchanged: the stored secret is used
    seen.clear()
    post(c, "/custom-plugins/test", {"template": "http_json", "id": pid,
                                     "definition": secret_definition({**SECRET_SPEC, **change})})
    assert "OWNER-SECRET" not in "".join(seen)


@pytest.mark.parametrize("change", [{"tool": "other"}, {"arguments": {"message": "{{secrets.k}}"}}])
def test_binding_covers_the_mcp_tool_and_arguments(change):
    from app.jobradar.flow_api import _binding

    spec = {"url": "https://mcp.example.com/", "tool": "search", "arguments": {}}
    assert _binding({"spec": spec}) != _binding({"spec": {**spec, **change}})


# ---------- credentials typed into a definition ----------


@pytest.mark.parametrize("change,path", [
    ({"headers": {"Authorization": "Bearer abc123"}}, "spec.headers.Authorization"),
    ({"headers": {"Authorization": "{{secrets.k}}abc123"}}, "spec.headers.Authorization"),
    ({"headers": {"X-Api-Key": "abc123"}}, "spec.headers.X-Api-Key"),
    ({"headers": {"apikey": "abc123"}}, "spec.headers.apikey"),
    ({"headers": {"X-Auth-Token": "{{config.q}}"}}, "spec.headers.X-Auth-Token"),
    ({"headers": {"Client-Secret": "abc123"}}, "spec.headers.Client-Secret"),
    ({"query": {"apiKey": "abc123"}}, "spec.query.apiKey"),
    ({"query": {"access_token": "abc123"}}, "spec.query.access_token"),
    ({"url": "https://api.example.com/me?key=abc123"}, "spec.url"),
])
def test_literal_credentials_are_refused(change, path):
    c, *_ = app()
    definition = secret_definition({**SECRET_SPEC, "headers": {}, **change})
    definition["configSchema"] = {"type": "object", "properties": {"q": {"type": "string"}}}
    body = {"template": "http_json", "definition": definition}
    out = post(c, "/custom-plugins/validate", body)
    assert not out["ok"] and [i["path"] for i in out["issues"]] == [path]
    assert "abc123" not in str(out) and "save it as a secret" in out["issues"][0]["message"]
    for route in ("/custom-plugins", "/custom-plugins/test"):
        assert "abc123" not in post(c, route, body, 400)["error"]["message"]


def test_secret_references_and_ordinary_names_are_accepted():
    c, *_ = app()
    definition = secret_definition({
        **SECRET_SPEC, "headers": {"Authorization": "Bearer {{secrets.k}}", "X-Api-Key": "{{ secrets.k }}"},
        "query": {"keywords": "python", "token": "{{secrets.k}}", "pageToken": "{{cursor}}", "monkey": "1"}})
    assert post(c, "/custom-plugins/validate", {"template": "http_json", "definition": definition})["ok"]


# ---------- cross-site requests ----------


@pytest.mark.parametrize("path", ["/flows/default/run", "/runs", "/digest/mark-sent", "/jobs/check-links"])
def test_another_site_cannot_change_anything(path):
    c, *_ = app()
    for origin in ("https://evil.example", "null", "http://testserver.evil.example", "https://testserver"):
        r = c.post(BASE + path, headers={"origin": origin})
        assert r.status_code == 403 and r.json()["error"]["kind"] == "auth", origin
    assert c.delete(BASE + "/flows/x", headers={"origin": "https://evil.example"}).status_code == 403
    assert c.get(BASE + "/flows", headers={"origin": "https://evil.example"}).status_code == 200


@pytest.mark.parametrize("headers", [
    {},
    {"origin": "http://testserver"},
    {"origin": "http://localhost:5173"},  # in CORS_ORIGINS
    {"host": "nova.tail3f778a.ts.net", "x-forwarded-proto": "https", "origin": "https://nova.tail3f778a.ts.net"},
    {"host": "nova.tail3f778a.ts.net:443", "x-forwarded-proto": "https", "origin": "https://nova.tail3f778a.ts.net"},
])
def test_own_pages_and_scripts_still_work(headers):
    c, *_ = app()
    assert c.post(BASE + "/digest/mark-sent", headers=headers).status_code == 200


# ---------- event streams ----------


def test_event_stream_answer_is_found_across_any_split():
    body = b'data: {"id": 1}\r\n\r\n: ping\n\ndata: {"id":\ndata: 2, "x": "\xc3\xa9"}\n\n'
    for size in (1, 3, len(body)):
        waiter = SseWaiter(2)
        found = [waiter(body[i:i + size]) for i in range(0, len(body), size)]
        assert found[-1] and found.count(True) == 1


async def test_a_long_event_stream_is_read_in_linear_time():
    waiter = SseWaiter(1)

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(2000):
                yield b"data: {}\n\n" * 20

    started = time.perf_counter()
    res = await SafeHttp(httpx.MockTransport(lambda _r: httpx.Response(200, stream=Stream()))).request(
        "POST", "https://m.example/", allowed_hosts=None, json={}, until=waiter, max_bytes=5_000_000)
    assert len(res.content) == 400_000 and time.perf_counter() - started < 3


# ---------- rate limits ----------


@pytest.mark.parametrize("path", [
    "/flows/default/run", "/runs", "/jobs/check-links", "/plugins/remotive/test", "/custom-plugins/test",
    "/custom-plugins/x/test"])
def test_expensive_routes_are_rate_limited(path):
    c, *_ = app(RATE_LIMIT_PER_MINUTE=1)
    c.post(BASE + path, json={})
    assert c.post(BASE + path, json={}).status_code == 429
