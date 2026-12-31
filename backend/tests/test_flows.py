import asyncio
import json
import sqlite3
from datetime import timedelta

import pytest

from app.config import Settings
from app.jobradar.flows import Flow, FlowError, PluginInstance, validate_instances
from app.jobradar.models import JobRadarSettings, RawJob
from app.jobradar.plugins import builtins
from app.jobradar.runner import Runner
from app.jobradar.scheduler import Scheduler
from app.jobradar.store import Store
from app.mock_llm import MockLLM
from tests.plugin_util import NOW

APP = Settings(_env_file=None, LLM_PROVIDER="mock")


def inst(iid, pid, **config):
    return PluginInstance(instanceId=iid, pluginId=pid, config=config)


def runner(store, **kw):
    return Runner(store, APP, now=lambda: NOW, llm_factory=lambda a: (MockLLM(), "mock"), **kw)


def add_flow(store, fid="f", instances=None, **kw) -> Flow:
    return store.save_flow(Flow(id=fid, name=fid, instances=instances or [
        inst("s", "samples"), inst("d", "dedupe"), inst("o", "store")], **kw))


def test_default_flow_is_built_from_the_old_settings_once(tmp_path):
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.executescript("""
      CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
      CREATE TABLE runs (id INTEGER PRIMARY KEY AUTOINCREMENT, trigger TEXT NOT NULL, status TEXT NOT NULL,
        started_at TEXT NOT NULL, finished_at TEXT, fetched INTEGER DEFAULT 0, new_jobs INTEGER DEFAULT 0,
        matched INTEGER DEFAULT 0, error TEXT DEFAULT '');
      CREATE TABLE run_sources (run_id INTEGER NOT NULL, source TEXT NOT NULL, status TEXT NOT NULL,
        fetched INTEGER DEFAULT 0, duration_ms INTEGER DEFAULT 0, error_code TEXT DEFAULT '', error_text TEXT DEFAULT '');
      INSERT INTO runs(trigger,status,started_at) VALUES('manual','success','2026-12-30T00:00:00+00:00');
    """)
    legacy = {"filters": {"roles": ["SRE"], "maxAgeDays": 9, "thresholds": {"match": 80, "review": 40}},
              "sources": {"samples": {"enabled": False}, "greenhouse": ["gitlab"], "gmail": {"enabled": True}},
              "schedule": {"hours": [9], "timezone": "Asia/Kolkata"}, "llm": {"maxCallsPerRun": 7, "triageReview": False}}
    old.execute("INSERT INTO kv VALUES('settings',?)", (json.dumps(legacy),))
    old.commit(); old.close()

    store = Store(path)
    flow = store.get_flow("default")
    assert [i.instanceId for i in flow.instances] == [
        "d-samples", "d-greenhouse", "d-lever", "d-ashby", "d-adzuna", "d-gmail", "d-dedupe", "d-keyword",
        "d-location", "d-resume", "d-triage", "d-store"]
    on = {i.instanceId for i in flow.instances if i.enabled}
    assert "d-greenhouse" in on and "d-gmail" in on and not on & {"d-samples", "d-lever", "d-triage"}
    assert flow.schedule.enabled and flow.schedule.hours == [9]
    assert store.get_settings() == JobRadarSettings.model_validate(legacy)
    assert store.get_run(1)["flow_id"] == "default" and store.get_kv("settings") == legacy
    store.close()
    assert len(Store(path).list_flows()) == 1  # a second start does not migrate again


def test_settings_round_trip_keeps_other_instances():
    store = Store()
    assert store.get_settings() == JobRadarSettings()
    flow = store.get_flow("default")
    extra = inst("mine", "remotive", search="python")
    store.save_flow(flow.model_copy(update={"instances": [
        extra, *[i for i in flow.instances if i.instanceId not in ("d-keyword", "d-lever", "d-store")]]}))
    s = JobRadarSettings.model_validate({
        "sources": {"samples": {"enabled": False}, "lever": ["meesho"], "adzuna": {"enabled": True, "what": "sre"}},
        "filters": {"roles": ["SRE"], "locations": ["Pune"], "maxAgeDays": 5}, "llm": {"triageReview": False}})
    store.save_settings(s)
    assert store.get_settings() == s
    saved = store.get_flow("default").instances
    assert saved[0] == extra
    ids = [i.instanceId for i in saved]
    assert ids.index("d-lever") < ids.index("d-dedupe") < ids.index("d-keyword") < ids.index("d-location")
    # An empty list turns an enabled source off but keeps its companies.
    store.save_settings(s.model_copy(update={"sources": s.sources.model_copy(update={"lever": []})}))
    lever = next(i for i in store.get_flow("default").instances if i.instanceId == "d-lever")
    assert not lever.enabled and lever.config == {"companies": ["meesho"]} and store.get_settings().sources.lever == []


@pytest.mark.parametrize("instances,message", [
    ([inst("a", "store"), inst("b", "samples")], "instance b: pluginId: sources come first"),
    ([inst("a", "nope")], "instance a: pluginId: unknown plugin"),
    ([inst("a", "samples"), inst("a", "dedupe")], "instance a: instanceId: is used twice"),
    ([inst("s1", "remotive", limit=900)], "instance s1: limit: must be at most 500"),
    ([inst("t", "tailor"), inst("o", "store")], "instance t: pluginId: needs the Store"),
    ([inst("r", "resume_match", matchThreshold=10)], "instance r: reviewThreshold: must not be above"),
])
def test_flow_validation_messages(instances, message):
    with pytest.raises(FlowError) as e:
        validate_instances(instances, builtins())
    assert str(e.value).startswith(message)


async def test_run_records_each_step_and_isolates_failures():
    store = Store()
    add_flow(store, instances=[
        inst("s", "samples"), inst("bad", "greenhouse", companies=["x/y"]), inst("gone", "custom.missing"),
        inst("d", "dedupe"), inst("o", "store")])
    r = runner(store)
    run_id = await r.run_once(flow_id="f")
    run = store.get_run(run_id)
    assert run["status"] == "partial" and run["new_jobs"] == 16 and run["flow_id"] == "f"
    steps = {s["instance_id"]: s for s in store.run_steps(run_id)}
    assert steps["s"]["status"] == "ok" and steps["s"]["items_in"] == 0 and steps["s"]["items_out"] == 18
    assert steps["bad"]["error_code"] == "config" and steps["gone"]["error_code"] == "config"
    assert store.list_jobs()[1] == 16
    assert [x["source"] for x in store.run_sources(run_id)] == ["samples", "greenhouse"]


async def test_a_failing_filter_holds_jobs_at_review(monkeypatch):
    store = Store()
    add_flow(store, instances=[inst("s", "samples"), inst("k", "keyword_filter"), inst("l", "location_filter"),
                               inst("r", "resume_match"), inst("o", "store")])
    r = runner(store)

    async def boom(*_):
        raise RuntimeError("x")

    from app.jobradar.plugins.builtin.steps import LocationFilter

    monkeypatch.setattr(LocationFilter, "apply", boom)
    run_id = await r.run_once(flow_id="f")
    assert store.get_run(run_id)["status"] == "partial"
    jobs = store.list_jobs(page_size=100)[0]
    assert not [j for j in jobs if j["decision"] == "match"] and [j for j in jobs if j["decision"] == "review"]


async def test_a_second_flow_does_not_rescore_the_first_ones_jobs():
    store = Store()
    st = store.get_settings()  # sample jobs are off by default; this test needs some jobs to exist
    store.save_settings(st.model_copy(update={"sources": st.sources.model_copy(
        update={"samples": st.sources.samples.model_copy(update={"enabled": True})})}))
    r = runner(store)
    await r.run_once()
    before = {j["id"]: (j["score"], j["decision"]) for j in store.all_jobs()}
    assert before
    add_flow(store)  # no filters: everything would be "review" with score 0
    await r.run_once(flow_id="f")
    assert {j["id"]: (j["score"], j["decision"]) for j in store.all_jobs()} == before


async def test_scheduler_runs_every_due_flow():
    store = Store()
    add_flow(store, schedule={"enabled": True, "hours": [12], "timezone": "Asia/Kolkata"})
    add_flow(store, "off")
    clock = {"t": NOW + timedelta(minutes=5)}
    r = Runner(store, APP, now=lambda: clock["t"], llm_factory=lambda a: (MockLLM(), "mock"))
    sch = Scheduler(store, r, now=lambda: clock["t"])
    await sch.tick()
    assert sorted(x["flow_id"] for x in store.list_runs()[0]) == ["default", "f"]
    assert await sch.tick() is None
    assert sch.next_run_at() == NOW + timedelta(hours=6)  # the earliest: the default flow at 18:00 IST


async def test_secrets_never_reach_logs_or_run_records(caplog):
    import logging

    import httpx

    from cryptography.fernet import Fernet

    store = Store()

    async def sleep(_):
        return None

    app = Settings(_env_file=None, LLM_PROVIDER="mock", SETTINGS_SECRET=Fernet.generate_key().decode())
    r = Runner(store, app, sleep=sleep, transport=httpx.MockTransport(lambda req: httpx.Response(500)))
    r.secrets.save("jooble", {"apiKey": "sup3r-secret"})
    assert "sup3r-secret" not in json.dumps(store.secret_tokens("jooble"))
    caplog.set_level(logging.DEBUG)
    add_flow(store, instances=[inst("j", "jooble", keywords="sre"), inst("o", "store")])
    run_id = await r.run_once(flow_id="f")
    everything = json.dumps([store.logs(run_id), store.run_steps(run_id), store.run_sources(run_id)])
    assert "server" in everything and "sup3r-secret" not in everything + caplog.text
