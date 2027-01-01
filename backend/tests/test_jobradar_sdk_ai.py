"""Tests for Job Radar AI Copilot, AI website extraction fallback, JobSearchEngine SDK, CLI, and API routes."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.jobradar.ai_copilot import (
    audit_job_with_ai,
    extract_jobs_from_html_ai,
    generate_daily_brief,
    generate_job_pitch,
    parse_nl_query,
)
from app.jobradar.api import JobRadarState
from app.jobradar.models import Filters
from app.jobradar.plugins.netguard import SafeHttp
from app.jobradar.runner import Runner
from app.jobradar.scanner import scan_website
from app.jobradar.scheduler import Scheduler
from app.jobradar.sdk import EngineConfig, JobSearchEngine
from app.jobradar.sdk_cli import main as cli_main
from app.jobradar.sources.base import SourceContext
from app.jobradar.sources.samples import SampleSource
from app.jobradar.store import Store
from app.main import create_app
from app.mock_llm import MockLLM

NOW = datetime(2027, 1, 1, 10, 0, tzinfo=UTC)

GOOD_JD = (
    "We are hiring an AI Engineer to build RAG and LLM pipelines in Python and FastAPI. "
    "Requirements: 2+ years experience with Python, Docker, vector databases, and REST APIs. "
    "Benefits: health insurance, remote flexibility, learning stipend."
)


class FakeLLM:
    """Minimal LLMClient stub returning task-specific structured Pydantic outputs."""
    model = "fake-ai-1"

    async def generate_json(self, *, system, prompt, json_schema, model_cls, task, inputs=None):
        if task == "jobradar_parse_query":
            return model_cls(
                q="AI Engineer", searchTitle="AI Engineer", location="India",
                bucket="today", validity="valid", workMode="remote",
                maxAgeDays=1, minScore=70, directOnly=True, hideClosed=True,
                sort="ghost", explanation="Filtered to remote AI Engineer jobs posted today with low ghost risk.",
            )
        if task == "jobradar_ai_audit":
            return model_cls(
                verdict="valid", confidence=92, ghostRisk=12, isScamRisk=False,
                summary="Concrete technical role with transparent requirements.",
                redFlags=[], greenFlags=["Clear Python/RAG stack", "Direct engineering scope"],
                whyNotHigher=["Add LangGraph metrics to resume"], tailorTips=["Quantify RAG retrieval latency improvements"],
            )
        if task == "jobradar_ai_pitch":
            return model_cls(
                subject="AI Engineer — Python & RAG Systems",
                recruiterNote="Hi {name}, excited about the AI Engineer role—built production RAG APIs in Python/FastAPI.",
                coverBlurb="I have hands-on experience shipping Python RAG pipelines and would love to contribute.",
                interviewFocus=["RAG evaluation", "FastAPI concurrency", "Docker deployment"],
            )
        if task == "jobradar_daily_brief":
            return model_cls(
                headline="1 strong remote AI match today.",
                topPicks=[
                    {"id": "hallucinated-id", "title": "Fake", "company": "Nope", "score": 99, "reason": "Should be dropped"},
                    {"id": "j1", "title": "AI Engineer", "company": "Acme", "score": 88, "reason": "Direct remote match"},
                ],
                skipOrCaution=["Skip stale listings over 45 days."],
                topSkillGap="LangGraph appears most often in missing skills.",
                actionPlan=["Apply to j1 first.", "Paste full JD for Needs JD alerts."],
            )
        if task == "jobradar_scan_extract":
            return model_cls(jobs=[
                {
                    "title": "Applied AI Engineer",
                    "company": "NovaLabs",
                    "location": "Remote, India",
                    "salary": "₹25 LPA",
                    "description": GOOD_JD,
                    "applyUrl": "/apply/ai-1",
                },
                {
                    "title": "Blocked Link Role",
                    "company": "NovaLabs",
                    "location": "Bengaluru",
                    "description": GOOD_JD,
                    "applyUrl": "https://www.linkedin.com/jobs/view/999",
                },
            ])
        if task == "jobradar_expand":
            return model_cls(roles=["AI Engineer", "GenAI Engineer"], keywords=["Python", "RAG"], queries=["AI Engineer India"])
        if task == "jd":
            return model_cls(
                title="AI Engineer", company="SdkTestCo", seniority="mid", yearsRequired=2,
                mustHave=["Python", "FastAPI"], niceToHave=["RAG", "Docker"],
                responsibilities=["Build RAG pipelines"], keywordsWithSynonyms=[{"term": "Python", "synonyms": []}],
            )
        raise AssertionError(f"Unexpected task: {task}")


def _make_api_client():
    s = Settings(
        _env_file=None, LLM_PROVIDER="mock", JOBRADAR_ENABLED=True,
        JOBRADAR_SCHEDULER=False, JOBRADAR_DB_PATH=":memory:",
    )
    app = create_app(s)
    store = Store()
    runner = Runner(
        store, s, now=lambda: NOW,
        sources_factory=lambda st, c: [SampleSource(now=NOW)],
        llm_factory=lambda a: (MockLLM(), "mock"),
    )
    app.state.jobradar = JobRadarState(store, runner, Scheduler(store, runner, now=lambda: NOW))
    return TestClient(app), store, runner


# ---------- ai_copilot unit tests ----------

def test_parse_nl_query_ai_and_fallback():
    f = Filters(roles=["AI Engineer"], skills=["Python"], locations=["India"])
    ai_res = asyncio.run(parse_nl_query(FakeLLM(), "remote AI engineer today 70%+", f))
    assert ai_res["fromAi"] is True
    assert ai_res["bucket"] == "today"
    assert ai_res["workMode"] == "remote"
    assert ai_res["minScore"] == 70
    assert ai_res["directOnly"] is True

    fb_res = asyncio.run(parse_nl_query(None, "remote AI engineer posted today 75%+ direct low ghost risk", f))
    assert fb_res["fromAi"] is False
    assert fb_res["workMode"] == "remote"
    assert fb_res["maxAgeDays"] == 1
    assert fb_res["minScore"] == 75
    assert fb_res["directOnly"] is True
    assert fb_res["sort"] == "ghost"


def test_audit_pitch_and_brief_ai_and_hallucination_guard():
    f = Filters(roles=["AI Engineer"], skills=["Python", "FastAPI"])
    job = {"title": "AI Engineer", "company": "Acme", "location": "Remote", "jd_text": GOOD_JD,
           "salary": "₹24 LPA", "score": 88, "matched": ["Python"], "missing": ["LangGraph"]}
    base = {"validity": "valid", "validityReason": "ok", "ghostScore": 10, "scamFlags": [],
            "checks": [{"status": "ok", "label": "Valid JD"}], "whyNotHigher": [], "ageDays": 0}

    audit_ai = asyncio.run(audit_job_with_ai(FakeLLM(), job, base, f))
    assert audit_ai["fromAi"] is True and audit_ai["confidence"] == 92
    audit_fb = asyncio.run(audit_job_with_ai(None, job, base, f))
    assert audit_fb["fromAi"] is False and audit_fb["verdict"] == "valid"

    pitch_ai = asyncio.run(generate_job_pitch(FakeLLM(), job, f))
    assert pitch_ai["fromAi"] is True and "{name}" in pitch_ai["recruiterNote"]
    pitch_fb = asyncio.run(generate_job_pitch(None, job, f))
    assert pitch_fb["fromAi"] is False and len(pitch_fb["recruiterNote"]) <= 280

    jobs = [{"id": "j1", "title": "AI Engineer", "company": "Acme", "score": 88,
             "bucket": "strong", "validity": "valid", "ghostScore": 10, "workMode": "remote",
             "directApply": True, "missingSkills": ["LangGraph"]}]
    facets = {"todayIso": "2027-01-01", "buckets": {"today": 1, "strong": 1, "good": 0, "invalid": 0}}
    brief = asyncio.run(generate_daily_brief(FakeLLM(), jobs, facets, f))
    assert brief["fromAi"] is True
    assert [p["id"] for p in brief["topPicks"]] == ["j1"]  # hallucinated-id filtered out!


def test_ai_html_extractor_and_scanner_fallback():
    html = (
        "<html><body><h1>Careers at NovaLabs</h1>"
        "<p>We are building next-gen developer tools. Open role: Applied AI Engineer, Remote India, ₹25 LPA. "
        "Responsibilities: build RAG and FastAPI services. Requirements: Python, Docker.</p></body></html>"
    )
    jobs = asyncio.run(extract_jobs_from_html_ai(FakeLLM(), html, "https://novalabs.example/careers", "NovaLabs"))
    assert len(jobs) == 2
    assert jobs[0].url == "https://novalabs.example/apply/ai-1"
    # Denied LinkedIn URL must be rewritten back to page_url rather than kept
    assert "linkedin.com" not in jobs[1].url

    async def _no_sleep(_):
        return None

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/careers":
            return httpx.Response(200, text=html, headers={"content-type": "text/html"})
        return httpx.Response(404)

    http = SafeHttp(transport=httpx.MockTransport(handler))
    ctx = SourceContext(transport=httpx.MockTransport(handler), http=http, sleep=_no_sleep, retries=0)
    res = asyncio.run(scan_website("https://novalabs.example/careers", http, ctx, NOW, llm=FakeLLM()))
    assert any("AI extracted" in s for s in res["steps"])
    assert any(j.title == "Applied AI Engineer" for j in res["jobs"])


# ---------- JobSearchEngine SDK & CLI tests ----------

def test_sdk_end_to_end_and_export(tmp_path: Path):
    def mock_handler(req: httpx.Request) -> httpx.Response:
        if "remotive.com" in req.url.host:
            return httpx.Response(200, json={"jobs": [{
                "id": 101, "url": "https://remotive.com/remote-jobs/ai-101",
                "title": "AI Engineer", "company_name": "SdkTestCo",
                "candidate_required_location": "Worldwide", "publication_date": "2027-01-01T08:00:00",
                "description": GOOD_JD, "salary": "$90,000 - $110,000",
            }]})
        return httpx.Response(200, json=[] if "remoteok" in req.url.host else {"data": [], "jobs": []})

    engine = JobSearchEngine(
        EngineConfig(roles=["AI Engineer"], skills=["Python", "FastAPI", "RAG", "Docker"], locations=["India", "Remote"]),
        llm=FakeLLM(),
        transport=httpx.MockTransport(mock_handler),
        now_fn=lambda: NOW,
    )
    res = asyncio.run(engine.search("remote AI engineer jobs in India today"))
    assert res["fromAi"] is True
    assert res["saved"] >= 1
    assert res["portalLinks"]

    jobs = engine.list_jobs()
    assert len(jobs) >= 1
    jid = jobs[0]["id"]
    assert asyncio.run(engine.audit_job(jid))["fromAi"] is True
    assert asyncio.run(engine.pitch_job(jid))["fromAi"] is True
    assert asyncio.run(engine.daily_brief())["headline"]
    assert engine.status()["aiReady"] is True

    jp = engine.export_json(tmp_path / "jobs.json")
    cp = engine.export_csv(tmp_path / "jobs.csv")
    assert jp.exists() and "SdkTestCo" in jp.read_text(encoding="utf-8")
    assert cp.exists() and "score" in cp.read_text(encoding="utf-8").splitlines()[0]


def test_sdk_cli_setup_and_status(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli_main(["setup"]) == 0
    assert (tmp_path / ".env.jobradar.example").exists()
    assert cli_main(["--db", str(tmp_path / "t.db"), "status"]) == 0
    assert "aiReady" in capsys.readouterr().out


# ---------- API integration tests ----------

def test_api_ai_endpoints_and_sdk_info():
    c, _, runner = _make_api_client()
    asyncio.run(runner.run_once("schedule"))

    pq = c.post("/api/jobradar/ai/parse-query", json={"query": "remote AI engineer today"})
    assert pq.status_code == 200 and pq.json()["workMode"] == "remote"

    br = c.post("/api/jobradar/ai/brief")
    assert br.status_code == 200 and "headline" in br.json()

    jid = c.get("/api/jobradar/jobs").json()["items"][0]["id"]
    au = c.post(f"/api/jobradar/jobs/{jid}/ai-audit")
    assert au.status_code == 200 and au.json()["verdict"] in ("valid", "caution", "needs_jd", "invalid")

    pi = c.post(f"/api/jobradar/jobs/{jid}/ai-pitch")
    assert pi.status_code == 200 and "recruiterNote" in pi.json()

    sdk = c.get("/api/jobradar/sdk/info")
    assert sdk.status_code == 200
    data = sdk.json()
    assert "JobSearchEngine" in data["pythonSnippet"]
    assert data["cliCommands"]
    assert all("value" not in ev for ev in data["envVars"])  # never leaks secret values
