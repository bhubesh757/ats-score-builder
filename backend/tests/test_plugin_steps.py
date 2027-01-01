from datetime import timedelta

import pytest

from app.jobradar.models import Candidate, JobRadarSettings
from app.jobradar.pipeline.agents import AgentContext
from app.jobradar.plugins import builtins
from app.jobradar.plugins.builtin.steps import NEUTRAL, annual_salary
from app.jobradar.store import Store
from app.mock_llm import MockLLM
from tests.plugin_util import NOW, context

PLUGINS = builtins()


def cand(i="1", **kw) -> Candidate:
    base = dict(id=i, title="Python Developer", company=f"Co{i}", location="Pune, India",
                jd_text="Python, PowerShell, MCP, REST API.", posted_at=NOW - timedelta(hours=2), salary="",
                links=[("x", f"https://x/{i}")], min_experience=1)
    return Candidate(**{**base, **kw})


def step_context(store=None, **kw):
    store = store or Store()
    settings = JobRadarSettings()
    settings.filters = NEUTRAL.model_copy(deep=True)
    agent = AgentContext(store=store, run_id=None, settings=settings, now=NOW, llm=MockLLM(), model="mock",
                         log=lambda *a, **k: None, rechecks=[])
    return context(lambda r: None, agent=agent, **kw)


async def apply(plugin_id, items, config=None, ctx=None):
    p = PLUGINS[plugin_id]
    return await p.apply(p.configure(config or {}), ctx or step_context(), items)


async def test_keyword_and_location_steps_run_only_their_own_checks():
    far = cand(location="Berlin")
    assert (await apply("keyword_filter", [far]))[0].decision == "review"
    assert (await apply("location_filter", [far]))[0].decision == "rejected"
    blocked = (await apply("keyword_filter", [cand(company="Accenture")]))[0]
    assert blocked.reject_reason == "blocked company: Accenture"
    unknown = (await apply("keyword_filter", [cand(posted_at=None, min_experience=None)]))[0]
    assert unknown.review_flags == ["posted date unknown", "experience not stated"]
    remote = await apply("location_filter", [cand("1"), cand("2", location="Remote")],
                         {"locations": [], "remoteOnly": True})
    assert [c.decision for c in remote] == ["rejected", "review"]


@pytest.mark.parametrize("text,expected", [
    ("INR 12L - 18L", (1_800_000, "INR")), ("₹ 12-18 LPA", (1_800_000, "INR")), ("$75k - $95k", (95_000, "USD")),
    ("USD 90-155 / hourly", (322_400, "USD")), ("EUR 4,000 per month", (48_000, "EUR")),
    ("1.2 cr INR", (12_000_000, "INR")), ("900,000-1,400,000", (1_400_000, "")), ("competitive", None),
])
def test_salary_parsing(text, expected):
    assert annual_salary(text) == expected


async def test_salary_filter():
    items = [cand("1", salary="INR 5L"), cand("2", salary="INR 20L"), cand("3", salary="$90k"), cand("4")]
    out = await apply("salary_filter", items, {"minAnnual": 1_000_000})
    assert [c.decision for c in out] == ["rejected", "review", "review", "review"]
    assert out[2].review_flags == ["salary unknown"]
    out = await apply("salary_filter", [cand("4")], {"rejectUnknown": True})
    assert out[0].reject_reason == "salary unknown"


async def test_resume_match_thresholds_and_no_ai():
    ctx = step_context()
    out = await apply("resume_match", [cand()], {"useAi": False}, ctx)
    assert out[0].score > 0 and ctx.llm_calls == 0 and ctx.agent.llm is not None
    assert [r[0] for r in ctx.records] == ["requirements", "score"]
    _, errors = PLUGINS["resume_match"].clean({"matchThreshold": 40})
    assert errors[0][0] == "reviewThreshold"


async def test_store_preview_writes_nothing():
    store = Store()
    ctx = step_context(store, preview=True)
    result = await PLUGINS["store"].emit({}, ctx, [cand()])
    assert result.preview == {"jobs": 1} and store.list_jobs()[1] == 0


async def test_tailor_shortlists_the_best_new_matches():
    store = Store()
    items = [cand(str(i), decision="match", score=60 + i * 10) for i in range(4)]
    for c in items:
        store.upsert_job(c, None, NOW)
    p = PLUGINS["tailor"]
    ctx = step_context(store)
    result = await p.emit(p.configure({"maxPerRun": 1}), ctx, items)
    assert result.delivered == 1 and store.get_job("3")["status"] == "shortlisted"
    assert store.get_job("1")["status"] == "new"
