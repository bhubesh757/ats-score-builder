"""Defects found by running the Flow feature on real data. Each test fails until the product bug is fixed."""
from tests.test_flow_api import app, post, run
from app.jobradar.models import RawJob
from app.jobradar.pipeline.filters import location_ok
from app.jobradar.pipeline.normalise import dedupe, normalise

EMPTY = {"type": "object", "properties": {}}


def custom(c, template, spec):
    definition = {"name": f"my {template}", "description": "", "configSchema": EMPTY, "secrets": [],
                  "allowedHosts": [], "spec": spec}
    return post(c, "/custom-plugins", {"template": template, "definition": definition}, 201)["id"]


RULE = {"when": {"field": "title", "op": "contains", "value": "python"}, "action": "keep", "label": "python"}
AI = {"prompt": "Visa sponsorship? {{job.title}}", "output": "label", "labels": ["yes", "no"], "maxCalls": 2}


def flow_with(c, step_id):
    return post(c, "/flows", {"name": "custom step", "instances": [
        {"instanceId": "s", "pluginId": "samples", "enabled": True, "config": {}},
        {"instanceId": "r", "pluginId": step_id, "enabled": True, "config": {}},
        {"instanceId": "o", "pluginId": "store", "enabled": True, "config": {}}]}, 201)["id"]


def test_a_flow_with_a_custom_rule_step_runs():
    c, store, runner = app()
    detail = run(c, store, runner, flow_with(c, custom(c, "rule", RULE)))
    assert detail["status"] == "success", detail["error"]


def test_a_custom_ai_step_can_be_tested_on_stored_jobs():
    c, store, runner = app()
    run(c, store, runner)
    pid = custom(c, "ai", AI)
    result = post(c, f"/custom-plugins/{pid}/test", {"config": {}, "limit": 2})
    assert result["ok"], result["error"]


def test_dedupe_keeps_remote_jobs_for_different_countries_apart():
    jobs = [normalise(RawJob(source="himalayas", url=f"https://x.example/{n}", title="Backend Engineer",
                             company="Acme", location=where, description="x", posted_at=None))
            for n, where in enumerate(("Remote, United States", "Remote, India"))]
    assert any("India" in j.location for j in dedupe(jobs))


def test_india_does_not_match_indiana():
    assert location_ok("Indianapolis, Indiana", ["India"]) is False
