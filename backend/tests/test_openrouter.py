"""OpenRouter: the server key, the user's own key (X-LLM-Key) and the key test endpoint."""
import json

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.llm import OpenAICompatClient, make_client, openrouter_model, provider_configured
from app.main import create_app
from tests.conftest import JD_DATA

USER_KEY = "sk-or-v1-userkey-not-real-0123456789"


async def _no_sleep(_):
    return None


class FakeOpenRouter:
    def __init__(self, status: int = 200, content: str = '{"ok": true}'):
        self.status, self.content = status, content
        self.requests: list[httpx.Request] = []
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "nope"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": self.content}}]})


def api(fake: FakeOpenRouter, **kw) -> TestClient:
    app = create_app(Settings(_env_file=None, **kw))
    app.state.gemini_transport = fake.transport
    app.state.sleep = _no_sleep
    return TestClient(app)


def test_model_names_map_to_openrouter_ids():
    assert openrouter_model("gemini-3.8-flash") == "google/gemini-3.8-flash"
    assert openrouter_model("google/gemini-3.7-flash") == "google/gemini-3.7-flash"


def test_factory_openrouter_provider_and_user_key():
    s = Settings(_env_file=None, LLM_PROVIDER="openrouter", OPENROUTER_API_KEY="sk-or-server")
    c = make_client(s, "gemini-3.7-flash")
    assert isinstance(c, OpenAICompatClient) and c.model == "google/gemini-3.7-flash" and c.api_key == "sk-or-server"
    assert c.base_url == "https://openrouter.ai/api/v1"
    # a user key always goes to OpenRouter, even when the server is set to Gemini
    u = make_client(Settings(_env_file=None), None, api_key=USER_KEY)
    assert isinstance(u, OpenAICompatClient) and u.api_key == USER_KEY and u.model == "google/gemini-3.8-flash"
    assert provider_configured(s) and not provider_configured(Settings(_env_file=None, LLM_PROVIDER="openrouter"))


def test_key_test_passes_with_user_key_and_sends_it_only_as_bearer():
    fake = FakeOpenRouter()
    r = api(fake, GEMINI_API_KEY="").post(
        "/api/llm/test", json={"model": "gemini-3.5-flash-lite"}, headers={"X-LLM-Key": USER_KEY})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True and body["provider"] == "openrouter" and body["keySource"] == "user"
    assert body["model"] == "google/gemini-3.5-flash-lite"
    req = fake.requests[0]
    assert str(req.url) == "https://openrouter.ai/api/v1/chat/completions"
    assert req.headers["authorization"] == f"Bearer {USER_KEY}"
    assert json.loads(req.content)["model"] == "google/gemini-3.5-flash-lite"
    assert USER_KEY not in r.text


def test_key_test_reports_a_rejected_key():
    r = api(FakeOpenRouter(status=401)).post("/api/llm/test", json={}, headers={"X-LLM-Key": USER_KEY})
    assert r.status_code == 502 and r.json()["error"]["kind"] == "auth"
    assert USER_KEY not in r.text


def test_no_credits_is_quota_and_not_retried():
    fake = FakeOpenRouter(status=402)
    r = api(fake).post("/api/llm/test", json={}, headers={"X-LLM-Key": USER_KEY})
    assert r.status_code == 429 and r.json()["error"]["kind"] == "quota" and len(fake.requests) == 1


def test_malformed_key_is_refused_without_a_call():
    fake = FakeOpenRouter()
    r = api(fake).post("/api/llm/test", json={}, headers={"X-LLM-Key": "bad key with spaces"})
    assert r.status_code == 400 and r.json()["error"]["kind"] == "auth" and not fake.requests


def test_client_keys_can_be_turned_off():
    r = api(FakeOpenRouter(), ALLOW_CLIENT_KEYS=False).post("/api/llm/test", json={}, headers={"X-LLM-Key": USER_KEY})
    assert r.status_code == 400


def test_no_key_anywhere_is_no_key():
    fake = FakeOpenRouter()
    r = api(fake, LLM_PROVIDER="openrouter").post("/api/llm/test", json={})
    assert r.status_code == 503 and r.json()["error"]["kind"] == "no_key" and not fake.requests


def test_disallowed_model_is_refused():
    r = api(FakeOpenRouter()).post("/api/llm/test", json={"model": "gpt-5"}, headers={"X-LLM-Key": USER_KEY})
    assert r.status_code == 400


def test_user_key_drives_the_analyze_pipeline():
    resume = {"name": "A", "skills": [], "experience": [], "projects": [], "education": [], "certifications": []}
    fit = {"items": [], "titleDomainRelevance": 0.5, "notes": ""}

    def handle(req: httpx.Request) -> httpx.Response:
        prompt = json.loads(req.content)["messages"][1]["content"]
        payload = JD_DATA if "From this job description extract" in prompt else fit if "For each must-have" in prompt else resume
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(payload)}}]})

    fake = FakeOpenRouter()
    fake.transport = httpx.MockTransport(handle)
    r = api(fake, GEMINI_API_KEY="").post(
        "/api/analyze", json={"resumeText": "A\nEngineer", "jdText": "Backend role"}, headers={"X-LLM-Key": USER_KEY})
    assert r.status_code == 200, r.text
    assert r.json()["jd"]["title"] == JD_DATA["title"]


def test_cors_allows_the_key_header():
    r = api(FakeOpenRouter()).options("/api/llm/test", headers={
        "Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type,x-llm-key"})
    assert r.status_code == 200 and "x-llm-key" in r.headers["access-control-allow-headers"].lower()


def test_private_network_preflight_is_allowed_for_allowed_origins_only():
    c = api(FakeOpenRouter(), CORS_ORIGINS="https://bhubesh757.github.io")
    pre = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type",
           "Access-Control-Request-Private-Network": "true"}
    ok = c.options("/api/analyze", headers={"Origin": "https://bhubesh757.github.io", **pre})
    assert ok.status_code == 200 and ok.headers.get("access-control-allow-private-network") == "true"
    bad = c.options("/api/analyze", headers={"Origin": "https://evil.example", **pre})
    assert bad.status_code == 400 and "access-control-allow-origin" not in bad.headers
