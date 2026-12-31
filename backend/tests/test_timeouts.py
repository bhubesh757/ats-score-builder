"""Slow models: a timeout is reported as such (504), never retried; thinking is capped for Gemini 3+ and OpenRouter."""
import json

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.gemini import GeminiClient, GeminiError
from app.main import create_app
from app.schemas import JD

KEY = "sk-or-v1-userkey-not-real-0123456789"


async def _no_sleep(_):
    return None


def test_timeout_is_504_timeout_and_not_retried():
    calls = []

    def handle(req):
        calls.append(req)
        raise httpx.ReadTimeout("slow", request=req)

    app = create_app(Settings(_env_file=None, GEMINI_API_KEY=""))
    app.state.gemini_transport = httpx.MockTransport(handle)
    app.state.sleep = _no_sleep
    r = TestClient(app).post("/api/llm/test", json={}, headers={"X-LLM-Key": KEY})
    assert r.status_code == 504 and r.json()["error"]["kind"] == "timeout"
    assert "faster model" in r.json()["error"]["message"]
    assert len(calls) == 1


def _gemini_ok():
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps({"title": "SRE"})}]}}]})


async def test_gemini3_caps_thinking_and_drops_it_if_refused():
    bodies = []

    def handle(req):
        body = json.loads(req.content)
        bodies.append(body)
        if "thinkingConfig" in body["generationConfig"]:
            return httpx.Response(400, json={"error": {"message": 'Unknown name "thinkingLevel" at generation_config.thinking_config'}})
        return _gemini_ok()

    c = GeminiClient("k", "gemini-3-flash-preview", transport=httpx.MockTransport(handle), sleep=_no_sleep)
    jd = await c.generate_json(system="s", prompt="p", json_schema={"type": "object"}, model_cls=JD)
    assert jd.title == "SRE"
    assert bodies[0]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "low"}
    assert "thinkingConfig" not in bodies[1]["generationConfig"]
    # remembered: the next call does not try again
    await c.generate_json(system="s", prompt="p", json_schema={"type": "object"}, model_cls=JD)
    assert "thinkingConfig" not in bodies[2]["generationConfig"]


async def test_older_gemini_models_get_no_thinking_config():
    bodies = []

    def handle(req):
        bodies.append(json.loads(req.content))
        return _gemini_ok()

    c = GeminiClient("k", "gemini-2.5-flash", transport=httpx.MockTransport(handle), sleep=_no_sleep)
    await c.generate_json(system="s", prompt="p", json_schema={"type": "object"}, model_cls=JD)
    assert "thinkingConfig" not in bodies[0]["generationConfig"]


async def test_gemini_timeout_raises_timeout_kind():
    def handle(req):
        raise httpx.ReadTimeout("slow", request=req)

    c = GeminiClient("k", "gemini-3.8-flash", transport=httpx.MockTransport(handle), sleep=_no_sleep, timeout=5)
    try:
        await c.generate_json(system="s", prompt="p", json_schema={"type": "object"}, model_cls=JD)
        raise AssertionError("expected a timeout")
    except GeminiError as e:
        assert e.kind == "timeout" and "5 seconds" in e.message


def test_openrouter_requests_low_reasoning():
    seen = []

    def handle(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok": true}'}}]})

    app = create_app(Settings(_env_file=None, GEMINI_API_KEY=""))
    app.state.gemini_transport = httpx.MockTransport(handle)
    r = TestClient(app).post("/api/llm/test", json={}, headers={"X-LLM-Key": KEY, "X-LLM-Provider": "openrouter"})
    assert r.status_code == 200
    assert seen[0]["reasoning"] == {"effort": "low", "exclude": True}
