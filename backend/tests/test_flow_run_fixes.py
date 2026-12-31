"""Flow runs with custom steps, a responsive API during a run, and the other defects found on real data."""
import asyncio
import json
import time

import httpx
import pytest

from app.jobradar.models import Candidate, RawJob
from app.jobradar.pipeline.agents import AgentContext, StoreAgent, triage_reserve
from app.jobradar.pipeline.filters import location_ok
from app.jobradar.pipeline.normalise import dedupe, job_id, normalise, remote_key
from app.jobradar.sources.gmail_alerts import parse_linkedin_alert
from app.jobradar.store import Store
from app.text import first_keyword
from tests.test_flow_api import app, get, post, put, run
from tests.test_flow_real_data_bugs import AI, RULE, custom
from tests.test_jobradar_api import NOW

MCP = {"url": "https://mcp.example.com/mcp", "tool": "check", "arguments": {"t": "{{job.title}}"}, "mode": "step",
       "step": {"resultPath": "verdict", "rejectWhen": ["no"], "maxCalls": 2}}


def mcp_server(req):
    if req.method == "DELETE":
        return httpx.Response(200)
    m = json.loads(req.content)
    if "id" not in m:
        return httpx.Response(202)
    result = {"initialize": {}, "tools/list": {"tools": [{"name": "check"}]},
              "tools/call": {"structuredContent": {"verdict": "yes"}, "content": []}}[m["method"]]
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": m["id"], "result": result})


def flow(c, *steps, **llm):
    instances = [{"instanceId": "s", "pluginId": "samples", "config": {}}]
    instances += [{"instanceId": f"i{n}", "pluginId": p, "config": {}} for n, p in enumerate(steps)]
    instances.append({"instanceId": "o", "pluginId": "store", "config": {}})
    return post(c, "/flows", {"name": "steps", "instances": instances, "llm": llm or {}}, 201)["id"]


@pytest.mark.parametrize("template,spec", [("rule", RULE), ("ai", AI), ("mcp", MCP)])
def test_a_flow_runs_each_kind_of_custom_step(template, spec):
    c, store, runner = app()
    runner.transport = httpx.MockTransport(mcp_server)
    detail = run(c, store, runner, flow(c, custom(c, template, spec)))
    assert detail["status"] == "success", detail["logs"]
    step = next(s for s in detail["steps"] if s["kind"] == "step")
    assert step["status"] == "ok" and step["itemsIn"] > 0
    if template == "ai":
        assert step["llmCalls"] == 2  # its own maxCalls


@pytest.mark.parametrize("template,spec", [("ai", AI), ("mcp", MCP)])
def test_a_custom_step_is_tested_on_two_stored_jobs(template, spec):
    c, store, _ = app()
    jobs = [normalise(RawJob(source="x", url=f"https://x.example/{n}", title=f"Engineer {n}", company="Acme",
                             description="Python")) for n in range(2)]
    store.upsert_jobs(jobs, None, NOW)
    c.app.state.jobradar_transport = httpx.MockTransport(mcp_server)
    result = post(c, f"/custom-plugins/{custom(c, template, spec)}/test", {"config": {}, "limit": 2})
    assert result["ok"] and result["total"] == 2, result["error"]


def cand(n, **kw):
    return Candidate(**{"id": f"id{n}", "title": "Engineer", "company": "Acme", "location": "Pune", "jd_text": "x " * 500, "posted_at": None, "salary": "",
                        "links": [("x", f"https://x.example/{n}")], **kw})


async def test_the_event_loop_answers_while_2000_jobs_are_stored(tmp_path):
    store = Store(str(tmp_path / "jobs.db"))
    ctx = AgentContext(store=store, run_id=None, settings=store.get_settings(), now=NOW, llm=None, model="none",
                       log=lambda *a, **k: None)
    waits, ticks = [], 0

    async def storing():
        await asyncio.sleep(0.01)  # let the clock below start first
        await StoreAgent().run(ctx, [cand(n) for n in range(2000)])

    task = asyncio.create_task(storing())
    while not task.done():
        t0 = time.perf_counter()
        await asyncio.sleep(0.001)
        waits.append(time.perf_counter() - t0)
        ticks += 1
    await task
    assert max(waits) < 0.2 and ticks > 1
    assert store.list_jobs()[1] == 2000 and ctx.counts["new_jobs"] == 2000


def test_a_batch_is_stored_like_single_jobs_and_is_all_or_nothing():
    store = Store()
    assert store.upsert_jobs([cand(1), cand(1, salary="10 LPA"), cand(2)], None, NOW) == 2
    assert store.get_job("id1")["salary"] == "10 LPA" and len(store.events("id1")) == 1
    with pytest.raises(AttributeError):
        store.upsert_jobs([cand(3), cand(4, posted_at="not a date")], None, NOW)
    assert store.get_job("id3") is None and store.upsert_job(cand(3), None, NOW)


@pytest.mark.parametrize("location,key", [
    ("Remote", "remote"), ("Fully Remote", "remote"), ("Remote - Worldwide", "remote"), ("Remote (India)", "remote:india"),
    ("Remote, Bengaluru, India", "remote:india"), ("Remote, United States", "remote:us"), ("US Remote", "remote:us"),
    ("Remote - USA", "remote:us"), ("Bangalore, India", "bengaluru")])
def test_remote_key_keeps_the_country(location, key):
    assert remote_key(location) == key


def remote_job(where, n):
    return normalise(RawJob(source="x", url=f"https://x.example/{n}", title="Backend Engineer", company="Acme",
                            location=where, description="x"))


def test_a_remote_job_stored_under_the_old_id_keeps_its_status():
    store = Store()
    us, india = remote_job("Remote, United States", "us"), remote_job("Remote, India", "in")
    old = job_id("Acme", "Backend Engineer", "Remote")
    store.upsert_job(cand(0, id=old, title="Backend Engineer", location="Remote, United States",
                          links=[*us.links, *india.links]), None, NOW)  # how the two were merged before
    store.set_status(old, "dismissed")
    assert store.stored_id(us) == old and store.stored_id(india) == india.id
    assert store.upsert_jobs(dedupe([india, us]), None, NOW) == 1
    assert us.id == old and store.get_job(old)["status"] == "dismissed"
    assert [x["url"] for x in store.get_job(old)["links"]] == [us.links[0][1]]
    assert [x["url"] for x in store.get_job(india.id)["links"]] == [india.links[0][1]]


@pytest.mark.parametrize("location,ok", [
    ("Bengaluru, Karnataka, India", True), ("India (Remote)", True), ("Pune", True), ("INDIA", True),
    ("Indianapolis, Indiana", False), ("Indiana, US", False)])
def test_location_matches_whole_words(location, ok):
    assert location_ok(location, ["India"]) is ok
    assert location_ok("Remote, Indiana", ["Remote India"]) is False


def test_first_keyword_matches_whole_and_stemmed_phrases():
    assert first_keyword("We are hiring interns for night shifts", ["java", "night shift"]) == "night shift"
    assert first_keyword("JavaScript and C++", ["Java", "C"]) is None


@pytest.mark.parametrize("most,kept", [(0, 0), (1, 0), (3, 1), (8, 2), (40, 10), (500, 10)])
def test_triage_reserve(most, kept):
    assert triage_reserve(most) == kept


def test_resume_match_leaves_model_calls_for_triage():
    c, store, runner = app()
    detail = run(c, store, runner, flow(c, "resume_match", "ai_triage", maxCallsPerRun=4))
    calls = {s["pluginId"]: s["llmCalls"] for s in detail["steps"]}
    assert calls["resume_match"] == 3 and calls["ai_triage"] == 1, calls
    assert any("1 kept for AI triage, 3 for the steps before it" in x["message"] for x in detail["logs"])


def validate(c, url, hosts=()):
    definition = {"name": "n", "description": "", "configSchema": {"type": "object", "properties": {}}, "secrets": [],
                  "allowedHosts": list(hosts), "spec": {"url": url, "items": "jobs[*]",
                                                        "fields": {"title": "t", "url": "u"}}}
    return post(c, "/custom-plugins/validate", {"template": "http_json", "definition": definition})


@pytest.mark.parametrize("url", [
    "http://example.com/jobs", "https://127.0.0.1/jobs", "https://127.1/", "https://2130706433/", "https://[::1]/",
    "https://169.254.169.254/latest", "https://10.0.0.5/", "https://localhost/", "https://api.localhost./",
    "https://metadata.google.internal/", "https://printer.local/", "https://example.com:8443/"])
def test_validate_reports_what_the_network_guard_would_refuse(url):
    out = validate(app()[0], url)
    assert not out["ok"] and {i["path"] for i in out["issues"]} == {"spec.url"}, out


def test_validate_checks_allowed_hosts_and_passes_public_links():
    c = app()[0]
    out = validate(c, "https://example.com/", ["*.internal", "192.168.1.1", "api.example.com"])
    assert [i["path"] for i in out["issues"]] == ["allowedHosts.0", "allowedHosts.1"]
    assert validate(c, "https://example.com/{{since}}")["ok"]


def test_alert_html_is_read_in_one_pass():
    html = ('<table><tr><td><a href="https://www.linkedin.com/comm/jobs/view/42?x=1&amp;y=2"><span>SRE</span></a></td>'
            "</tr><tr><td>Acme · Pune</td></tr></table>")
    job = parse_linkedin_alert(html)[0]
    assert (job.title, job.company, job.location) == ("SRE", "Acme", "Pune")
    t0 = time.perf_counter()
    assert parse_linkedin_alert("<a href='x'>" * 40_000 + "<" * 100_000) == []
    assert time.perf_counter() - t0 < 2


def test_a_save_from_a_stale_version_is_refused():
    c = app()[0]
    made = post(c, "/flows", {"name": "v"}, 201)
    body = {k: made[k] for k in ("name", "instances", "schedule", "llm")}
    second = put(c, f"/flows/{made['id']}", {**body, "name": "second", "baseUpdatedAt": made["updatedAt"]})
    out = put(c, f"/flows/{made['id']}", {**body, "baseUpdatedAt": made["updatedAt"]}, 409)
    assert out == {"error": {"kind": "conflict", "message": "This flow changed elsewhere."}}
    assert get(c, f"/flows/{made['id']}")["name"] == "second"
    put(c, f"/flows/{made['id']}", {**body, "baseUpdatedAt": second["updatedAt"]})
    put(c, f"/flows/{made['id']}", body)  # without it, as before


def test_jobs_from_samples_only_can_be_left_out():
    c, store, _ = app()
    for n, sources in enumerate((["sample:greenhouse", "sample:lever"], ["sample:lever", "greenhouse"], ["lever"],
                                 ["sample"], ["samplex"])):
        store.upsert_job(cand(n, links=[(s, f"https://x.example/{n}/{s}") for s in sources]), None, NOW)
    out = get(c, "/jobs?excludeSource=sample&pageSize=2")
    assert out["total"] == 3
    ids = {j["id"] for p in (1, 2) for j in get(c, f"/jobs?excludeSource=sample&pageSize=2&page={p}")["items"]}
    assert ids == {"id1", "id2", "id4"}
    assert get(c, "/jobs")["total"] == 5
