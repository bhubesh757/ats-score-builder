import json
import logging

import httpx
import pytest

from app.gemini import GeminiClient, GeminiError
from app.schemas import JD, JD_JSON_SCHEMA
from tests.conftest import KEY, envelope

GOOD = {"title": "Eng", "seniority": "mid", "mustHave": ["Python"], "niceToHave": [], "responsibilities": [], "keywordsWithSynonyms": []}
slept: list[float] = []


async def fake_sleep(s):
    slept.append(s)


def client(handler, key=KEY) -> GeminiClient:
    slept.clear()
    return GeminiClient(key, "gemini-3.8-flash", transport=httpx.MockTransport(handler), sleep=fake_sleep)


async def run(c: GeminiClient) -> JD:
    return await c.generate_json(system="sys", prompt="hello", json_schema=JD_JSON_SCHEMA, model_cls=JD)


async def test_success_request_shape_and_key_only_in_header():
    seen: list[httpx.Request] = []

    def h(req):
        seen.append(req)
        return envelope(GOOD)

    jd = await run(client(h))
    assert jd.title == "Eng"
    req = seen[0]
    assert req.headers["x-goog-api-key"] == KEY
    assert KEY not in str(req.url) and KEY not in req.content.decode()
    assert str(req.url).endswith("/models/gemini-3.8-flash:generateContent")
    body = json.loads(req.content)
    gc = body["generationConfig"]
    assert gc["temperature"] == 0.2 and gc["responseMimeType"] == "application/json"
    assert "responseJsonSchema" in gc and "responseSchema" not in gc
    assert body["systemInstruction"]["parts"][0]["text"] == "sys"


async def test_strips_markdown_fences():
    assert (await run(client(lambda r: envelope("```json\n" + json.dumps(GOOD) + "\n```")))).title == "Eng"


async def test_retry_once_on_invalid_json_with_error_appended():
    prompts = []

    def h(req):
        prompts.append(json.loads(req.content)["contents"][0]["parts"][0]["text"])
        return envelope("not json{") if len(prompts) == 1 else envelope(GOOD)

    assert (await run(client(h))).title == "Eng"
    assert len(prompts) == 2 and "previous output was invalid" in prompts[1] and "Invalid JSON" in prompts[1]


async def test_invalid_twice_raises_invalid_response():
    n = 0

    def h(req):
        nonlocal n
        n += 1
        return envelope({"mustHave": "oops"})

    with pytest.raises(GeminiError) as e:
        await run(client(h))
    assert e.value.kind == "invalid_response" and n == 2


async def test_no_key():
    with pytest.raises(GeminiError) as e:
        await run(client(lambda r: envelope(GOOD), key=""))
    assert e.value.kind == "no_key"


@pytest.mark.parametrize("status", [400, 401, 403])
async def test_auth_no_retry(status):
    n = 0

    def h(req):
        nonlocal n
        n += 1
        return httpx.Response(status, json={"error": {"message": "API key not valid"}})

    with pytest.raises(GeminiError) as e:
        await run(client(h))
    assert e.value.kind == "auth" and n == 1 and KEY not in e.value.message


async def test_not_found():
    with pytest.raises(GeminiError) as e:
        await run(client(lambda r: httpx.Response(404, json={})))
    assert e.value.kind == "not_found"


async def test_quota_retries_once_with_backoff_then_succeeds():
    n = 0

    def h(req):
        nonlocal n
        n += 1
        return httpx.Response(429, json={}) if n == 1 else envelope(GOOD)

    assert (await run(client(h))).title == "Eng"
    assert n == 2 and slept == [2.0]


async def test_quota_twice_fails():
    n = 0

    def h(req):
        nonlocal n
        n += 1
        return httpx.Response(429, json={})

    with pytest.raises(GeminiError) as e:
        await run(client(h))
    assert e.value.kind == "quota" and n == 2


@pytest.mark.parametrize("status", [500, 503, 408])
async def test_server_error_one_retry(status):
    n = 0

    def h(req):
        nonlocal n
        n += 1
        return httpx.Response(status, text="boom")

    with pytest.raises(GeminiError) as e:
        await run(client(h))
    assert e.value.kind == "server" and n == 2 and slept == [1.0]


async def test_network_error_has_no_key_or_url_in_message():
    def h(req):
        raise httpx.ConnectError(f"cannot connect {req.url} {req.headers['x-goog-api-key']}")

    with pytest.raises(GeminiError) as e:
        await run(client(h))
    assert e.value.kind == "network" and KEY not in e.value.message and "http" not in e.value.message


async def test_schema_fallback_once():
    keys = []

    def h(req):
        gc = json.loads(req.content)["generationConfig"]
        keys.append("responseJsonSchema" if "responseJsonSchema" in gc else "responseSchema")
        if len(keys) == 1:
            return httpx.Response(400, json={"error": {"message": "Invalid JSON payload: unknown field in response schema"}})
        return envelope(GOOD)

    assert (await run(client(h))).title == "Eng"
    assert keys == ["responseJsonSchema", "responseSchema"]


async def test_key_never_logged(caplog):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(GeminiError):
        await run(client(lambda r: httpx.Response(403, json={"error": {"message": "denied"}})))
    assert KEY not in caplog.text
