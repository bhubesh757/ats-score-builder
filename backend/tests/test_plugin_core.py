import httpx
import pytest

from app.jobradar.plugins import pathlang, template
from app.jobradar.plugins.netguard import SafeHttp, public_ip
from app.jobradar.plugins.schema import schema_issues, validate_config, with_defaults
from app.jobradar.plugins.secrets import redact
from app.jobradar.sources.base import SourceError


@pytest.mark.parametrize("ip,ok", [
    ("93.184.216.34", True), ("2606:4700::1111", True), ("127.0.0.1", False), ("10.1.2.3", False),
    ("192.168.1.1", False), ("172.16.0.1", False), ("169.254.169.254", False), ("100.64.0.1", False),
    ("0.0.0.0", False), ("224.0.0.1", False), ("::1", False), ("fe80::1", False), ("fc00::1", False),
    ("::ffff:127.0.0.1", False), ("::ffff:10.0.0.1", False), ("64:ff9b::7f00:1", False), ("2002:7f00:1::", False),
])
def test_public_ip(ip, ok):
    assert public_ip(ip) is ok


def guard(handler, ips=("93.184.216.34",), **kw):
    async def resolve(host, port):
        return list(ips) if not host.startswith("internal") else ["10.0.0.5"]

    return SafeHttp(httpx.MockTransport(handler), resolve, **kw)


async def code_of(http, url, allowed=None, **kw):
    with pytest.raises(SourceError) as e:
        await http.request(kw.pop("method", "GET"), url, allowed_hosts=allowed, **kw)
    return e.value.code


def ok(_):
    return httpx.Response(200, text="ok")


@pytest.mark.parametrize("url", [
    "http://example.com/", "https://user:pw@example.com/", "https://example.com:8443/", "https://127.0.0.1/",
    "https://[::1]/", "https://[::ffff:127.0.0.1]/", "https://169.254.169.254/latest", "https://internal.example/",
    "ftp://example.com/",
])
async def test_blocked_urls(url):
    assert await code_of(guard(ok), url) == "blocked"


async def test_one_private_address_among_public_ones_blocks():
    assert await code_of(guard(ok, ips=("93.184.216.34", "127.0.0.1")), "https://example.com/") == "blocked"


async def test_env_flags_allow_http_and_private():
    http = guard(ok, ips=("127.0.0.1",), allow_private=True, allow_http=True)
    assert (await http.request("GET", "http://localhost.test:8000/", allowed_hosts=None)).text == "ok"


async def test_allowed_hosts():
    http = guard(ok)
    await http.request("GET", "https://a.recruitee.com/", allowed_hosts=["*.recruitee.com"])
    assert await code_of(http, "https://recruitee.com.evil.com/", ["*.recruitee.com"]) == "blocked"
    assert await code_of(http, "https://linkedin.com/x", deny_hosts=("linkedin.com",)) == "blocked"


async def test_redirects_are_rechecked_and_limited():
    def h(req):
        where = {"/private": "https://internal.example/", "/http": "http://example.com/", "/loop": "/loop"}
        return httpx.Response(302, headers={"location": where[req.url.path]})

    for path, code in (("private", "blocked"), ("http", "blocked"), ("loop", "network")):
        assert await code_of(guard(h), f"https://example.com/{path}") == code
    assert await code_of(guard(h), "https://example.com/private", ["example.com"]) == "blocked"


async def test_cross_host_redirect_drops_secret_headers_and_refuses_secret_urls():
    seen = []

    def h(req):
        seen.append(req)
        if req.url.host == "example.com":
            return httpx.Response(302, headers={"location": "https://other.com/x"})
        return httpx.Response(200)

    await guard(h).request("GET", "https://example.com/", allowed_hosts=None, secret_headers=["X-Key"],
                           headers={"Authorization": "Bearer s", "X-Key": "s", "Accept": "*/*"})
    assert "authorization" not in seen[1].headers and "x-key" not in seen[1].headers
    assert seen[1].headers["accept"] == "*/*" and seen[1].headers["host"] == "other.com"
    assert await code_of(guard(h), "https://example.com/", secret_payload=True) == "blocked"


async def test_post_is_not_redirected():
    res = await guard(lambda r: httpx.Response(302, headers={"location": "https://other.com/"})).request(
        "POST", "https://example.com/", allowed_hosts=None, json={})
    assert res.status_code == 302


async def test_oversize_response():
    assert await code_of(guard(lambda r: httpx.Response(200, content=b"x" * 2000)), "https://example.com/",
                         max_bytes=1000) == "too_large"


async def test_pins_the_checked_address(monkeypatch):
    seen = {}

    class Capture(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            seen.update(url=str(request.url), host=request.headers["host"], sni=request.extensions["sni_hostname"])
            return httpx.Response(200)

    async def resolve(host, port):
        return ["93.184.216.34"]

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(**{**kw, "transport": Capture()}))
    await SafeHttp(None, resolve).request("GET", "https://example.com/a?b=1", allowed_hosts=None)
    assert seen == {"url": "https://93.184.216.34/a?b=1", "host": "example.com", "sni": "example.com"}


def test_paths():
    data = {"data": {"jobs": [{"t": "A", "loc": ["x", "y"], "n": 0}, {"name": "B"}]}}
    assert [pathlang.scalar("t|name", j) for j in pathlang.items("data.jobs[*]", data)] == ["A", "B"]
    first = data["data"]["jobs"][0]
    assert pathlang.scalar("loc[*]", first) == "x, y" and pathlang.scalar("loc", first) == "x, y"
    assert pathlang.scalar("loc[1]", first) == "y" and pathlang.scalar("n", first) == "0"
    assert pathlang.scalar("missing.deeper", first) == "" and pathlang.scalar(".", "v") == "v"
    assert pathlang.items("[*]", [1, 2]) == [1, 2] and pathlang.items("jobs[*]", {"jobs": []}) == []
    assert pathlang.items("nothing[*]", data) is None
    for bad in ("", "a..b", "a.[0]", "a b", "a[x]", ".".join("a" * 11), "a" * 201):
        with pytest.raises(pathlang.PathError):
            pathlang.parse(bad)


def test_templates():
    values = {"config": {"q": "a b/c&d", "tags": ["x", "y"], "n": 3}, "secrets": {"url": "https://h.com/T"}}
    assert template.render_url("https://x.com/s/{{config.q}}?q={{config.q}}", values) \
        == "https://x.com/s/a%20b%2Fc%26d?q=a%20b%2Fc%26d"
    assert template.render_url("{{secrets.url}}", values) == "https://h.com/T"
    for url in ("https://{{config.q}}/", "https://x.com:{{config.n}}/", "{{config.q}}/path"):
        with pytest.raises(template.TemplateError):
            template.render_url(url, values)
    assert template.render_json({"a": "{{config.tags}}", "b": "{{config.n}}", "c": "n={{config.n}}"}, values) \
        == {"a": ["x", "y"], "b": 3, "c": "n=3"}
    for bad in ("{{ config.q + 1 }}", "{{}}", "{{config.q"):
        with pytest.raises(template.TemplateError):
            template.names(bad)
    with pytest.raises(template.TemplateError):
        template.render_headers({"A": "{{config.h}}"}, {"config": {"h": "x\r\nB: 1"}})


def test_config_schema():
    schema = {"type": "object", "required": ["q"], "properties": {
        "q": {"type": "string", "maxLength": 3}, "n": {"type": "integer", "minimum": 1, "maximum": 5, "default": 2},
        "p": {"type": "array", "items": {"type": "string", "enum": ["a", "b"]}},
        "r": {"type": "array", "items": {"type": "object", "properties": {"url": {"type": "string"}},
                                          "required": ["url"]}}}}
    assert not schema_issues(schema)
    clean, errors = validate_config(schema, {"q": "ab", "junk": 1, "p": ["a"], "r": [{"url": "u", "x": 1}]})
    assert not errors and clean == {"q": "ab", "p": ["a"], "r": [{"url": "u"}]}
    assert with_defaults(schema, clean)["n"] == 2
    _, errors = validate_config(schema, {"n": 9, "p": ["z"], "r": [{}]})
    assert {e[0] for e in errors} == {"q", "n", "p", "r"}
    assert validate_config(schema, {"q": "ab", "n": True})[1] == [("n", "must be a number")]
    bad = schema_issues({"type": "object", "properties": {"1": {}, "a": {"type": "object"}, "b": {"$ref": "x", "type": "string"}}})
    assert [p for p, _ in bad] == ["configSchema.properties.1", "configSchema.properties.a.type", "configSchema.properties.b.$ref"]


def test_redact():
    out = redact("key=a b/c url https://x.com/p/a%20b%2Fc?token=zz and a+b%2Fc", ["a b/c"])
    assert "a b/c" not in out and "a%20b" not in out and "token" not in out and out.count("***") == 3
