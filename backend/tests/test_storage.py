"""Settings (encrypted key), role pack history and the usage log, against MemoryStore and (optionally) real Postgres."""
import json
import os

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.store import KeyBox, MemoryStore, workspace_id

WS = "w" * 40
OTHER = "o" * 40
KEY = "sk-or-v1-saved-key-not-real-0123456789abcd"
SECRET = Fernet.generate_key().decode()


async def _no_sleep(_):
    return None


def app_with(store, transport=None, **kw) -> TestClient:
    app = create_app(Settings(_env_file=None, GEMINI_API_KEY="", SETTINGS_SECRET=kw.pop("SETTINGS_SECRET", SECRET), **kw))
    app.state.store = store
    app.state.sleep = _no_sleep
    if transport is not None:
        app.state.gemini_transport = transport
    return TestClient(app)


def h(ws=WS, **extra):
    return {"X-Workspace": ws, **extra}


def ok_transport(seen: list):
    def handle(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok": true}'}}]})
    return httpx.MockTransport(handle)


def test_storage_disabled_without_a_store():
    c = TestClient(create_app(Settings(_env_file=None)))
    assert c.get("/api/health").json()["storage"] == "none"
    r = c.get("/api/history", headers=h())
    assert r.status_code == 503 and r.json()["error"]["kind"] == "storage_disabled"


def test_settings_round_trip_and_key_is_encrypted_at_rest():
    store = MemoryStore()
    c = app_with(store)
    empty = c.get("/api/settings", headers=h()).json()
    assert {k: empty[k] for k in ("provider", "model", "target", "hasKey", "keyHint")} == {
        "provider": None, "model": None, "target": None, "hasKey": False, "keyHint": None}
    assert empty["keys"]["openrouter"] == {"hasKey": False, "keyHint": None}
    r = c.put("/api/settings", headers=h(), json={"model": "gemini-3.7-flash", "target": 85, "apiKey": KEY})
    assert r.status_code == 200, r.text
    got = r.json()
    assert {k: got[k] for k in ("provider", "model", "target", "hasKey", "keyHint")} == {
        "provider": None, "model": "gemini-3.7-flash", "target": 85, "hasKey": True, "keyHint": "…abcd"}
    assert got["keys"]["openrouter"] == {"hasKey": True, "keyHint": "…abcd"}  # legacy apiKey = the OpenRouter key
    assert KEY not in r.text
    enc = store.settings[workspace_id(WS)]["api_key_enc"]
    assert KEY not in enc and KeyBox(SECRET).open(enc) == KEY
    assert WS not in store.settings  # only the hash of the workspace secret is kept
    # absent apiKey keeps the key; "" removes it
    assert c.put("/api/settings", headers=h(), json={"target": 90}).json()["hasKey"] is True
    assert c.put("/api/settings", headers=h(), json={"apiKey": ""}).json()["hasKey"] is False


def test_saved_key_is_used_when_the_browser_sends_none():
    seen: list = []
    c = app_with(MemoryStore(), transport=ok_transport(seen))
    c.put("/api/settings", headers=h(), json={"apiKey": KEY})
    r = c.post("/api/llm/test", headers=h(), json={})
    assert r.status_code == 200 and r.json()["keySource"] == "saved" and r.json()["provider"] == "openrouter"
    assert seen[0].headers["authorization"] == f"Bearer {KEY}"
    # another workspace does not get it
    r2 = c.post("/api/llm/test", headers=h(OTHER), json={})
    assert r2.status_code == 503 and r2.json()["error"]["kind"] == "no_key"


def test_key_cannot_be_saved_without_a_server_secret():
    c = app_with(MemoryStore(), SETTINGS_SECRET="")
    r = c.put("/api/settings", headers=h(), json={"apiKey": KEY})
    assert r.status_code == 503


def test_bad_inputs_are_refused():
    c = app_with(MemoryStore())
    assert c.get("/api/settings").status_code == 400                       # no workspace
    assert c.get("/api/settings", headers=h("short")).status_code == 400   # malformed workspace
    assert c.put("/api/settings", headers=h(), json={"model": "gpt-9"}).status_code == 400
    assert c.put("/api/settings", headers=h(), json={"apiKey": "has spaces in it"}).status_code == 400


def test_history_crud_is_scoped_to_the_workspace():
    c = app_with(MemoryStore())
    body = {"company": "Northwind", "roleTitle": "Backend Engineer", "scoreBefore": 61, "scoreAfter": 84,
            "data": {"analysis": {"x": 1}, "fixResult": None}}
    r = c.post("/api/history", headers=h(), json=body)
    assert r.status_code == 201
    pid = r.json()["id"]
    items = c.get("/api/history", headers=h()).json()["items"]
    assert [i["id"] for i in items] == [pid] and "data" not in items[0]
    assert c.get(f"/api/history/{pid}", headers=h()).json()["data"] == body["data"]
    assert c.get(f"/api/history/{pid}", headers=h(OTHER)).status_code == 404
    assert c.delete(f"/api/history/{pid}", headers=h(OTHER)).status_code == 404
    upd = {**body, "scoreAfter": 88, "data": {"drafts": {"note": "hi"}}}
    assert c.put(f"/api/history/{pid}", headers=h(), json=upd).status_code == 204
    assert c.put(f"/api/history/{pid}", headers=h(OTHER), json=upd).status_code == 404
    got = c.get(f"/api/history/{pid}", headers=h()).json()
    assert got["scoreAfter"] == 88 and got["data"] == {"drafts": {"note": "hi"}}
    assert c.delete(f"/api/history/{pid}", headers=h()).status_code == 204
    assert c.get("/api/history", headers=h()).json()["items"] == []


def test_usage_log_records_metadata_only():
    store = MemoryStore()
    seen: list = []
    c = app_with(store, transport=ok_transport(seen))
    c.post("/api/llm/test", headers=h(**{"X-LLM-Key": KEY}), json={"model": "gemini-3.5-flash-lite"})
    c.post("/api/llm/test", headers=h(), json={})  # no key anywhere -> 503 no_key
    rows = store.usage
    assert [(r["endpoint"], r["status"], r["error_kind"]) for r in rows] == [
        ("/api/llm/test", 200, None), ("/api/llm/test", 503, "no_key")]
    assert rows[0]["model"] == "google/gemini-3.5-flash-lite" and rows[0]["provider"] == "openrouter"
    assert KEY not in json.dumps(rows) and WS not in json.dumps(rows)
    u = c.get("/api/usage", headers=h()).json()
    assert (u["requests"], u["errors"]) == (2, 1)


# ---------- real PostgreSQL (set TEST_DATABASE_URL to run) ----------

PG = os.environ.get("TEST_DATABASE_URL")


@pytest.mark.skipif(not PG, reason="TEST_DATABASE_URL not set")
def test_postgres_store_end_to_end():
    seen: list = []
    app = create_app(Settings(_env_file=None, DATABASE_URL=PG, SETTINGS_SECRET=SECRET))
    app.state.gemini_transport = ok_transport(seen)
    with TestClient(app) as c:  # runs the lifespan: connects and creates the tables
        assert c.get("/api/health").json()["storage"] == "postgres"
        r = c.put("/api/settings", headers=h(), json={"model": "gemini-3.8-flash", "target": 80, "apiKey": KEY})
        assert r.json()["hasKey"] is True and r.json()["keyHint"] == "…abcd"
        assert c.post("/api/llm/test", headers=h(), json={}).json()["keySource"] == "saved"
        # per-provider keys (v0.3 columns): the OpenRouter key stays, a Groq key is added, the provider is saved
        r = c.put("/api/settings", headers=h(), json={"provider": "groq", "keys": {"groq": "gsk_pg_test_key_9999"}}).json()
        assert r["provider"] == "groq" and r["keys"]["groq"]["keyHint"] == "…9999" and r["keys"]["openrouter"]["hasKey"]
        t = c.post("/api/llm/test", headers={**h(), "X-LLM-Provider": "groq"}, json={})
        assert t.json()["keySource"] == "saved" and seen[-1].headers["authorization"] == "Bearer gsk_pg_test_key_9999"
        assert c.put("/api/settings", headers=h(), json={"keys": {"groq": ""}}).json()["keys"]["groq"]["hasKey"] is False
        pid = c.post("/api/history", headers=h(), json={"company": "A", "roleTitle": "B", "scoreBefore": 50,
                                                          "scoreAfter": 70, "data": {"k": [1, 2]}}).json()["id"]
        assert c.get(f"/api/history/{pid}", headers=h()).json()["data"] == {"k": [1, 2]}
        assert c.put(f"/api/history/{pid}", headers=h(), json={"company": "A2", "data": {"k": 3}}).status_code == 204
        assert c.get(f"/api/history/{pid}", headers=h()).json()["company"] == "A2"
        assert c.get("/api/history/not-a-uuid", headers=h()).status_code == 404
        assert c.get(f"/api/history/{pid}", headers=h(OTHER)).status_code == 404
        assert c.get("/api/usage", headers=h()).json()["requests"] >= 1
        assert c.delete(f"/api/history/{pid}", headers=h()).status_code == 204
        c.put("/api/settings", headers=h(), json={"apiKey": ""})
