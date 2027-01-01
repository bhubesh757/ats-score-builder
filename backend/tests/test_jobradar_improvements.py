"""Tests for Job Radar v0.8 fixes and new features."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.jobradar.api import JobRadarState
from app.jobradar.expand import expand_roles, fallback_expand
from app.jobradar.models import Candidate
from app.jobradar.pipeline.filters import location_ok, role_matches
from app.jobradar.plugins.builtin import more_sources as more
from app.jobradar.runner import Runner
from app.jobradar.scheduler import Scheduler
from app.jobradar.sources.base import SourceContext
from app.jobradar.sources.gmail_alerts import parse_indeed_alert, parse_linkedin_alert
from app.jobradar.sources.samples import SampleSource
from app.jobradar.store import Store
from app.main import create_app
from app.mock_llm import MockLLM

NOW = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)


def _client():
    s = Settings(_env_file=None, LLM_PROVIDER="mock", JOBRADAR_ENABLED=True,
                 JOBRADAR_SCHEDULER=False, JOBRADAR_DB_PATH=":memory:")
    app = create_app(s)
    store = Store()
    runner = Runner(store, s, now=lambda: NOW, sources_factory=lambda st, c: [SampleSource(now=NOW)],
                    llm_factory=lambda a: (MockLLM(), "mock"))
    app.state.jobradar = JobRadarState(store, runner, Scheduler(store, runner, now=lambda: NOW))
    asyncio.run(runner.run_once("schedule"))
    return TestClient(app), store


def test_publisher_source_normalizes_variants():
    assert more.publisher_source("LinkedIn Jobs") == "linkedin"
    assert more.publisher_source("Naukri.com") == "naukri"
    assert more.publisher_source("Indeed India") == "indeed"
    assert more.publisher_source("Foundit India") == "foundit"
    assert more.publisher_source("Glassdoor India") == "glassdoor"


def test_parse_jsearch_timestamp_fallback_and_six_links():
    ts = int(NOW.timestamp())
    opts = [{"publisher": f"Board{i}", "apply_link": f"https://example.com/{i}"} for i in range(8)]
    raws = more.parse_jsearch({"data": [{
        "job_id": "abc", "job_title": "AI Engineer", "employer_name": "Acme",
        "job_posted_at_timestamp": ts, "apply_options": opts,
    }]}, max_links=6)
    assert len(raws) == 6
    assert raws[0].posted_at == NOW


async def test_jsearch_tolerates_single_role_failure():
    async def no_sleep(_):
        return None

    def handler(req: httpx.Request):
        q = req.url.params.get("query", "")
        if "BadRole" in q:
            return httpx.Response(500)
        return httpx.Response(200, json={"data": [{
            "job_id": "ok1", "job_title": "AI Engineer", "employer_name": "Acme",
            "job_publisher": "LinkedIn", "job_apply_link": "https://www.linkedin.com/jobs/view/123/",
        }]})

    src = more.JSearch()
    sctx = SourceContext(transport=httpx.MockTransport(handler), sleep=no_sleep)
    from app.jobradar.plugins.base import PluginContext
    pctx = PluginContext(source=sctx, http=sctx.http, secrets={"apiKey": "k"}, agent=None,
                         log=lambda *a: None, warn=lambda *a: None, now=NOW, instance_id="t-jsearch")
    cfg = src.configure({"roles": ["BadRole", "AI Engineer"], "location": "India"})
    jobs = await src.fetch(cfg, pctx, NOW - timedelta(days=3))
    assert len(jobs) == 1 and jobs[0].source == "linkedin"


def test_gmail_alert_patterns_handle_redirects_and_india_domains():
    li_html = (
        '<a href="https://trk.example/r?u=https%3A%2F%2Flinkedin.com%2Fjobs%2Fview%2F99887766">ML Engineer</a>'
        '<p>Acme · Bengaluru</p>'
        '<a href="https://www.linkedin.com/jobs/collections/recommended/?currentJobId=55443322">SRE</a>'
        '<p>Beta · Pune</p>'
    )
    li = parse_linkedin_alert(li_html)
    assert [j.external_id for j in li] == ["99887766", "55443322"]

    in_html = (
        '<a href="https://in.indeed.co.in/jobs?q=python&vjk=abcdef1234">Backend Engineer</a>'
        '<p>Gamma · Chennai</p>'
        '<a href="https://trk.example/?jk%3Ddeadbeef01">Python Developer</a>'
        '<p>Delta · Hyderabad</p>'
    )
    ind = parse_indeed_alert(in_html)
    assert [j.external_id for j in ind] == ["abcdef1234", "deadbeef01"]


def test_location_ok_allows_worldwide_remote_still_blocks_us():
    assert location_ok("Remote, Worldwide", ["Remote India"]) is True
    assert location_ok("Remote - Anywhere", ["Remote India"]) is True
    assert location_ok("Remote, APAC", ["Remote India"]) is True
    assert location_ok("Work from home", ["Remote India"]) is True
    assert location_ok("Remote, USA", ["Remote India"]) is False
    assert location_ok("Remote, Indiana", ["Remote India"]) is False


def test_expanded_role_synonyms():
    assert role_matches("Applied AI Engineer", "AI Engineer") is True
    assert role_matches("Back-End Engineer", "Backend Engineer") is True
    assert role_matches("Fullstack Developer", "Software Engineer") is True
    assert role_matches("SDET II", "QA Engineer") is True


def test_list_jobs_sort_filters_jd_search_and_facets():
    c, store = _client()
    # Add a fresh remote job with a unique JD skill
    fresh = Candidate(
        id="fresh-remote-1", title="AI Engineer", company="NovaTest", location="Remote, Worldwide",
        jd_text="Build agents with LangGraph and unique_token_xyz.", posted_at=NOW - timedelta(hours=2),
        salary="INR 20L", links=[("linkedin", "https://www.linkedin.com/jobs/view/777/")],
        score=88, decision="match", matched=["LangGraph"], missing=["Docker"],
    )
    store.upsert_jobs([fresh], None, NOW, "default")

    r = c.get("/api/jobradar/jobs", params={"q": "unique_token_xyz"})
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 1 and body["items"][0]["id"] == "fresh-remote-1"
    assert "linkedin" in body["facets"]["sources"]
    assert body["facets"]["remote"] >= 1
    assert body["facets"]["fresh24h"] >= 1

    r_new = c.get("/api/jobradar/jobs", params={"sort": "newest", "maxAgeDays": 1, "remoteOnly": True})
    assert any(j["id"] == "fresh-remote-1" for j in r_new.json()["items"])

    r_no_rej = c.get("/api/jobradar/jobs", params={"hideRejected": True})
    assert all(j["decision"] != "rejected" for j in r_no_rej.json()["items"])


def test_bulk_status_and_expand_roles_and_coverage():
    c, _ = _client()
    jobs = c.get("/api/jobradar/jobs").json()["items"]
    ids = [j["id"] for j in jobs[:2]]
    res = c.post("/api/jobradar/jobs/bulk-status", json={"ids": ids, "status": "shortlisted"})
    assert res.status_code == 200 and res.json()["updated"] == 2

    exp = c.post("/api/jobradar/ai/expand-roles", json={"title": "AI Engineer", "location": "Bengaluru"})
    assert exp.status_code == 200
    assert "AI Engineer" in exp.json()["roles"] and len(exp.json()["roles"]) >= 4
    assert fallback_expand("SDE")["keywords"]

    cov = c.get("/api/jobradar/sources/coverage").json()
    by_id = {x["id"]: x for x in cov["items"]}
    assert {"linkedin", "naukri", "indeed", "remotive", "arbeitnow", "remoteok", "himalayas"} <= set(by_id)
    assert len(cov["missingFree"]) == 4

    en = c.post("/api/jobradar/sources/enable-free")
    assert en.status_code == 200 and set(en.json()["added"]) == {"remotive", "arbeitnow", "remoteok", "himalayas"}

    # Second call is idempotent
    en2 = c.post("/api/jobradar/sources/enable-free")
    assert en2.status_code == 200 and en2.json()["added"] == [] and en2.json()["enabled"] == []
    assert c.get("/api/jobradar/sources/coverage").json()["missingFree"] == []
