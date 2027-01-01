from datetime import UTC, datetime, timedelta

import pytest

from app.jobradar.models import Candidate, Filters, JobRadarSettings, LlmSettings, RawJob, Requirements
from app.jobradar.pipeline.agents import (
    AgentContext, DedupeAgent, FilterAgent, NormaliseAgent, RequirementsAgent, ScoreAgent, TriageAgent, TriageOut,
    mock_triage, run_workflow,
)
from app.jobradar.pipeline.filters import any_role, apply_filters, location_ok
from app.jobradar.pipeline.normalise import dedupe, html_to_text, job_id, location_key, min_experience, normalise
from app.jobradar.pipeline.score import score_candidate
from app.jobradar.store import Store
from app.llm import LLMError
from app.mock_llm import MockLLM

NOW = datetime(2026, 12, 31, 6, tzinfo=UTC)


def raw(**kw) -> RawJob:
    base = dict(source="greenhouse", url="https://x/1", title="Associate SRE", company="Acme", location="Pune, India",
                description="Requirements: 1-3 years of experience. Python, PowerShell, MCP.",
                posted_at=NOW - timedelta(hours=5))
    base.update(kw)
    return RawJob(**base)


def cand(**kw) -> Candidate:
    return normalise(raw(**kw))


# ---------- normalise / dedupe ----------

def test_html_to_text_lists_and_entities():
    assert html_to_text("<p>A &amp; B</p><ul><li>one</li><li>two</li></ul>") == "A & B\n- one\n- two"


@pytest.mark.parametrize("text,years", [
    ("2-5 years of experience", 2), ("3+ years experience in Python", 3), ("minimum 4 years of relevant experience", 4),
    ("Experience: 1-3 Yrs", 1), ("at least 2 years of hands-on experience", 2), ("no number here", None),
    ("0-2 years of experience", 0),
])
def test_min_experience(text, years):
    assert min_experience(text) == years


def test_location_key_aliases_and_remote():
    assert location_key("Bangalore, Karnataka, India") == "bengaluru"
    assert location_key("Remote (India)") == "remote"
    assert location_key("") == ""


def test_job_id_merges_same_job_across_boards():
    a = job_id("Brightpath Pvt Ltd", "GenAI Engineer", "Hyderabad, India")
    b = job_id("Brightpath", "GenAI  engineer", "Hyderabad, Telangana, India")
    assert a == b and len(a) == 32
    assert a != job_id("Brightpath", "GenAI Engineer", "Pune")


def test_dedupe_keeps_links_and_longest_jd():
    a = cand(source="linkedin_alert", url="https://li/1", description="")
    b = cand(source="greenhouse", url="https://gh/1")
    out = dedupe([a, b])
    assert len(out) == 1
    assert out[0].sources == ["linkedin_alert", "greenhouse"]
    assert "Python" in out[0].jd_text and out[0].min_experience == 1


# ---------- filters ----------

F = Filters()


@pytest.mark.parametrize("kw,reason", [
    (dict(company="Accenture Solutions"), "blocked company"),
    (dict(description="Campus only. Python."), "blocked word: campus only"),
    (dict(posted_at=NOW - timedelta(days=5)), "posted 5 days ago"),
    (dict(location="London, UK"), "location London, UK"),
    (dict(title="Frontend Developer"), "title is not one of your roles"),
    (dict(description="Requirements: 6+ years of experience"), "asks 6+ years"),
])
def test_filter_rejections(kw, reason):
    c = apply_filters(cand(**kw), F, NOW)
    assert c.decision == "rejected" and reason in c.reject_reason


def test_filter_order_blocked_company_first():
    c = apply_filters(cand(company="Accenture", location="London", posted_at=NOW - timedelta(days=9)), F, NOW)
    assert c.reject_reason.startswith("blocked company")


def test_filter_flags_unknowns_and_stretch():
    c = apply_filters(cand(posted_at=None, location="", description="Python"), F, NOW)
    assert c.decision == "review"
    assert set(c.review_flags) == {"posted date unknown", "location unknown", "experience not stated"}
    c2 = apply_filters(cand(description="3 years of experience required. Python"), F, NOW)
    assert c2.review_flags == ["stretch: asks 3 years"]


def test_allow_list_is_a_hard_filter():
    f = Filters(companiesAllow=["Google", "Microsoft"])
    assert apply_filters(cand(company="Acme"), f, NOW).reject_reason == "company is not in your allow list"
    assert apply_filters(cand(company="Google India Pvt Ltd"), f, NOW).decision == "review"


@pytest.mark.parametrize("title,ok", [
    ("Site Reliability Engineer II", True), ("Software Development Engineer I", True), ("ML Engineer", True),
    ("Generative AI Developer", True), ("Python Developer", True), ("Sales Manager", False),
])
def test_roles(title, ok):
    assert any_role(title, F.roles) is ok


def test_location_rules():
    assert location_ok("Chennai", ["India"]) is True
    assert location_ok("Remote", ["Remote India"]) is True
    assert location_ok("Remote, USA", ["Remote India"]) is False
    assert location_ok("", ["India"]) is None
    assert location_ok("Anywhere", []) is True


# ---------- score ----------

def test_score_breakdown_and_reason():
    c = apply_filters(cand(), F, NOW)
    c.requirements = Requirements(["Python", "PowerShell", "Kubernetes"], ["MCP"])
    score_candidate(c, F)
    assert c.breakdown == {"skills": 29, "experience": 20, "title": 15, "domain": 11, "company": 5}
    assert c.score == 80 and c.decision == "match"
    assert c.matched == ["Python", "PowerShell", "MCP"] and c.missing == ["Kubernetes"]
    assert c.reason == "Matched Python, PowerShell, MCP; missing Kubernetes"


def test_unknown_experience_caps_at_review():
    c = apply_filters(cand(description="Python, PowerShell, MCP, LangChain"), F, NOW)
    c.requirements = Requirements(["Python", "PowerShell", "MCP"], [])
    score_candidate(c, F)
    assert c.score >= 70 and c.decision == "review" and "experience not stated" in c.reason


def test_low_score_rejected_with_reason():
    c = apply_filters(cand(description="1 year of experience. Java, Go, Rust, Scala"), F, NOW)
    c.requirements = Requirements(["Java", "Rust", "Scala", "Kotlin"], [])
    score_candidate(c, F)
    assert c.decision == "rejected" and c.reject_reason.startswith("score ")


def test_alert_without_jd_gets_neutral_skill_points():
    c = apply_filters(cand(description=""), F, NOW)
    score_candidate(c, F)
    assert c.breakdown["skills"] == 20 and "no JD text" in c.reason


def test_rejected_jobs_are_not_scored():
    c = apply_filters(cand(company="Accenture"), F, NOW)
    assert score_candidate(c, F).score == 0


# ---------- agents ----------

def make_ctx(client=None, **settings_kw) -> AgentContext:
    logs = []
    ctx = AgentContext(store=Store(), run_id=None, settings=JobRadarSettings(**settings_kw), now=NOW, llm=client,
                       model=getattr(client, "model", "none"), log=lambda *a, **k: logs.append(a))
    ctx.logs = logs  # type: ignore[attr-defined]
    return ctx


class FailingLLM:
    model = "broken-model"

    async def generate_json(self, **kw):
        raise LLMError("quota", "limit", 429)


class CountingLLM(MockLLM):
    model = "same-model"

    def __init__(self):
        self.tasks = []

    async def generate_json(self, **kw):
        self.tasks.append(kw["task"])
        return await super().generate_json(**kw)


async def test_requirements_agent_uses_llm_then_cache():
    ctx = make_ctx(CountingLLM())
    items = await FilterAgent().run(ctx, [cand()])
    agent = RequirementsAgent()
    await agent.run(ctx, items)
    assert items[0].requirements.from_llm and "Python" in items[0].requirements.must_have + items[0].requirements.nice_to_have
    assert agent.llm_calls == 1
    ctx.store.upsert_job(items[0], None, NOW)
    fresh = await FilterAgent().run(ctx, [cand()])
    agent2 = RequirementsAgent()
    await agent2.run(ctx, fresh)
    assert agent2.llm_calls == 0 and "1 from earlier runs" in agent2.note


async def test_requirements_agent_falls_back_on_llm_error():
    ctx = make_ctx(FailingLLM())
    items = await FilterAgent().run(ctx, [cand()])
    await RequirementsAgent().run(ctx, items)
    assert items[0].requirements and not items[0].requirements.from_llm
    assert any("model call failed (quota)" in a[2] for a in ctx.logs)


async def test_llm_budget_is_respected():
    ctx = make_ctx(CountingLLM(), llm=LlmSettings(maxCallsPerRun=1))
    items = await FilterAgent().run(ctx, [cand(), cand(title="Python Developer", url="https://x/2")])
    await RequirementsAgent().run(ctx, items)
    assert ctx.llm_calls == 1
    assert [i.requirements.from_llm for i in items] == [True, False]


async def test_requirements_fill_missing_experience_and_rescore_rejects():
    class YearsLLM(MockLLM):
        model = "m"

        async def generate_json(self, **kw):
            out = await super().generate_json(**kw)
            out.yearsRequired = 8
            return out

    ctx = make_ctx(YearsLLM())
    items = await FilterAgent().run(ctx, [cand(description="Python, PowerShell")])
    await RequirementsAgent().run(ctx, items)
    await ScoreAgent().run(ctx, items)
    assert items[0].decision == "rejected" and "asks 8+ years" in items[0].reject_reason


def test_mock_triage_rules():
    assert mock_triage({"score": 68, "flags": [], "missing": []}).verdict == "match"
    assert mock_triage({"score": 50, "flags": [], "missing": ["a", "b", "c"]}).verdict == "reject"
    assert mock_triage({"score": 60, "flags": ["x"], "missing": []}).verdict == "review"


async def test_triage_never_promotes_a_job_with_open_checks():
    class Yes:
        model = "m"

        async def generate_json(self, **kw):
            return TriageOut(verdict="match", reason="fits")

    ctx = make_ctx(Yes())
    a, b = cand(), cand(url="https://x/2", title="Python Developer")
    a.decision, b.decision = "review", "review"
    b.review_flags = ["experience not stated"]
    await TriageAgent().run(ctx, [a, b])
    assert a.decision == "match" and "Triage: fits" in a.reason
    assert b.decision == "review"


async def test_triage_can_be_turned_off():
    ctx = make_ctx(CountingLLM(), llm=LlmSettings(triageReview=False))
    c = cand()
    c.decision = "review"
    agent = TriageAgent()
    await agent.run(ctx, [c])
    assert agent.status == "skipped" and ctx.llm_calls == 0


async def test_all_llm_agents_share_one_model():
    llm = CountingLLM()
    ctx = make_ctx(llm)
    store = ctx.store
    ctx.run_id = store.create_run("manual")
    agents = [NormaliseAgent(), DedupeAgent(), FilterAgent(), RequirementsAgent(), ScoreAgent(), TriageAgent()]
    await run_workflow(ctx, agents, [raw(), raw(url="https://x/2", title="Python Developer")])
    steps = store.agent_steps(ctx.run_id)
    assert [s["agent"] for s in steps] == ["normalise", "dedupe", "filter", "requirements", "score", "triage"]
    assert {s["model"] for s in steps} == {"same-model"}
    assert set(llm.tasks) <= {"jd", "jobradar_triage"}
