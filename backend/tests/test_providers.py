"""Multi-provider: the registry, /api/providers, live/static model lists, X-LLM-Provider routing and per-provider keys."""
import json

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.providers import PROVIDERS, active_providers
from app.store import KeyBox, MemoryStore, workspace_id

WS = "w" * 40
OTHER = "o" * 40
SECRET = Fernet.generate_key().decode()
ANT_KEY = "sk-ant-api03-user-key-not-real-wxyz"
GROQ_KEY = "gsk_user_key_not_real_0123456789"
GEM_KEY = "AIzaUserKeyNotReal0123456789"
OAI_KEY = "sk-proj-user-key-not-real-9876"


async def _no_sleep(_):
    return None


class Fake:
    """One mock transport for chat calls and model listings; records every request."""

    def __init__(self, list_status: int = 200):
        self.requests: list[httpx.Request] = []
        self.list_status = list_status
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        url = str(req.url)
        if req.method == "GET":
            if self.list_status != 200:
                return httpx.Response(self.list_status, json={"error": {"message": "nope"}})
            if "openrouter.ai" in url:
                return httpx.Response(200, json={"data": [
                    {"id": "google/gemini-3.8-flash", "name": "Google: Gemini 3.8 Flash",
                     "architecture": {"output_modalities": ["text"]}},
                    {"id": "google/gemini-3.8-flash:batch", "name": "batch", "architecture": {"output_modalities": ["text"]}},
                    {"id": "google/gemini-nano-banana-3", "name": "img",
                     "architecture": {"output_modalities": ["image", "text"]}},
                    {"id": "anthropic/claude-opus-5.6", "name": "Anthropic: Claude Opus 5.6",
                     "architecture": {"output_modalities": ["text"]}},
                ]})
            if "generativelanguage" in url:
                return httpx.Response(200, json={"models": [
                    {"name": "models/gemini-4-hydrogen", "displayName": "Gemini Hydrogen",
                     "supportedGenerationMethods": ["generateContent", "countTokens"]},
                    {"name": "models/text-embedding-005", "displayName": "Embedding",
                     "supportedGenerationMethods": ["embedContent"]},
                ]})
            return httpx.Response(200, json={"data": [
                {"id": "model-a", "display_name": "Model A"}, {"id": "whisper-large-v3"}, {"id": "model-b"}]})
        if "generativelanguage" in url:
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": '```json\n{"ok": true}\n```'}}]})

    def chats(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == "POST"]


def api(fake: Fake | None = None, store=None, **kw) -> TestClient:
    kw.setdefault("GEMINI_API_KEY", "")
    app = create_app(Settings(_env_file=None, SETTINGS_SECRET=kw.pop("SETTINGS_SECRET", SECRET), **kw))
    app.state.store = store
    app.state.sleep = _no_sleep
    if fake is not None:
        app.state.gemini_transport = fake.transport
    return TestClient(app)


def h(ws=WS, provider=None, key=None):
    out = {"X-Workspace": ws}
    if provider:
        out["X-LLM-Provider"] = provider
    if key:
        out["X-LLM-Key"] = key
    return out


@pytest.fixture(autouse=True)
def _fresh_model_cache(monkeypatch):
    from app import routes
    from app.providers import ModelCache

    monkeypatch.setattr(routes, "_model_cache", ModelCache())


# ---------- registry ----------

def test_registry_shape():
    ids = [p.id for p in PROVIDERS]
    assert len(ids) == len(set(ids))
    assert {"openrouter", "gemini", "openai", "anthropic", "groq", "mistral", "deepseek", "xai", "together"} <= set(ids)
    for p in PROVIDERS:
        assert p.kind in ("gemini", "openai_compat") and p.needs_key and p.base_url.startswith("https://")
        assert p.models and p.default_model in {m for m, _ in p.models}
        assert p.key_url.startswith("https://") and p.env_key
    assert "ollama" not in ids and "mock" not in ids


def test_ollama_and_mock_are_only_offered_when_configured():
    base = [p.id for p in active_providers(Settings(_env_file=None, GEMINI_API_KEY=""))]
    assert "ollama" not in base and "mock" not in base
    s = Settings(_env_file=None, GEMINI_API_KEY="", OLLAMA_BASE_URL="http://localhost:11434/v1", LLM_PROVIDER="mock")
    extra = {p.id: p for p in active_providers(s)}
    assert extra["ollama"].needs_key is False and extra["ollama"].base_url == "http://localhost:11434/v1"
    assert extra["mock"].needs_key is False


# ---------- /api/providers and /api/health ----------

def test_providers_endpoint_lists_all_with_server_key_flags_and_no_secrets():
    c = api(GEMINI_API_KEY="AIza-server-secret-key", ANTHROPIC_API_KEY="sk-ant-server-secret")
    r = c.get("/api/providers")
    assert r.status_code == 200
    body = r.json()
    assert body["defaultProvider"] == "gemini"
    by_id = {p["id"]: p for p in body["providers"]}
    assert set(by_id["gemini"]) == {"id", "label", "kind", "keyUrl", "keyPrefix", "defaultModel", "models", "needsKey",
                                    "serverKey"}
    assert by_id["gemini"]["serverKey"] is True and by_id["anthropic"]["serverKey"] is True
    assert by_id["openrouter"]["serverKey"] is False and by_id["groq"]["serverKey"] is False
    assert by_id["gemini"]["kind"] == "gemini" and by_id["openai"]["kind"] == "openai_compat"
    assert all({"id", "label"} == set(m) for m in by_id["openrouter"]["models"])
    assert "secret" not in r.text
    assert c.get("/api/health").json()["providers"] == [p["id"] for p in body["providers"]]


# ---------- model listing ----------

def test_openrouter_models_are_live_text_only_and_need_no_key():
    fake = Fake()
    c = api(fake)
    r = c.get("/api/providers/openrouter/models")
    assert r.status_code == 200
    assert r.json() == {"source": "live", "models": [
        {"id": "google/gemini-3.8-flash", "label": "Google: Gemini 3.8 Flash"},
        {"id": "anthropic/claude-opus-5.6", "label": "Anthropic: Claude Opus 5.6"}]}
    req = fake.requests[0]
    assert str(req.url) == "https://openrouter.ai/api/v1/models" and "authorization" not in req.headers
    c.get("/api/providers/openrouter/models")
    assert len(fake.requests) == 1  # cached


def test_gemini_models_live_with_the_user_key():
    fake = Fake()
    r = api(fake).get("/api/providers/gemini/models", headers=h(key=GEM_KEY))
    assert r.json() == {"source": "live", "models": [{"id": "gemini-4-hydrogen", "label": "Gemini Hydrogen"}]}
    req = fake.requests[0]
    assert req.url.host == "generativelanguage.googleapis.com" and req.headers["x-goog-api-key"] == GEM_KEY
    assert GEM_KEY not in r.text


def test_openai_compatible_models_live_with_bearer_and_anthropic_with_x_api_key():
    fake = Fake()
    c = api(fake)
    r = c.get("/api/providers/groq/models", headers=h(key=GROQ_KEY))
    assert r.json()["source"] == "live" and [m["id"] for m in r.json()["models"]] == ["model-a", "model-b"]
    assert r.json()["models"][0]["label"] == "Model A"
    assert str(fake.requests[0].url) == "https://api.groq.com/openai/v1/models"
    assert fake.requests[0].headers["authorization"] == f"Bearer {GROQ_KEY}"
    c.get("/api/providers/anthropic/models", headers=h(key=ANT_KEY))
    a = fake.requests[1]
    assert a.url.host == "api.anthropic.com" and a.headers["x-api-key"] == ANT_KEY and "authorization" not in a.headers
    assert a.headers["anthropic-version"]


def test_models_fall_back_to_the_static_list():
    fake = Fake()
    r = api(fake).get("/api/providers/anthropic/models")  # no key anywhere: no call at all
    assert r.json()["source"] == "static" and not fake.requests
    assert {"id": "claude-sonnet-5-6", "label": "Claude Sonnet 5.6"} in r.json()["models"]
    bad = Fake(list_status=500)
    r2 = api(bad).get("/api/providers/xai/models", headers=h(key="xai-user-key-not-real"))
    assert r2.json()["source"] == "static" and len(bad.requests) == 1


def test_models_use_the_saved_workspace_key():
    fake = Fake()
    c = api(fake, store=MemoryStore())
    c.put("/api/settings", headers=h(), json={"keys": {"groq": GROQ_KEY}})
    assert c.get("/api/providers/groq/models", headers=h()).json()["source"] == "live"
    assert fake.requests[0].headers["authorization"] == f"Bearer {GROQ_KEY}"


def test_models_unknown_provider_is_400():
    r = api(Fake()).get("/api/providers/nope/models")
    assert r.status_code == 400 and r.json()["error"]["kind"] == "bad_request"


# ---------- X-LLM-Provider routing ----------

def test_gemini_with_the_user_key_goes_native_with_x_goog_api_key():
    fake = Fake()
    r = api(fake).post("/api/llm/test", headers=h(provider="gemini", key=GEM_KEY), json={"model": "gemini-4-hydrogen"})
    assert r.status_code == 200, r.text
    assert r.json()["provider"] == "gemini" and r.json()["model"] == "gemini-4-hydrogen" and r.json()["keySource"] == "user"
    req = fake.chats()[0]
    assert str(req.url) == "https://generativelanguage.googleapis.com/v1beta/models/gemini-4-hydrogen:generateContent"
    assert req.headers["x-goog-api-key"] == GEM_KEY and "authorization" not in req.headers
    assert GEM_KEY not in r.text


def test_openai_with_the_user_key_uses_bearer_and_no_temperature():
    fake = Fake()
    r = api(fake).post("/api/llm/test", headers=h(provider="openai", key=OAI_KEY), json={})
    assert r.status_code == 200, r.text
    assert r.json()["model"] == "gpt-6.1-terra" and r.json()["provider"] == "openai"
    req = fake.chats()[0]
    assert str(req.url) == "https://api.openai.com/v1/chat/completions"
    assert req.headers["authorization"] == f"Bearer {OAI_KEY}"
    body = json.loads(req.content)
    assert "temperature" not in body and body["response_format"] == {"type": "json_object"}


def test_anthropic_uses_its_openai_compatible_endpoint_without_json_mode():
    fake = Fake()
    r = api(fake).post("/api/llm/test", headers=h(provider="anthropic", key=ANT_KEY), json={"model": "claude-haiku-5-5"})
    assert r.status_code == 200, r.text
    req = fake.chats()[0]
    assert str(req.url) == "https://api.anthropic.com/v1/chat/completions"
    assert req.headers["authorization"] == f"Bearer {ANT_KEY}"
    body = json.loads(req.content)
    assert body["model"] == "claude-haiku-5-5" and "response_format" not in body and "temperature" not in body
    assert body["max_tokens"] > 0


def test_groq_routing_and_openrouter_bare_gemini_mapping():
    fake = Fake()
    c = api(fake)
    c.post("/api/llm/test", headers=h(provider="groq", key=GROQ_KEY), json={"model": "llama-3.3-70b-versatile"})
    assert str(fake.chats()[0].url) == "https://api.groq.com/openai/v1/chat/completions"
    r = c.post("/api/llm/test", headers=h(provider="openrouter", key="sk-or-v1-user-not-real-1234"),
               json={"model": "gemini-3.8-flash"})
    assert r.json()["model"] == "google/gemini-3.8-flash"
    r2 = c.post("/api/llm/test", headers=h(provider="openrouter", key="sk-or-v1-user-not-real-1234"),
                json={"model": "meta-llama/llama-4-maverick"})
    assert r2.json()["model"] == "meta-llama/llama-4-maverick"


def test_unknown_provider_header_is_400():
    fake = Fake()
    r = api(fake).post("/api/llm/test", headers=h(provider="bogus", key=GROQ_KEY), json={})
    assert r.status_code == 400 and r.json()["error"]["kind"] == "bad_request" and not fake.requests


def test_no_key_for_the_chosen_provider_is_503_naming_it():
    fake = Fake()
    r = api(fake, GEMINI_API_KEY="AIza-server-key").post("/api/llm/test", headers=h(provider="anthropic"), json={})
    assert r.status_code == 503 and r.json()["error"]["kind"] == "no_key"
    assert "Anthropic (Claude)" in r.json()["error"]["message"] and not fake.requests


def test_server_env_key_serves_its_provider_with_allowed_models_only():
    fake = Fake()
    c = api(fake, GEMINI_API_KEY="AIza-server-key")
    ok = c.post("/api/llm/test", headers=h(provider="gemini"), json={"model": "gemini-3.7-flash"})
    assert ok.status_code == 200 and ok.json()["keySource"] == "server"
    assert fake.chats()[0].headers["x-goog-api-key"] == "AIza-server-key"
    assert c.post("/api/llm/test", headers=h(provider="gemini"), json={"model": "gemini-4-carbon"}).status_code == 400
    # a provider's own env key works too, limited to its curated list
    c2 = api(fake, GROQ_API_KEY="gsk_server_key_123456")
    assert c2.post("/api/llm/test", headers=h(provider="groq"), json={}).json()["keySource"] == "server"
    assert c2.post("/api/llm/test", headers=h(provider="groq"), json={"model": "something-else"}).status_code == 400


def test_user_keys_allow_any_well_formed_model_id():
    c = api(Fake())
    assert c.post("/api/llm/test", headers=h(provider="openai", key=OAI_KEY), json={"model": "gpt-9-new"}).status_code == 200
    bad = c.post("/api/llm/test", headers=h(provider="openai", key=OAI_KEY), json={"model": "bad model!"})
    assert bad.status_code == 400


def test_ollama_needs_no_key():
    fake = Fake()
    c = api(fake, OLLAMA_BASE_URL="http://nova:11434/v1", OLLAMA_MODEL="qwen3")
    r = c.post("/api/llm/test", headers=h(provider="ollama"), json={})
    assert r.status_code == 200 and r.json()["model"] == "qwen3"
    req = fake.chats()[0]
    assert str(req.url) == "http://nova:11434/v1/chat/completions" and "authorization" not in req.headers
    assert c.get("/api/providers/ollama/models").json()["source"] == "live"


def test_usage_log_records_the_real_provider_and_model():
    store = MemoryStore()
    api(Fake(), store=store).post("/api/llm/test", headers=h(provider="anthropic", key=ANT_KEY), json={})
    row = store.usage[0]
    assert (row["provider"], row["model"], row["status"]) == ("anthropic", "claude-sonnet-5-6", 200)
    assert ANT_KEY not in json.dumps(store.usage)


def test_cors_allows_the_provider_header():
    r = api().options("/api/llm/test", headers={
        "Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type,x-llm-provider,x-llm-key,x-workspace"})
    assert r.status_code == 200 and "x-llm-provider" in r.headers["access-control-allow-headers"].lower()


# ---------- per-provider saved keys ----------

def test_per_provider_keys_are_saved_encrypted_and_isolated():
    store = MemoryStore()
    fake = Fake()
    c = api(fake, store=store)
    r = c.put("/api/settings", headers=h(), json={"provider": "anthropic", "model": "claude-opus-5-6",
                                                  "keys": {"anthropic": ANT_KEY, "groq": GROQ_KEY}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["provider"] == "anthropic" and body["model"] == "claude-opus-5-6"
    assert body["keys"]["anthropic"] == {"hasKey": True, "keyHint": "…wxyz"}
    assert body["keys"]["groq"]["hasKey"] is True and body["keys"]["openai"] == {"hasKey": False, "keyHint": None}
    assert (body["hasKey"], body["keyHint"]) == (True, "…wxyz")  # top level follows the saved provider
    assert ANT_KEY not in r.text and GROQ_KEY not in r.text
    raw = store.settings[workspace_id(WS)]
    assert ANT_KEY not in json.dumps(raw)
    assert KeyBox(SECRET).open(json.loads(raw["api_keys_enc"])["anthropic"]) == ANT_KEY

    t = c.post("/api/llm/test", headers=h(provider="anthropic"), json={})
    assert t.json()["keySource"] == "saved" and fake.chats()[-1].headers["authorization"] == f"Bearer {ANT_KEY}"
    t2 = c.post("/api/llm/test", headers=h(provider="groq"), json={})
    assert fake.chats()[-1].headers["authorization"] == f"Bearer {GROQ_KEY}" and t2.json()["provider"] == "groq"
    # other providers and other workspaces do not get these keys
    assert c.post("/api/llm/test", headers=h(provider="openai"), json={}).status_code == 503
    assert c.post("/api/llm/test", headers=h(OTHER, provider="anthropic"), json={}).status_code == 503
    # a legacy client (no provider header) only ever uses the OpenRouter key
    assert c.post("/api/llm/test", headers=h(), json={}).status_code == 503

    # "" deletes one key; others stay
    after = c.put("/api/settings", headers=h(), json={"keys": {"groq": ""}}).json()
    assert after["keys"]["groq"]["hasKey"] is False and after["keys"]["anthropic"]["hasKey"] is True


def test_legacy_api_key_follows_the_provider_and_legacy_column_reads_as_openrouter():
    store = MemoryStore()
    c = api(store=store)
    r = c.put("/api/settings", headers=h(), json={"provider": "groq", "apiKey": GROQ_KEY}).json()
    assert r["keys"]["groq"]["hasKey"] is True and r["keys"]["openrouter"]["hasKey"] is False
    # a row written by the old build: only api_key_enc / key_hint
    store.settings[workspace_id(OTHER)] = {"api_key_enc": KeyBox(SECRET).seal("sk-or-v1-old-key-1234"), "key_hint": "…1234"}
    old = c.get("/api/settings", headers=h(OTHER)).json()
    assert old["keys"]["openrouter"] == {"hasKey": True, "keyHint": "…1234"} and old["hasKey"] is True


def test_settings_validation():
    c = api(store=MemoryStore())
    assert c.put("/api/settings", headers=h(), json={"provider": "nope"}).status_code == 400
    assert c.put("/api/settings", headers=h(), json={"keys": {"nope": GROQ_KEY}}).status_code == 400
    assert c.put("/api/settings", headers=h(), json={"keys": {"groq": "has spaces in it"}}).status_code == 400
    assert c.put("/api/settings", headers=h(), json={"keys": {"groq": "short"}}).status_code == 400
    assert c.put("/api/settings", headers=h(), json={"provider": "openai", "model": "gpt-9-new"}).status_code == 200
    assert c.put("/api/settings", headers=h(), json={"model": "bad model!"}).status_code == 400
    nosecret = api(store=MemoryStore(), SETTINGS_SECRET="")
    assert nosecret.put("/api/settings", headers=h(), json={"keys": {"groq": GROQ_KEY}}).status_code == 503
