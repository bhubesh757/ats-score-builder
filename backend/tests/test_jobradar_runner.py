from datetime import UTC, datetime, timedelta

import pytest

from app.config import Settings
from app.jobradar.insights import alerts, digest, mark_digest_sent, preview, skill_gaps, source_health
from app.jobradar.models import Filters, JobRadarSettings, RawJob, Schedule
from app.jobradar.runner import Runner
from app.jobradar.scheduler import Scheduler, next_slot, prev_slot
from app.jobradar.sources.base import SourceError
from app.jobradar.sources.samples import SampleSource
from app.jobradar.store import LockBusy, Store
from app.mock_llm import MockLLM

NOW = datetime(2026, 12, 31, 6, 30, tzinfo=UTC)  # 12:00 IST
APP = Settings(_env_file=None, LLM_PROVIDER="mock")


class FakeSource:
    def __init__(self, name, jobs=None, error=None):
        self.name, self.jobs, self.error = name, jobs or [], error
        self.calls = 0

    async def fetch(self, since):
        self.calls += 1
        if self.error:
            raise self.error
        return list(self.jobs)


def job(i, **kw):
    base = dict(source="greenhouse", url=f"https://x/{i}", title="Python Developer", company=f"Co{i}",
                location="Pune, India", description="1-2 years of experience. Python, PowerShell, MCP, REST APIs.",
                posted_at=NOW - timedelta(hours=3))
    base.update(kw)
    return RawJob(**base)


def runner(store, sources, now=lambda: NOW):
    return Runner(store, APP, now=now, sources_factory=lambda s, c: sources, llm_factory=lambda a: (MockLLM(), "mock"))


async def test_success_run_records_everything():
    store = Store()
    run_id = await runner(store, [FakeSource("a", [job(1), job(2)])]).run_once()
    r = store.get_run(run_id)
    assert r["status"] == "success" and r["fetched"] == 2 and r["new_jobs"] == 2
    assert [s["source"] for s in store.run_sources(run_id)] == ["a"]
    assert len(store.agent_steps(run_id)) == 8
    assert any(l["stage"] == "run" for l in store.logs(run_id))
    assert store.active_run_id() is None


async def test_one_failing_source_makes_run_partial():
    store = Store()
    run_id = await runner(store, [FakeSource("ok", [job(1)]), FakeSource("bad", error=SourceError("rate_limited", "429"))]).run_once()
    assert store.get_run(run_id)["status"] == "partial"
    bad = next(s for s in store.run_sources(run_id) if s["source"] == "bad")
    assert bad["status"] == "failed" and bad["error_code"] == "rate_limited"
    assert store.list_jobs()[1] == 1


async def test_all_sources_failing_makes_run_failed():
    store = Store()
    run_id = await runner(store, [FakeSource("x", error=SourceError("auth", "403")), FakeSource("y", error=RuntimeError())]).run_once()
    r = store.get_run(run_id)
    assert r["status"] == "failed" and r["error"] == "all sources failed"


async def test_no_sources_fails_clearly():
    store = Store()
    run_id = await runner(store, []).run_once()
    assert store.get_run(run_id)["error"] == "no sources are turned on"


async def test_second_run_refused_while_one_is_active():
    store = Store()
    r = runner(store, [FakeSource("a", [job(1)])])
    first = r.begin("manual")
    with pytest.raises(LockBusy):
        r.begin("schedule")
    assert store.list_runs()[0][0]["status"] == "skipped"
    await r.execute(first)
    assert store.get_run(first)["status"] == "success"
    assert r.begin("manual") > first


async def test_new_run_never_overwrites_status_you_set():
    store = Store()
    src = FakeSource("a", [job(1)])
    r = runner(store, [src])
    await r.run_once()
    jid = store.list_jobs()[0][0]["id"]
    store.set_status(jid, "shortlisted")
    await r.run_once()
    j = store.get_job(jid)
    assert j["status"] == "shortlisted"
    assert [e["to_status"] for e in store.events(jid)] == ["new", "shortlisted"]


async def test_cross_source_merge_shows_both_links():
    store = Store()
    await runner(store, [FakeSource("a", [job(1)]), FakeSource("b", [job(1, source="adzuna", url="https://adz/1")])]).run_once()
    rows, total = store.list_jobs()
    assert total == 1 and len(rows[0]["links"]) == 2


def test_recover_interrupted():
    store = Store()
    rid = store.create_run("schedule", "running")
    store.take_lock(rid)
    assert store.recover_interrupted() == 1
    assert store.get_run(rid)["status"] == "interrupted" and store.active_run_id() is None


def test_purge_logs_after_30_days():
    store = Store()
    store.add_log(1, "info", "x", "old", now=NOW - timedelta(days=31))
    store.add_log(1, "info", "x", "new", now=NOW)
    assert store.purge_logs(30, NOW) == 1
    assert [l["message"] for l in store.logs(1)] == ["new"]


async def test_sample_run_end_to_end():
    store = Store()
    run_id = await runner(store, [SampleSource(now=NOW)]).run_once()
    assert store.get_run(run_id)["status"] == "success"
    decisions = {j["title"]: j["decision"] for j in store.list_jobs(page_size=100)[0]}
    assert decisions["AI Engineer, Agents"] == "match"
    assert decisions["Graduate Python Developer"] == "rejected"
    assert decisions["Python Automation Engineer"] == "rejected"  # Accenture is blocked


# ---------- scheduler ----------

def test_next_and_prev_slot_in_ist():
    hours = [0, 6, 12, 18]
    assert next_slot(NOW, hours, "Asia/Kolkata") == datetime(2026, 12, 31, 12, 30, tzinfo=UTC)  # 18:00 IST
    assert prev_slot(NOW, hours, "Asia/Kolkata") == datetime(2026, 12, 31, 6, 30, tzinfo=UTC)  # 12:00 IST
    late = datetime(2026, 12, 31, 20, tzinfo=UTC)  # 01:30 IST next day
    assert prev_slot(late, hours, "Asia/Kolkata") == datetime(2026, 12, 31, 18, 30, tzinfo=UTC)


async def test_scheduler_runs_due_slot_once_and_coalesces():
    store = Store()
    clock = {"t": NOW + timedelta(minutes=5)}
    src = FakeSource("a", [job(1)])
    r = runner(store, [src], now=lambda: clock["t"])
    sch = Scheduler(store, r, now=lambda: clock["t"])
    assert await sch.tick() is not None
    assert await sch.tick() is None  # same slot: no second run
    clock["t"] = NOW + timedelta(hours=14)  # 02:00 IST: the 00:00 slot is 2 h old
    assert sch.due_slot() is None  # older than the 1 h grace: skipped, not run twice
    clock["t"] = NOW + timedelta(hours=12, minutes=20)
    assert await sch.tick() is not None
    assert src.calls == 2


async def test_scheduler_misfire_grace_one_hour():
    store = Store()
    clock = {"t": NOW + timedelta(minutes=59)}
    sch = Scheduler(store, runner(store, [FakeSource("a")], now=lambda: clock["t"]), now=lambda: clock["t"])
    assert sch.due_slot() is not None
    clock["t"] = NOW + timedelta(minutes=61)
    assert sch.due_slot() is None


async def test_paused_scheduler_does_nothing():
    store = Store()
    store.set_paused(True)
    sch = Scheduler(store, runner(store, [FakeSource("a")]), now=lambda: NOW)
    assert await sch.tick() is None and sch.next_run_at() is None


async def test_scheduled_tick_while_run_active_is_skipped():
    store = Store()
    r = runner(store, [FakeSource("a")])
    r.begin("manual")
    sch = Scheduler(store, r, now=lambda: NOW)
    assert await sch.tick() is None
    assert store.run_totals()["skipped"] == 1


def test_custom_schedule_hours():
    store = Store()
    store.save_settings(JobRadarSettings(schedule=Schedule(hours=[9], timezone="Asia/Kolkata")))
    sch = Scheduler(store, runner(store, []), now=lambda: NOW)
    assert sch.next_run_at() == datetime(2027, 1, 1, 3, 30, tzinfo=UTC)


# ---------- insights ----------

async def _seeded():
    store = Store()
    await runner(store, [SampleSource(now=NOW)]).run_once()
    return store


async def test_preview_shows_effect_without_saving():
    store = await _seeded()
    before = store.list_jobs(decision="match")[1]
    p = preview(store, Filters(companiesBlock=["Accenture", "Northwind Labs"]), NOW)
    assert p["total"] == 16 and any(c["company"] == "Northwind Labs" and c["to"] == "rejected" for c in p["changed"])
    assert store.list_jobs(decision="match")[1] == before


async def test_skill_gaps_counts_missing_skills():
    store = await _seeded()
    g = skill_gaps(store, 5)
    assert g["basedOn"] > 0 and g["items"][0]["count"] >= 1


async def test_source_health_three_failures_in_a_row():
    store = Store()
    bad = FakeSource("adzuna", error=SourceError("rate_limited", "429"))
    r = runner(store, [FakeSource("ok", [job(1)]), bad])
    for _ in range(3):
        await r.run_once()
    h = {x["source"]: x for x in source_health(store)}
    assert h["adzuna"]["healthy"] is False and h["adzuna"]["consecutiveFailures"] == 3
    assert h["ok"]["healthy"] is True
    assert any(a["kind"] == "source_unhealthy" for a in alerts(store, NOW, True))


async def test_source_health_zero_jobs_streak():
    store = Store()
    r = runner(store, [FakeSource("empty"), FakeSource("ok", [job(1)])])
    for _ in range(3):
        await r.run_once()
    h = {x["source"]: x for x in source_health(store)}
    assert h["empty"]["consecutiveZero"] == 3 and not h["empty"]["healthy"]


async def test_missed_run_alert_after_13_hours():
    store = Store()
    await runner(store, [FakeSource("a", [job(1)])]).run_once()
    assert not [a for a in alerts(store, NOW + timedelta(hours=12), True) if a["kind"] == "missed_run"]
    assert [a for a in alerts(store, NOW + timedelta(hours=14), True) if a["kind"] == "missed_run"]
    assert not [a for a in alerts(store, NOW + timedelta(hours=14), False) if a["kind"] == "missed_run"]


async def test_digest_only_new_since_last():
    store = await _seeded()
    d = digest(store)
    assert d["count"] >= 1 and "AI Engineer, Agents" in d["text"] and d["subject"].startswith("Job Radar:")
    mark_digest_sent(store, NOW + timedelta(minutes=1))
    assert digest(store)["count"] == 0
