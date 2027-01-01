"""Tests for Job Radar v2: JD validator, ghost/scam detector, website scanner, watchlist, saved views, and analytics."""
from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.jobradar.api import JobRadarState
from app.jobradar.models import Filters
from app.jobradar.plugins.netguard import SafeHttp
from app.jobradar.runner import Runner
from app.jobradar.scanner import detect_ats_links, discover_job_links, parse_jsonld_jobs, scan_website
from app.jobradar.scheduler import Scheduler
from app.jobradar.sources.base import SourceContext, SourceError
from app.jobradar.sources.samples import SampleSource
from app.jobradar.store import Store
from app.jobradar.validator import detect_scam_flags, detect_work_mode, normalize_salary_lpa, validate_and_classify
from app.main import create_app
from app.mock_llm import MockLLM

NOW = datetime(2027, 1, 1, 10, 0, tzinfo=UTC)

GOOD_JD = (
    "We are looking for a Backend Engineer to join our platform team. "
    "Responsibilities include designing scalable Python APIs, maintaining Kubernetes clusters, "
    "and collaborating with product engineers. Requirements: 2+ years of experience with Python, "
    "PostgreSQL, Docker, and cloud services. Nice to have: FastAPI, Redis, CI/CD pipelines. "
    "Benefits include health insurance, flexible work hours, learning budget, and competitive pay."
)


async def _no_sleep(_):
    return None


def _make_client(transport_fn=None):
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
    app.state.sleep = _no_sleep
    if transport_fn:
        app.state.jobradar_transport = httpx.MockTransport(transport_fn)
    return TestClient(app), store, runner


# ---------- validator tests ----------

def test_detect_work_mode():
    assert detect_work_mode("Remote, India") == "remote"
    assert detect_work_mode("Bengaluru (Hybrid)") == "hybrid"
    assert detect_work_mode("Chennai, On-site") == "onsite"
    assert detect_work_mode("Mumbai", "This is a fully remote role with global teammates.") == "remote"
    assert detect_work_mode("Pune", "General engineering role.") == "unknown"


def test_normalize_salary_lpa():
    assert normalize_salary_lpa("₹18-26 LPA") == "₹18–26 LPA"
    assert normalize_salary_lpa("₹1,00,000 per month") == "₹12 LPA"
    assert "LPA (USD)" in normalize_salary_lpa("$50,000 - $70,000")
    assert normalize_salary_lpa("5 years experience") == ""
    assert normalize_salary_lpa("") == ""


def test_detect_scam_flags():
    flags = detect_scam_flags("Pay a registration fee of Rs 500. Contact on WhatsApp only or hr@gmail.com.")
    assert any("fee" in f.lower() for f in flags)
    assert any("whatsapp" in f.lower() for f in flags)
    assert any("personal email" in f.lower() for f in flags)
    assert detect_scam_flags(GOOD_JD) == []


def test_validate_strong_valid_job():
    f = Filters(roles=["Backend Engineer"], maxMinExperience=3, stretchExperience=5, locations=["Bengaluru", "Remote"], skills=["Python"])
    job = {
        "title": "Backend Engineer", "company": "Acme", "location": "Remote, India",
        "jd_text": GOOD_JD, "salary": "₹18-24 LPA", "score": 84, "decision": "match",
        "closed": False, "min_experience": 2, "missing": [],
        "links": [{"source": "greenhouse", "url": "https://boards.greenhouse.io/acme/jobs/1"}],
        "posted_at": (NOW - timedelta(hours=6)).isoformat(),
        "first_seen_at": NOW.isoformat(),
    }
    out = validate_and_classify(job, f, NOW)
    assert out["validity"] == "valid"
    assert out["bucket"] == "strong"
    assert out["directApply"] is True
    assert out["workMode"] == "remote"
    assert out["salaryLpa"] == "₹18–24 LPA"
    assert out["ghostScore"] == 0
    assert out["dateGroup"] == "2027-01-01"
    assert out["ageDays"] == 0
    assert out["whyNotHigher"] == []


def test_validate_stale_ghost_needs_jd_and_invalid_states():
    f = Filters(blockWords=["unpaid intern"], maxMinExperience=2, stretchExperience=4)

    # Needs JD stub
    stub = validate_and_classify({
        "title": "Software Engineer", "jd_text": "Short alert text.", "score": 60,
        "links": [{"source": "email_linkedin", "url": "https://linkedin.com/jobs/view/1"}],
    }, f, NOW)
    assert stub["validity"] == "needs_jd"
    assert stub["bucket"] == "needs_jd"
    assert stub["whyNotHigher"]

    # Stale >45 days -> caution with high ghost score
    stale = validate_and_classify({
        "title": "AI Engineer", "jd_text": GOOD_JD, "score": 55, "salary": "",
        "links": [{"source": "remotive", "url": "https://remotive.com/1"}],
        "posted_at": (NOW - timedelta(days=60)).isoformat(),
    }, f, NOW)
    assert stale["validity"] == "caution"
    assert stale["bucket"] == "good"
    assert stale["ghostScore"] >= 60

    # Expired validThrough -> invalid
    expired = validate_and_classify({
        "title": "AI Engineer", "jd_text": GOOD_JD, "score": 90,
        "links": [{"source": "greenhouse", "url": "https://boards.greenhouse.io/a/1"}],
    }, f, NOW, valid_through=(NOW - timedelta(days=2)).isoformat())
    assert expired["validity"] == "invalid"
    assert expired["bucket"] == "invalid"

    # Blocked word & scam -> invalid
    scam = validate_and_classify({
        "title": "Unpaid intern", "jd_text": GOOD_JD + " Registration fee required.", "score": 80,
        "links": [{"source": "arbeitnow", "url": "https://arbeitnow.com/1"}],
    }, f, NOW)
    assert scam["validity"] == "invalid"
    assert scam["bucket"] == "invalid"
    assert scam["scamFlags"]

    # Non-job page -> invalid
    non_job = validate_and_classify({
        "title": "Company Culture Blog",
        "jd_text": "Welcome to our annual engineering retreat recap with photos, keynote quotes, and team celebrations across Goa and Pune." * 2,
        "score": 15,
        "links": [{"source": "website_scan", "url": "https://example.com/blog"}],
    }, f, NOW)
    assert non_job["validity"] == "invalid"
    assert non_job["bucket"] == "invalid"

    # Agency detection & whyNotHigher
    agency = validate_and_classify({
        "title": "ML Engineer", "jd_text": GOOD_JD + " Hiring for our client via recruitment agency.",
        "score": 40, "missing": ["PyTorch", "MLOps"], "min_experience": 4,
        "links": [{"source": "indeed", "url": "https://indeed.co.in/1"}],
        "posted_at": NOW.isoformat(),
    }, f, NOW)
    assert agency["isAgency"] is True
    assert agency["bucket"] == "stretch"
    assert any("PyTorch" in tip for tip in agency["whyNotHigher"])


# ---------- scanner tests ----------

def test_detect_ats_links():
    html = """
    <a href="https://boards.greenhouse.io/razorpay">GH</a>
    <a href="https://jobs.lever.co/swiggy/abc">Lever</a>
    <a href="https://jobs.ashbyhq.com/openai">Ashby</a>
    <a href="https://apply.workable.com/acme">Workable</a>
    <a href="https://jobs.smartrecruiters.com/Visa">SR</a>
    <a href="https://myteam.recruitee.com/o/sre">Recruitee</a>
    <a href="https://boards.greenhouse.io/api">skip</a>
    """
    pairs = detect_ats_links(html)
    assert ("greenhouse", "razorpay") in pairs
    assert ("lever", "swiggy") in pairs
    assert ("ashby", "openai") in pairs
    assert ("workable", "acme") in pairs
    assert ("smartrecruiters", "visa") in pairs
    assert ("recruitee", "myteam") in pairs
    assert ("greenhouse", "api") not in pairs


def test_parse_jsonld_jobs_handles_graph_and_valid_through():
    payload = {
        "@context": "https://schema.org",
        "@graph": [
            {"@type": "Organization", "name": "DemoCorp"},
            {
                "@type": "JobPosting",
                "title": "AI Platform Engineer",
                "hiringOrganization": {"@type": "Organization", "name": "DemoCorp"},
                "jobLocationType": "TELECOMMUTE",
                "jobLocation": {"@type": "Place", "address": {"addressLocality": "Bengaluru", "addressCountry": "IN"}},
                "baseSalary": {"currency": "INR", "value": {"minValue": 2000000, "maxValue": 3000000, "unitText": "YEAR"}},
                "datePosted": "2027-01-01",
                "validThrough": "2027-01-31",
                "description": GOOD_JD,
                "url": "https://democorp.example/jobs/ai-platform",
            },
        ],
    }
    html = f'<html><head><script type="application/ld+json">{json.dumps(payload)}</script></head></html>'
    jobs, valid_through = parse_jsonld_jobs(html, "https://democorp.example/careers")
    assert len(jobs) == 1
    assert jobs[0].title == "AI Platform Engineer"
    assert jobs[0].company == "DemoCorp"
    assert "Remote" in jobs[0].location
    assert "2000000-3000000" in jobs[0].salary
    assert valid_through == ["2027-01-31"]


def test_discover_job_links_same_origin_and_limits():
    html = """
    <a href="/jobs/1">1</a>
    <a href="/careers/role-2">2</a>
    <a href="https://linkedin.com/jobs/view/99">LI</a>
    <a href="https://other.example/jobs/3">Other</a>
    <a href="/about">About</a>
    """
    links = discover_job_links(html, "https://acme.example/careers", limit=5)
    assert links == ["https://acme.example/jobs/1", "https://acme.example/careers/role-2"]


def test_scan_website_blocks_linkedin_and_naukri():
    http = SafeHttp()
    ctx = SourceContext(http=http, sleep=_no_sleep, retries=0)
    with pytest.raises(SourceError) as exc1:
        asyncio.run(scan_website("https://www.linkedin.com/jobs/search/", http, ctx, NOW))
    assert exc1.value.code == "blocked"
    with pytest.raises(SourceError) as exc2:
        asyncio.run(scan_website("https://www.naukri.com/ai-engineer-jobs", http, ctx, NOW))
    assert exc2.value.code == "blocked"


# ---------- API integration tests ----------

def test_api_v2_facets_filters_and_sort_ghost():
    c, _, runner = _make_client()
    asyncio.run(runner.run_once("schedule"))

    r = c.get("/api/jobradar/jobs")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] > 0
    facets = body["facets"]
    assert "buckets" in facets
    assert "workModes" in facets
    assert "directApply" in facets
    assert facets["todayIso"] == "2027-01-01"
    first_item = body["items"][0]
    assert first_item["bucket"] in ("strong", "good", "stretch", "low", "needs_jd", "invalid")
    assert first_item["validity"] in ("valid", "caution", "needs_jd", "invalid")
    assert isinstance(first_item["ghostScore"], int)

    # Filter by bucket and sort by ghost
    rb = c.get("/api/jobradar/jobs", params={"bucket": first_item["bucket"], "sort": "ghost"})
    assert rb.status_code == 200
    items = rb.json()["items"]
    assert items and all(j["bucket"] == first_item["bucket"] for j in items)
    scores = [j["ghostScore"] for j in items]
    assert scores == sorted(scores)


def test_api_watchlist_views_and_analytics_crud():
    c, _, runner = _make_client()
    asyncio.run(runner.run_once("schedule"))

    # Watchlist CRUD
    add = c.post("/api/jobradar/watchlist", json={"url": "https://boards.greenhouse.io/razorpay", "label": "Razorpay"})
    assert add.status_code == 201
    site_id = add.json()["id"]
    assert any(s["id"] == site_id for s in c.get("/api/jobradar/watchlist").json()["items"])
    assert c.delete(f"/api/jobradar/watchlist/{site_id}").status_code == 200
    assert c.delete(f"/api/jobradar/watchlist/{site_id}").status_code == 404

    # Saved Views CRUD
    v = c.post("/api/jobradar/views", json={"name": "Remote Strong", "query": {"bucket": "strong", "workMode": "remote"}})
    assert v.status_code == 201
    vid = v.json()["id"]
    assert any(x["name"] == "Remote Strong" for x in c.get("/api/jobradar/views").json()["items"])
    assert c.delete(f"/api/jobradar/views/{vid}").status_code == 200
    assert c.delete(f"/api/jobradar/views/{vid}").status_code == 404

    # Analytics
    an = c.get("/api/jobradar/analytics")
    assert an.status_code == 200
    data = an.json()
    assert data["totalJobs"] > 0
    assert len(data["daily"]) == 14
    assert len(data["funnel"]) == 8
    assert isinstance(data["sources"], list)


def test_api_scan_website_blocks_linkedin():
    c, *_ = _make_client()
    r = c.post("/api/jobradar/scan-website", json={"url": "https://www.linkedin.com/jobs/"})
    assert r.status_code == 400
    assert "linkedin" in r.json()["error"]["message"].lower()


def test_api_search_all_returns_platform_statuses_and_links():
    def mock_handler(req: httpx.Request) -> httpx.Response:
        if "remotive.com" in req.url.host:
            return httpx.Response(200, json={"jobs": [{
                "id": 42, "url": "https://remotive.com/remote-jobs/ai-42",
                "title": "AI Engineer", "company_name": "TestCo",
                "candidate_required_location": "Worldwide", "publication_date": "2027-01-01T08:00:00",
                "description": GOOD_JD, "salary": "$80,000 - $100,000",
            }]})
        return httpx.Response(200, json=[] if "remoteok" in req.url.host else {"data": [], "jobs": []})

    c, *_ = _make_client(transport_fn=mock_handler)
    r = c.post("/api/jobradar/search-all", json={"title": "AI Engineer", "location": "India", "datePosted": "week"})
    assert r.status_code == 200
    data = r.json()
    assert data["title"] == "AI Engineer"
    assert data["portalLinks"]
    statuses = {x["source"]: x["status"] for x in data["results"]}
    assert statuses["jsearch"] == "needs_key"
    assert statuses["adzuna"] == "needs_key"
    assert statuses["jooble"] == "needs_key"
    assert statuses["remotive"] == "ok"
    assert data["saved"] >= 1
    assert "strong" in data["buckets"]


def test_job_checks_are_reused_until_the_job_filters_or_age_change(monkeypatch):
    from app.jobradar import validator

    calls = []
    real = validator.validate_and_classify
    monkeypatch.setattr(validator, "validate_and_classify", lambda *a: calls.append(1) or real(*a))
    monkeypatch.setattr(validator, "_CACHE", {})
    job = {"id": "c1", "title": "Backend Engineer", "jd_text": GOOD_JD, "score": 80,
           "posted_at": NOW.isoformat(), "links": [], "missing": []}

    first = validator.validate_cached(job, Filters(), NOW)
    assert validator.validate_cached(dict(job), Filters(), NOW + timedelta(hours=2)) == first
    assert len(calls) == 1

    assert validator.validate_cached({**job, "score": 10}, Filters(), NOW)["bucket"] == "low"
    validator.validate_cached(job, Filters(blockWords=["kubernetes"]), NOW)
    assert validator.validate_cached(job, Filters(), NOW + timedelta(days=40))["ageDays"] == 40
    assert len(calls) == 4

