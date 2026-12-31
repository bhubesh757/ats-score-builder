"""Every source against its real endpoint. Run: JOBRADAR_LIVE=1 uv run pytest -s -rsxX tests/live

Companies move job boards, so treat a single 404 as a stale slug.
"""
import asyncio
import os
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.jobradar.plugins import builtins
from app.jobradar.runner import Runner
from app.jobradar.sources.base import SourceError
from app.jobradar.store import Store
from app.main import create_app
from app.mock_llm import MockLLM

SINCE = datetime.now(UTC) - timedelta(days=30)


def check(label: str, jobs: list, dated: bool = True) -> None:
    print(f"\nLIVE {label}: {len(jobs)} jobs")
    assert jobs, f"{label}: no jobs"
    for j in jobs:
        assert j.title.strip(), label
        assert j.url.startswith("https://"), (label, j.url)
    if dated:
        assert any(j.posted_at for j in jobs), f"{label}: no date could be read"


def fetch(plugin_id: str, config: dict, settings: Settings | None = None) -> list:
    app = settings or Settings(_env_file=None, LLM_PROVIDER="mock")
    runner = Runner(Store(), app)
    plugin = builtins()[plugin_id]
    warnings: list[str] = []
    ctx = runner.plugin_context(plugin, instance_id="live", log=lambda _level, m: warnings.append(m))
    try:
        jobs = asyncio.run(plugin.fetch(plugin.configure(config), ctx, SINCE))
    except SourceError as e:
        pytest.fail(f"{plugin_id}: {e.code}: {e.text} {warnings}")
    if warnings:
        print(f"\nLIVE {plugin_id} warnings: {warnings[:5]}")
    return jobs


BOARDS = [("greenhouse", s) for s in ("gitlab", "stripe", "groww", "razorpaysoftwareprivatelimited")] + [
    ("lever", s) for s in ("palantir", "meesho", "cred")] + [
    ("ashby", "ashby"), ("workable", "huggingface"), ("recruitee", "bunq")]


@pytest.mark.parametrize("plugin_id,slug", BOARDS)
def test_company_board(plugin_id, slug):
    check(f"{plugin_id}/{slug}", fetch(plugin_id, {"companies": [slug]}))


def test_smartrecruiters():
    check("smartrecruiters/Freshworks", fetch("smartrecruiters", {"companies": ["Freshworks"], "maxDetails": 3}))


@pytest.mark.parametrize("plugin_id,config", [
    ("remotive", {}), ("arbeitnow", {}), ("remoteok", {}), ("himalayas", {"country": "IN"})])
def test_aggregator(plugin_id, config):
    check(plugin_id, fetch(plugin_id, config))


def test_themuse():
    runner = Runner(Store(), Settings(_env_file=None, LLM_PROVIDER="mock"))
    plugin = builtins()["themuse"]
    ctx = runner.plugin_context(plugin, instance_id="live", log=lambda *_: None)
    try:
        jobs = asyncio.run(plugin.fetch(plugin.configure({}), ctx, SINCE))
    except SourceError as e:
        if e.code in ("auth", "not_found"):  # refused: 403 (bot challenge) or 404, both seen
            pytest.xfail(f"themuse refused the request: {e.text}")
        raise
    check("themuse", jobs)


@pytest.mark.parametrize("plugin_id,env,config", [
    ("adzuna", ("ADZUNA_APP_ID", "ADZUNA_APP_KEY"), {}),
    ("jooble", ("JOOBLE_API_KEY",), {"keywords": "python developer"}),
    ("jsearch", ("JSEARCH_API_KEY",), {"roles": ["python developer"]}),
    ("email_alerts", ("GMAIL_ACCESS_TOKEN",), {}),
])
def test_with_credentials(plugin_id, env, config):
    if not all(os.environ.get(name) for name in env):
        pytest.skip(f"{plugin_id}: set {', '.join(env)}")
    check(plugin_id, fetch(plugin_id, config), dated=False)


# ---------- user-built plugins, through the API ----------

def api():
    settings = Settings(_env_file=None, LLM_PROVIDER="mock", JOBRADAR_ENABLED=True, JOBRADAR_SCHEDULER=False,
                        JOBRADAR_DB_PATH=":memory:")
    app = create_app(settings)
    runner = app.state.jobradar.runner
    runner.llm_factory = lambda _: (MockLLM(), "mock")
    return TestClient(app), runner


def created(client, template: str) -> str:
    starters = client.get("/api/jobradar/custom-plugins/templates").json()["items"]
    definition = next(t["starter"] for t in starters if t["template"] == template)
    res = client.post("/api/jobradar/custom-plugins", json={"template": template, "definition": definition})
    assert res.status_code == 201, res.text
    return res.json()["id"]


def check_plugin(client, plugin_id: str) -> dict:
    res = client.post(f"/api/jobradar/custom-plugins/{plugin_id}/test", json={"config": {}, "limit": 20})
    result = res.json()
    assert res.status_code == 200 and result["ok"], result
    print(f"\nLIVE {plugin_id} test: {result['total']} jobs")
    assert result["total"] >= 1
    assert all(i["title"] and i["url"].startswith("https://") for i in result["items"])
    assert any(i["postedAt"] for i in result["items"])
    return result


def test_custom_http_json_and_a_flow_run():
    client, runner = api()
    pid = created(client, "http_json")  # the Himalayas definition of FLOW-SPEC 6.3
    check_plugin(client, pid)
    res = client.post("/api/jobradar/flows", json={"name": "live", "instances": [
        {"instanceId": "s", "pluginId": pid, "enabled": True, "config": {}},
        {"instanceId": "o", "pluginId": "store", "enabled": True, "config": {}}]})
    assert res.status_code == 201, res.text
    run_id = asyncio.run(runner.run_once("manual", "live"))
    detail = client.get(f"/api/jobradar/runs/{run_id}").json()
    print(f"\nLIVE flow run: {detail['status']}, fetched {detail['fetched']}, new {detail['newJobs']}")
    assert detail["status"] == "success" and detail["newJobs"] >= 1, detail["steps"]


def test_custom_rss():
    client, _ = api()
    result = check_plugin(client, created(client, "rss"))  # We Work Remotely, "Company: Title"
    assert any(i["company"] for i in result["items"])
