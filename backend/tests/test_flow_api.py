"""The Flow API: routes, and the same key sets as the frontend's fixtures in tests/fixtures/flow/."""
import asyncio
import json
from pathlib import Path

import httpx
from cryptography.fernet import Fernet

from tests.plugin_util import fixture
from tests.test_jobradar_api import make

FRONT = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "flow"
BASE = "/api/jobradar"
SECRET_URL = "https://hooks.example.com/T0KEN-VALUE"


def front(name):
    return json.loads((FRONT / f"{name}.json").read_text())


def outside(req: httpx.Request) -> httpx.Response:
    if req.url.host == "hooks.example.com":
        return httpx.Response(204)
    if req.url.host == "remotive.com":
        return httpx.Response(200, json=fixture("remotive"))
    if req.url.host == "himalayas.app":
        return httpx.Response(200, json=fixture("himalayas"))
    return httpx.Response(404)


def app(**kw):
    c, store, runner = make(page=outside, SETTINGS_SECRET=Fernet.generate_key().decode(), **kw)
    return c, store, runner


def get(c, path, status=200):
    r = c.get(BASE + path)
    assert r.status_code == status, r.text
    return r.json()


def post(c, path, body, status=200, method="post"):
    r = getattr(c, method)(BASE + path, json=body)
    assert r.status_code == status, r.text
    return r.json()


def put(c, path, body, status=200):
    return post(c, path, body, status, "put")


def run(c, store, runner, flow_id="default"):
    run_id = asyncio.run(runner.run_once("manual", flow_id))
    return get(c, f"/runs/{run_id}")


def keys(a, b):
    assert set(a) == set(b), set(a) ^ set(b)


def webhook_definition(url="{{secrets.u}}"):
    return {"name": "Hook", "description": "", "configSchema": {"type": "object", "properties": {}},
            "secrets": [{"name": "u", "label": "URL", "required": True}], "allowedHosts": ["hooks.example.com"],
            "spec": {"url": url, "body": {"text": "{{job.title}}"}}}


def test_responses_have_the_key_sets_of_the_frontend_fixtures():
    c, store, runner = app()
    custom = front("custom-plugins")["items"][0]
    created = post(c, "/custom-plugins", {"template": "http_json", "definition": custom["definition"]}, 201)
    assert created["id"] == custom["id"]
    keys(created, custom)
    keys(created["definition"], custom["definition"])
    keys(get(c, "/custom-plugins")["items"][0], custom)

    plugins = {p["id"]: p for p in get(c, "/plugins")["items"]}
    for wanted in front("plugins")["items"]:
        got = plugins[wanted["id"]]
        keys(got, wanted)
        for a, b in zip(got["secrets"], wanted["secrets"], strict=False):
            keys(a, b)
    assert [p["origin"] for p in plugins.values()][-1] == "custom"

    detail = run(c, store, runner)
    wanted = front("run-detail")
    keys(detail, wanted)
    for part in ("steps", "sources", "agents", "logs"):
        keys(detail[part][0], wanted[part][0])

    flows = get(c, "/flows")["items"]
    keys(flows[0], front("flows")["items"][0])
    keys(flows[0]["lastRun"], front("flows")["items"][0]["lastRun"])
    keys(flows[0]["schedule"], front("flows")["items"][0]["schedule"])
    keys(flows[0]["llm"], front("flows")["items"][0]["llm"])
    keys(flows[0]["instances"][0], front("flows")["items"][0]["instances"][0])

    templates = get(c, "/custom-plugins/templates")["items"]
    for got, want in zip(templates, front("templates")["items"], strict=True):
        keys(got, want)
        assert got["template"] == want["template"] and got["kind"] == want["kind"]
        keys(got["starter"], want["starter"])
        # Every starter is valid as it stands.
        assert post(c, "/custom-plugins/validate", {"template": got["template"], "definition": got["starter"]})["ok"]

    result = post(c, "/plugins/remotive/test", {"config": {}})
    keys(result, front("test-result"))
    keys(result["items"][0], front("test-result")["items"][0])
    assert result["ok"] and result["total"] == 2 and len(result["items"][0]["description"]) <= 500


def test_flow_crud_run_and_messages():
    c, store, runner = app()
    made = post(c, "/flows", {"name": "Remote Python"}, 201)
    assert made["id"] == "remote-python" and not made["schedule"]["enabled"] and not made["isDefault"]
    assert [i["pluginId"] for i in made["instances"]] == ["dedupe", "store"]
    body = {"name": "Remote Python", "schedule": {"enabled": True, "hours": [9], "timezone": "Asia/Kolkata"},
            "llm": {"maxCallsPerRun": 20}, "instances": [
                {"instanceId": "s1", "pluginId": "remotive", "enabled": True, "config": {"search": "python"}},
                {"instanceId": "o1", "pluginId": "store", "enabled": True, "config": {"junk": 1}}]}
    saved = put(c, "/flows/remote-python", body)
    assert saved["instances"][1]["config"] == {}
    body["instances"][0]["config"] = {"limit": 9999}
    assert put(c, "/flows/remote-python", body, 400)["error"]["message"] == "instance s1: limit: must be at most 500"
    assert put(c, "/flows/remote-python", {"name": "x"}, 400)["error"]["kind"] == "bad_request"
    put(c, "/flows/nope", body, 404)
    assert c.delete(f"{BASE}/flows/default").status_code == 409

    run_id = runner.begin("manual", "remote-python")
    assert c.post(f"{BASE}/flows/default/run", json={}).status_code == 409
    assert c.delete(f"{BASE}/flows/remote-python").status_code == 409
    runner.store.release_lock(run_id)
    assert c.post(f"{BASE}/flows/remote-python/run", json={}).status_code == 202
    assert get(c, "/runs?flowId=remote-python")["total"] == 2 and get(c, "/runs?flowId=default")["total"] == 0


def test_secrets_are_write_only():
    c, store, _ = app()
    info = put(c, "/plugins/adzuna/secrets", {"secrets": {"appId": "very-secret-id"}})
    assert [s["set"] for s in info["secrets"]] == [True, False]
    assert "very-secret-id" not in json.dumps([get(c, "/plugins"), store.secret_tokens("adzuna")])
    assert put(c, "/plugins/adzuna/secrets", {"secrets": {"appId": None}})["secrets"][0]["set"] is False
    put(c, "/plugins/adzuna/secrets", {"secrets": {"other": "x"}}, 400)
    put(c, "/plugins/remotive_x/secrets", {"secrets": {}}, 404)
    plain, *_ = make()
    message = put(plain, "/plugins/adzuna/secrets", {"secrets": {"appId": "x"}}, 400)["error"]["message"]
    assert message == "Set SETTINGS_SECRET on the server to save secrets"
    post(plain, "/custom-plugins", {"template": "webhook", "definition": webhook_definition(),
                                    "secrets": {"u": SECRET_URL}}, 400)
    assert get(plain, "/custom-plugins")["items"] == []


def test_custom_plugin_lifecycle_and_secret_reset():
    c, store, runner = app()
    made = post(c, "/custom-plugins", {"template": "webhook", "definition": webhook_definition(),
                                       "secrets": {"u": SECRET_URL}}, 201)
    pid = made["id"]
    assert made["secrets"] == [{"name": "u", "set": True}] and "T0KEN" not in json.dumps(made)
    # Secrets left out are kept while the request target is unchanged.
    renamed = put(c, f"/custom-plugins/{pid}", {"definition": {**webhook_definition(), "name": "Hook 2"}})
    assert renamed["version"] == 2 and renamed["secrets"][0]["set"]

    run(c, store, runner)
    for path, body in ((f"/custom-plugins/{pid}/test", {"config": {}, "send": True}),
                       ("/custom-plugins/test", {"template": "webhook", "definition": webhook_definition(),
                                                 "config": {}, "id": pid, "send": True})):
        result = post(c, path, body)
        assert result["ok"] and result["preview"] and "T0KEN" not in json.dumps(result), result
    assert not store._q("SELECT * FROM deliveries")

    moved = {**webhook_definition(), "allowedHosts": ["hooks.example.com", "evil.example.com"]}
    draft = post(c, "/custom-plugins/test", {"template": "webhook", "definition": moved, "config": {}, "id": pid,
                                             "send": True})
    assert not draft["ok"] and draft["error"]["code"] == "auth"  # the saved secret is not reused elsewhere
    assert put(c, f"/custom-plugins/{pid}", {"definition": moved})["secrets"][0]["set"] is False
    again = put(c, f"/custom-plugins/{pid}", {"definition": webhook_definition(), "secrets": {"u": SECRET_URL}})
    assert again["secrets"][0]["set"]

    exported = get(c, f"/custom-plugins/{pid}/export")
    assert set(exported) == {"jobradarPlugin", "template", "definition"} and "T0KEN" not in json.dumps(exported)
    copy = post(c, "/custom-plugins/import", exported, 201)
    assert copy["id"] != pid and not copy["secrets"][0]["set"]

    flow = post(c, "/flows", {"name": "F", "instances": [
        {"instanceId": "w", "pluginId": pid, "enabled": True, "config": {}}]}, 201)
    assert "F" in c.delete(f"{BASE}/custom-plugins/{pid}").json()["error"]["message"]
    put(c, f"/flows/{flow['id']}", {**flow, "instances": []})
    assert c.delete(f"{BASE}/custom-plugins/{pid}").json() == {"ok": True}
    get(c, f"/custom-plugins/{pid}", 404)


def test_validate_reports_dot_paths():
    c, *_ = app()
    out = post(c, "/custom-plugins/validate", {"template": "http_json", "definition": {
        "name": "", "spec": {"url": "https://x.com", "items": "a", "fields": {"title": "t"}}}})
    assert out["ok"] is False and {"name", "spec.fields.url"} <= {i["path"] for i in out["issues"]}
    post(c, "/custom-plugins/validate", {"template": "nope", "definition": {}}, 400)
    post(c, "/custom-plugins/validate", {"definition": {}}, 400)


def test_step_and_output_tests_need_stored_jobs_and_write_nothing():
    c, store, runner = app()
    result = post(c, "/plugins/location_filter/test", {"config": {}})
    assert result["error"] == {"code": "config", "message": "Run a flow first to get sample jobs"}
    run(c, store, runner)
    before = json.dumps(store.all_jobs()), store.list_runs()[1], store.get_kv("digest_latest")
    for plugin in ("dedupe", "keyword_filter", "location_filter", "salary_filter", "resume_match", "ai_triage",
                   "store", "daily_digest", "tailor"):
        result = post(c, f"/plugins/{plugin}/test", {"config": {}, "limit": 2})
        assert result["ok"] and len(result["items"]) == 2, (plugin, result)
    assert (json.dumps(store.all_jobs()), store.list_runs()[1], store.get_kv("digest_latest")) == before
    assert "config: minAnnual" in post(c, "/plugins/salary_filter/test", {"config": {"minAnnual": -1}},
                                       400)["error"]["message"]


def test_a_custom_source_built_through_the_api_runs_in_a_flow():
    c, store, runner = app()
    custom = front("custom-plugins")["items"][0]["definition"]
    pid = post(c, "/custom-plugins", {"template": "http_json", "definition": custom}, 201)["id"]
    assert post(c, f"/custom-plugins/{pid}/test", {"config": {}})["total"] == 6
    flow = post(c, "/flows", {"name": "H", "instances": [
        {"instanceId": "s", "pluginId": pid, "enabled": True, "config": {}},
        {"instanceId": "o", "pluginId": "store", "enabled": True, "config": {}}]}, 201)
    runner.sources_factory, runner.transport = None, httpx.MockTransport(outside)  # use the flow's own sources
    detail = run(c, store, runner, flow["id"])
    assert detail["status"] == "success" and detail["newJobs"] == 3 and detail["fetched"] == 6 and detail["steps"][0]["name"] == custom["name"]
