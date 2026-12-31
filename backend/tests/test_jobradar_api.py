import asyncio
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.jobradar.api import JobRadarState
from app.jobradar.runner import Runner
from app.jobradar.scheduler import Scheduler
from app.jobradar.sources.samples import SampleSource
from app.jobradar.store import Store
from app.main import create_app
from app.mock_llm import MockLLM

NOW = datetime(2026, 12, 31, 6, 30, tzinfo=UTC)


async def _no_sleep(_):
    return None


def make(token="", applyforge=None, page=None, **kw):
    s = Settings(_env_file=None, LLM_PROVIDER="mock", JOBRADAR_ENABLED=True, JOBRADAR_TOKEN=token,
                 JOBRADAR_SCHEDULER=False, JOBRADAR_DB_PATH=":memory:", APPLYFORGE_BASE_URL="http://af.local",
                 APPLYFORGE_TOKEN="af-token", **kw)
    app = create_app(s)
    store = Store()
    runner = Runner(store, s, now=lambda: NOW, sources_factory=lambda st, c: [SampleSource(now=NOW)],
                    llm_factory=lambda a: (MockLLM(), "mock"))
    app.state.jobradar = JobRadarState(store, runner, Scheduler(store, runner, now=lambda: NOW))
    app.state.sleep = _no_sleep
    if applyforge:
        app.state.applyforge_transport = httpx.MockTransport(applyforge)
    if page:
        app.state.jobradar_transport = httpx.MockTransport(page)
    return TestClient(app), store, runner


def seeded(**kw):
    c, store, runner = make(**kw)
    asyncio.run(runner.run_once("schedule"))
    return c, store


def first(c, **q):
    return c.get("/api/jobradar/jobs", params=q).json()["items"][0]


def test_disabled_returns_404():
    app = create_app(Settings(_env_file=None, LLM_PROVIDER="mock"))
    r = TestClient(app).get("/api/jobradar/status")
    assert r.status_code == 404 and r.json()["error"]["kind"] == "not_found"


def test_token_required_when_set():
    c, *_ = make(token="secret")
    assert c.get("/api/jobradar/status").status_code == 401
    assert c.get("/api/jobradar/status", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert c.get("/api/jobradar/status", headers={"Authorization": "Bearer secret"}).status_code == 200


def test_status_shape_and_totals():
    c, _ = seeded()
    s = c.get("/api/jobradar/status").json()
    assert s["enabled"] and s["lastRun"]["status"] == "success" and s["totals"]["success"] == 1
    assert s["schedule"] == {"hours": [0, 6, 12, 18], "timezone": "Asia/Kolkata"}
    assert s["llm"] == {"provider": "mock", "model": "mock"} and s["activeRunId"] is None
    assert s["nextRunAt"] is None  # scheduler is off in this process


def test_pause_toggles():
    c, *_ = make()
    assert c.post("/api/jobradar/pause", json={"paused": True}).json()["paused"] is True
    assert c.post("/api/jobradar/pause", json={"paused": False}).json()["paused"] is False


def test_jobs_list_sorted_and_filtered():
    c, _ = seeded()
    data = c.get("/api/jobradar/jobs").json()
    scores = [j["score"] for j in data["items"]]
    assert data["total"] == 16 and scores == sorted(scores, reverse=True)
    rej = c.get("/api/jobradar/jobs", params={"decision": "rejected"}).json()["items"]
    assert rej and all(j["rejectReason"] for j in rej)
    assert c.get("/api/jobradar/jobs", params={"q": "Brightpath"}).json()["total"] >= 2
    assert c.get("/api/jobradar/jobs", params={"source": "sample:adzuna"}).json()["total"] == 4
    assert all(j["score"] >= 60 for j in c.get("/api/jobradar/jobs", params={"minScore": 60}).json()["items"])
    assert c.get("/api/jobradar/jobs", params={"decision": "bogus"}).status_code == 422


def test_job_detail_has_breakdown_requirements_events():
    c, _ = seeded()
    j = first(c, decision="match")
    d = c.get(f"/api/jobradar/jobs/{j['id']}").json()
    assert set(d["breakdown"]) == {"skills", "experience", "title", "domain", "company"}
    assert d["requirements"]["mustHave"] and d["jdText"] and d["events"][0]["to"] == "new"
    assert c.get("/api/jobradar/jobs/nope").status_code == 404


def test_status_transitions():
    c, _ = seeded()
    jid = first(c)["id"]
    assert c.patch(f"/api/jobradar/jobs/{jid}", json={"status": "offer"}).status_code == 409
    d = c.patch(f"/api/jobradar/jobs/{jid}", json={"status": "shortlisted"}).json()
    assert d["status"] == "shortlisted" and d["events"][-1] == {"from": "new", "to": "shortlisted", "at": d["events"][-1]["at"]}
    assert c.patch(f"/api/jobradar/jobs/{jid}", json={"status": "nonsense"}).status_code == 422


def test_applyforge_send_is_idempotent():
    calls = []

    def af(req):
        calls.append(req)
        assert req.url.path == "/v1/jobs" and req.headers["authorization"] == "Bearer af-token"
        body = json.loads(req.content)
        assert set(body) == {"url", "title", "company", "location", "description", "platform"}
        return httpx.Response(200, json={"job_id": "af-123", "job_url_hash": "h", "cached": False})

    c, _ = seeded(applyforge=af)
    jid = first(c, decision="match")["id"]
    assert c.post(f"/api/jobradar/jobs/{jid}/applyforge").status_code == 409  # shortlist first
    c.patch(f"/api/jobradar/jobs/{jid}", json={"status": "shortlisted"})
    r1 = c.post(f"/api/jobradar/jobs/{jid}/applyforge").json()
    r2 = c.post(f"/api/jobradar/jobs/{jid}/applyforge").json()
    assert r1 == {"ok": True, "applyforgeJobId": "af-123", "alreadySent": False}
    assert r2["alreadySent"] is True and len(calls) == 1
    d = c.get(f"/api/jobradar/jobs/{jid}").json()
    assert d["status"] == "sent_to_applyforge" and d["applyforgeJobId"] == "af-123"


def test_applyforge_unreachable_keeps_shortlisted():
    def af(req):
        raise httpx.ConnectError("down")

    c, _ = seeded(applyforge=af)
    jid = first(c, decision="match")["id"]
    c.patch(f"/api/jobradar/jobs/{jid}", json={"status": "shortlisted"})
    r = c.post(f"/api/jobradar/jobs/{jid}/applyforge")
    assert r.status_code == 502 and r.json()["error"]["kind"] == "network"
    assert c.get(f"/api/jobradar/jobs/{jid}").json()["status"] == "shortlisted"


def test_applyforge_not_configured():
    c, store = seeded(applyforge=None)
    c.app.state.settings.APPLYFORGE_BASE_URL = ""
    jid = first(c, decision="match")["id"]
    c.patch(f"/api/jobradar/jobs/{jid}", json={"status": "shortlisted"})
    r = c.post(f"/api/jobradar/jobs/{jid}/applyforge")
    assert r.status_code == 400 and "APPLYFORGE_BASE_URL" in r.json()["error"]["message"]


def test_runs_endpoints():
    c, _ = seeded()
    runs = c.get("/api/jobradar/runs").json()
    assert runs["total"] == 1 and runs["items"][0]["trigger"] == "schedule"
    d = c.get(f"/api/jobradar/runs/{runs['items'][0]['id']}").json()
    assert d["sources"][0]["source"] == "samples" and d["sources"][0]["status"] == "ok"
    assert [a["agent"] for a in d["agents"]] == ["fetch", "normalise", "dedupe", "filter", "requirements", "score",
                                                 "triage", "store"]
    assert {a["model"] for a in d["agents"]} == {"mock"}
    assert d["logs"] and d["durationMs"] is not None
    assert c.get("/api/jobradar/runs/999").status_code == 404


def test_run_now_conflict_while_active():
    c, store, runner = make()
    runner.begin("schedule")
    r = c.post("/api/jobradar/runs")
    assert r.status_code == 409 and r.json()["error"]["kind"] == "conflict"


def test_run_now_starts_in_background():
    c, store, runner = make()
    with c:
        r = c.post("/api/jobradar/runs")
        assert r.status_code == 202
        rid = r.json()["runId"]
        for _ in range(100):
            if c.get(f"/api/jobradar/runs/{rid}").json()["status"] in ("success", "partial", "failed"):
                break
        assert c.get(f"/api/jobradar/runs/{rid}").json()["status"] == "success"


def test_settings_roundtrip_and_validation():
    c, _ = seeded()
    s = c.get("/api/jobradar/settings").json()
    assert s["filters"]["companiesBlock"] == ["Accenture"] and s["sources"]["samples"]["enabled"] is False  # made-up jobs are off by default
    s["filters"]["companiesBlock"] = ["Accenture", "Northwind Labs"]
    s["schedule"]["hours"] = [9, 21]
    out = c.put("/api/jobradar/settings", json=s).json()
    assert out["schedule"]["hours"] == [9, 21]
    nw = c.get("/api/jobradar/jobs", params={"q": "Northwind"}).json()["items"]
    assert all(j["decision"] == "rejected" for j in nw)  # re-scored on save
    bad = json.loads(json.dumps(s))
    bad["schedule"]["hours"] = [25]
    assert c.put("/api/jobradar/settings", json=bad).status_code == 422
    bad2 = json.loads(json.dumps(s))
    bad2["filters"]["thresholds"] = {"match": 40, "review": 60}
    assert c.put("/api/jobradar/settings", json=bad2).status_code == 400
    bad3 = json.loads(json.dumps(s))
    bad3["sources"]["greenhouse"] = ["../etc"]
    assert c.put("/api/jobradar/settings", json=bad3).status_code == 422


def test_settings_preview_does_not_save():
    c, _ = seeded()
    f = c.get("/api/jobradar/settings").json()["filters"]
    f["companiesBlock"] = ["Accenture", "Brightpath"]
    p = c.post("/api/jobradar/settings/preview", json={"filters": f}).json()
    assert p["total"] == 16 and any(x["company"] == "Brightpath" for x in p["changed"])
    assert c.get("/api/jobradar/settings").json()["filters"]["companiesBlock"] == ["Accenture"]


def test_insights_and_digest():
    c, _ = seeded()
    g = c.get("/api/jobradar/insights/skill-gaps", params={"limit": 3}).json()
    assert len(g["items"]) <= 3 and g["basedOn"] > 0
    h = c.get("/api/jobradar/insights/sources").json()["items"]
    assert h[0]["source"] == "samples" and h[0]["healthy"]
    d = c.get("/api/jobradar/digest").json()
    assert d["count"] >= 1 and "<ol>" in d["html"]
    c.post("/api/jobradar/digest/mark-sent")
    assert c.get("/api/jobradar/digest").json()["count"] == 0


def test_paste_text_for_linkedin_without_fetching():
    def page(req):
        raise AssertionError("must not fetch LinkedIn")

    c, *_ = make(page=page)
    r = c.post("/api/jobradar/jobs/paste", json={"url": "https://www.linkedin.com/jobs/view/123/"})
    assert r.status_code == 400 and "Paste the JD text" in r.json()["error"]["message"]
    r = c.post("/api/jobradar/jobs/paste", json={
        "url": "https://www.linkedin.com/jobs/view/123/",
        "text": "Python Developer\nBengaluru, India\nRequirements: 1-2 years of experience. Python, MCP, REST APIs."})
    d = r.json()
    assert r.status_code == 200 and d["title"] == "Python Developer" and d["sources"] == ["paste"]
    assert d["minExperience"] == 1 and d["score"] > 0


def test_paste_greenhouse_uses_public_api():
    def page(req):
        assert req.url.host == "boards-api.greenhouse.io" and req.url.path == "/v1/boards/acme/jobs/42"
        return httpx.Response(200, json={"id": 42, "title": "SRE I", "absolute_url": "https://boards.greenhouse.io/acme/jobs/42",
                                         "company_name": "Acme", "location": {"name": "Pune, India"},
                                         "content": "&lt;p&gt;1-2 years of experience. Python.&lt;/p&gt;"})

    c, *_ = make(page=page)
    d = c.post("/api/jobradar/jobs/paste", json={"url": "https://boards.greenhouse.io/acme/jobs/42"}).json()
    assert d["title"] == "SRE I" and d["company"] == "Acme" and d["links"][0]["url"].endswith("/42")


def test_paste_rejects_bad_url():
    c, *_ = make()
    assert c.post("/api/jobradar/jobs/paste", json={"url": "ftp://example.com/x"}).status_code == 400


def test_check_links_marks_closed_and_skips_linkedin():
    seen = []

    def page(req):
        seen.append(str(req.url))
        return httpx.Response(404 if "gone" in str(req.url) else 200)

    c, store, _ = make(page=page)
    c.post("/api/jobradar/jobs/paste", json={"url": "https://careers.example.com/gone", "text": "Python Developer\nPune, India\nPython"})
    c.post("/api/jobradar/jobs/paste", json={"url": "https://careers.example.com/live", "text": "SRE Engineer\nPune, India\nPython"})
    c.post("/api/jobradar/jobs/paste", json={"url": "https://www.linkedin.com/jobs/view/9/", "text": "AI Engineer\nPune, India\nPython"})
    seen.clear()
    r = c.post("/api/jobradar/jobs/check-links").json()
    assert r == {"checked": 2, "closed": 1}
    assert not any("linkedin" in u for u in seen)


def test_profile_from_resume_suggests_skills():
    c, *_ = make()
    text = ("Sam Example\nSKILLS\nPython, PowerShell, MCP, FastAPI\nEXPERIENCE\nEngineer | Example Co | Jan 2025 - Present\n"
            "- Built automations")
    d = c.post("/api/jobradar/profile/from-resume", json={"resumeText": text}).json()
    assert "Python" in d["skills"] and "MCP" in d["skills"]


def test_cors_allows_put_patch_and_authorization():
    c, *_ = make()
    r = c.options("/api/jobradar/settings", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "PATCH",
                                                    "Access-Control-Request-Headers": "authorization"})
    assert r.status_code == 200 and "PATCH" in r.headers["access-control-allow-methods"]


def test_lifespan_recovers_interrupted_run():
    c, store, _ = make()
    rid = store.create_run("schedule", "running")
    store.take_lock(rid)
    with c:
        assert c.get(f"/api/jobradar/runs/{rid}").json()["status"] == "interrupted"


def test_jobradar_uses_the_key_saved_in_preferences():
    """No server key: Job Radar runs on the user's saved Gemini key, with model fallback, and says so in status."""
    import asyncio as _a

    from app.config import Settings as _S
    from app.jobradar.runner import Runner as _R
    from app.llm import FallbackLLM
    from app.store import MemoryStore, _pick_key

    async def lookup():
        return ("gemini", None, "AIza-saved-key-not-real-0123456789")

    r = _R(None, _S(_env_file=None, GEMINI_API_KEY="", LLM_PROVIDER="openrouter"), key_lookup=lookup)
    llm, model = _a.run(r.llm())
    assert isinstance(llm, FallbackLLM) and model == "gemini/gemini-3-flash-preview"

    r.key_lookup = None
    assert _a.run(r.llm())[0] is None  # nothing saved and no server key: rule-based only

    # chosen provider's key wins, else Gemini; the saved model is kept only for its own provider
    assert _pick_key("openrouter", "google/x", {"gemini": "g", "openrouter": "o"}) == ("openrouter", "google/x", "o")
    assert _pick_key("openai", "gpt", {"gemini": "g"}) == ("gemini", None, "g")
    assert _pick_key(None, None, {}) is None

    m = MemoryStore()
    _a.run(m.put_settings("ws1", provider="gemini", model="gemini-3.5-flash-lite", target=80, keys={"gemini": ("enc", "AIza…6789")}))
    assert _a.run(m.latest_keys()) == [("gemini", "gemini-3.5-flash-lite", "enc")]

    async def bad():
        return ("no-such-provider", None, "k")

    r.key_lookup = bad  # an unusable saved key falls back to the server key instead of failing
    assert _a.run(r.llm())[0] is None and r.llm_provider == "openrouter"
