"""The Job Radar agent workflow.

    FetchAgent -> NormaliseAgent -> DedupeAgent -> FilterAgent -> RequirementsAgent -> ScoreAgent -> TriageAgent -> StoreAgent

Every agent receives the same AgentContext, and so the same LLM client: one model, built once per run from the ATS
app's provider settings. Only RequirementsAgent and TriageAgent call the model; the others are deterministic tools
(cheaper, repeatable and testable). Each agent records a step (items in/out, LLM calls, time) for the Runs page.

LLM calls are capped per run (settings.llm.maxCallsPerRun). When the model is unavailable, over budget or fails,
the agents fall back to rules and say so in the step note, so a run never fails because of the model.
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from ... import mock_llm
from ...llm import LLMClient, LLMError
from ...service import analyze_jd
from ..models import Candidate, JobRadarSettings, RawJob, Requirements
from ..sources.base import Source, SourceError
from .filters import CHECK_FLAGS, apply_filters
from .normalise import dedupe, normalise
from .score import score_candidate

if TYPE_CHECKING:
    from ..store import Store

MAX_JD_CHARS = 12_000
BATCH = 200  # items handled between two turns of the event loop
MAX_TRIAGE_RESERVE = 10


async def in_batches(fn: Callable[[Any], Any], items: list[Any]) -> list[Any]:
    """[fn(x) for x in items] in a worker thread, a batch at a time, so the API keeps answering during a run."""
    out: list[Any] = []
    for start in range(0, len(items), BATCH):
        out += await asyncio.to_thread(lambda chunk: [fn(x) for x in chunk], items[start:start + BATCH])
    return out


def triage_reserve(max_calls: int) -> int:
    """Model calls only triage may use: a quarter of the run's budget, at most 10."""
    return min(MAX_TRIAGE_RESERVE, max(1, max_calls // 4)) if max_calls > 1 else 0


@dataclass
class AgentContext:
    store: Store
    run_id: int | None
    settings: JobRadarSettings
    now: datetime
    llm: LLMClient | None
    model: str
    log: Callable[..., None]
    llm_calls: int = 0
    source_results: list[dict] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    flow_id: str = "default"
    # None: scoring re-runs every rule filter. A list (a flow): only the flow's own filter steps.
    rechecks: list[Callable[[Candidate], None]] | None = None
    triage_reserve: int = 0  # held back from every other step until triage has run

    def llm_budget_left(self, *, triage: bool = False) -> bool:
        limit = self.settings.llm.maxCallsPerRun - (0 if triage else self.triage_reserve)
        return self.llm is not None and self.llm_calls < limit


class Agent:
    name = "agent"
    uses_llm = False

    def __init__(self) -> None:
        self.note = ""
        self.status: Literal["ok", "failed", "skipped"] = "ok"
        self.llm_calls = 0

    async def run(self, ctx: AgentContext, items: list[Any]) -> list[Any]:  # pragma: no cover - interface
        raise NotImplementedError


# ---------- 1. fetch ----------

class FetchAgent(Agent):
    name = "fetch"

    def __init__(self, sources: list[Source]):
        super().__init__()
        self.sources = sources

    async def _one(self, ctx: AgentContext, src: Source, since: datetime) -> tuple[list[RawJob], dict]:
        t0 = time.perf_counter()
        try:
            jobs = list(await src.fetch(since))
            res = {"source": src.name, "status": "ok", "fetched": len(jobs), "errorCode": "", "errorText": ""}
            ctx.log("info", "fetch", f"{len(jobs)} jobs", source=src.name)
        except SourceError as e:
            jobs = []
            res = {"source": src.name, "status": "failed", "fetched": 0, "errorCode": e.code, "errorText": e.text}
            ctx.log("error", "fetch", f"{e.code}: {e.text}", source=src.name)
        except Exception as e:  # a bug in one source must not stop the others
            jobs = []
            res = {"source": src.name, "status": "failed", "fetched": 0, "errorCode": "error",
                   "errorText": f"unexpected {type(e).__name__}"}
            ctx.log("error", "fetch", f"unexpected {type(e).__name__}", source=src.name)
        res["durationMs"] = int((time.perf_counter() - t0) * 1000)
        return jobs, res

    async def run(self, ctx: AgentContext, items: list[Any]) -> list[RawJob]:
        since: datetime = items[0]
        results = await asyncio.gather(*(self._one(ctx, s, since) for s in self.sources))
        out: list[RawJob] = []
        for jobs, res in results:
            out += jobs
            ctx.source_results.append(res)
            if ctx.run_id is not None:
                ctx.store.add_run_source(ctx.run_id, res["source"], res["status"], res["fetched"], res["durationMs"],
                                         res["errorCode"], res["errorText"])
        failed = sum(1 for _, r in results if r["status"] == "failed")
        self.note = f"{len(self.sources)} sources, {failed} failed"
        ctx.counts["fetched"] = len(out)
        return out


# ---------- 2-4. normalise, dedupe, filter ----------

class NormaliseAgent(Agent):
    name = "normalise"

    async def run(self, ctx: AgentContext, items: list[RawJob]) -> list[Candidate]:
        usable = []
        for r in items:
            if not r.url.startswith(("http://", "https://")) or not r.title.strip():
                ctx.log("warning", "normalise", "skipped an item with no title or link", source=r.source)
                continue
            usable.append(r)
        return await in_batches(normalise, usable)


class DedupeAgent(Agent):
    name = "dedupe"

    async def run(self, ctx: AgentContext, items: list[Candidate]) -> list[Candidate]:
        out = await asyncio.to_thread(dedupe, items)
        merged = sum(1 for c in out if len(c.sources) > 1)
        self.note = f"{len(items) - len(out)} duplicates merged; {merged} jobs seen on 2+ sources"
        return out


class FilterAgent(Agent):
    name = "filter"

    async def run(self, ctx: AgentContext, items: list[Candidate]) -> list[Candidate]:
        await in_batches(lambda c: apply_filters(c, ctx.settings.filters, ctx.now), items)
        rejected = sum(1 for c in items if c.decision == "rejected")
        self.note = f"{rejected} rejected by rules"
        return items


# ---------- 5. requirements (LLM) ----------

class RequirementsAgent(Agent):
    """Extracts must-have / nice-to-have skills and minimum experience from each JD that passed the rules."""
    name = "requirements"
    uses_llm = True

    async def run(self, ctx: AgentContext, items: list[Candidate]) -> list[Candidate]:
        llm_used = cached = fallback = 0
        for n, c in enumerate(items):
            if n % 20 == 0:
                await asyncio.sleep(0)
            if c.decision == "rejected" or not c.jd_text.strip():
                continue
            stored = ctx.store.stored_requirements(ctx.store.stored_id(c))
            if stored and stored.from_llm:
                c.requirements, cached = stored, cached + 1
            elif ctx.llm_budget_left():
                ctx.llm_calls += 1
                self.llm_calls += 1
                try:
                    jd = await analyze_jd(ctx.llm, c.jd_text[:MAX_JD_CHARS])  # type: ignore[arg-type]
                    c.requirements = Requirements(jd.mustHave, jd.niceToHave, jd.yearsRequired, from_llm=True)
                    llm_used += 1
                except (LLMError, ValueError) as e:
                    kind = getattr(e, "kind", type(e).__name__)
                    ctx.log("warning", "requirements", f"model call failed ({kind}); used keyword rules")
                    c.requirements, fallback = await asyncio.to_thread(_rule_requirements, c), fallback + 1
            else:
                c.requirements, fallback = await asyncio.to_thread(_rule_requirements, c), fallback + 1
            if c.min_experience is None and c.requirements and c.requirements.min_experience is not None:
                c.min_experience = c.requirements.min_experience
        self.note = f"{llm_used} by model, {cached} from earlier runs, {fallback} by keyword rules"
        return items


def _rule_requirements(c: Candidate) -> Requirements:
    jd = mock_llm.analyze_jd(c.jd_text[:MAX_JD_CHARS])
    return Requirements(jd.mustHave, jd.niceToHave, jd.yearsRequired, from_llm=False)


# ---------- 6. score ----------

class ScoreAgent(Agent):
    name = "score"

    async def run(self, ctx: AgentContext, items: list[Candidate]) -> list[Candidate]:
        f = ctx.settings.filters

        def score(c: Candidate) -> None:
            if c.decision != "rejected":  # experience may be known now
                if ctx.rechecks is None:
                    apply_filters(c, f, ctx.now)
                else:
                    c.review_flags = [x for x in c.review_flags if not x.startswith(CHECK_FLAGS)]
                    for recheck in ctx.rechecks:
                        if c.decision != "rejected":
                            recheck(c)
            score_candidate(c, f)
            if c.tags:
                c.reason = ". ".join(x for x in (c.reason, *c.tags) if x)

        await in_batches(score, items)
        n = {d: sum(1 for c in items if c.decision == d) for d in ("match", "review", "rejected")}
        self.note = f"{n['match']} match, {n['review']} review, {n['rejected']} rejected"
        return items


# ---------- 7. triage (LLM) ----------

class TriageOut(BaseModel):
    verdict: Literal["match", "review", "reject"]
    reason: str = Field(default="", max_length=400)


TRIAGE_SCHEMA = {
    "type": "object",
    "properties": {"verdict": {"type": "string", "enum": ["match", "review", "reject"]},
                   "reason": {"type": "string"}},
    "required": ["verdict", "reason"],
}

TRIAGE_SYSTEM = ("You screen job postings for one candidate. Judge only from the posting and the candidate's stated "
                 "skills and limits below. Do not invent facts about the job or the candidate. Answer in JSON.")


def triage_prompt(c: Candidate, s: JobRadarSettings) -> str:
    f = s.filters
    r = c.requirements or Requirements()
    return (
        f"Candidate skills: {', '.join(f.skills)}\nCandidate roles: {', '.join(f.roles)}\n"
        f"Most years a job may ask: {f.maxMinExperience:g} (stretch {f.stretchExperience:g})\n\n"
        f"Job: {c.title} at {c.company} ({c.location})\nMinimum experience: {c.min_experience}\n"
        f"Must have: {', '.join(r.must_have)}\nNice to have: {', '.join(r.nice_to_have)}\n"
        f"Rule score: {c.score}/100 {c.breakdown}\nOpen questions: {', '.join(c.review_flags) or 'none'}\n\n"
        f"JD (may be cut):\n{c.jd_text[:3000]}\n\n"
        "Verdict: 'match' if the candidate clearly fits, 'reject' if they clearly don't, else 'review'. "
        "Reason: one short sentence naming the deciding skills or limits."
    )


def mock_triage(inputs: dict) -> TriageOut:
    """Deterministic stand-in used by LLM_PROVIDER=mock."""
    score, flags = inputs["score"], inputs["flags"]
    missing = inputs["missing"]
    if score >= 65 and not flags:
        return TriageOut(verdict="match", reason=f"Strong rule score {score} with no open questions.")
    if score < 52 and len(missing) >= 3:
        return TriageOut(verdict="reject", reason=f"Missing {', '.join(missing[:3])}.")
    return TriageOut(verdict="review", reason="Needs a human look: " + (", ".join(flags) or "borderline score") + ".")


class TriageAgent(Agent):
    """Gives each job in the review band a second opinion from the model.

    It may promote a review job to match (only when no rule check is open) or reject it, always with a reason.
    It never touches rule rejections or matches.
    """
    name = "triage"
    uses_llm = True

    async def run(self, ctx: AgentContext, items: list[Candidate]) -> list[Candidate]:
        if not ctx.settings.llm.triageReview:
            ctx.triage_reserve = 0
            self.status, self.note = "skipped", "turned off in settings"
            return items
        promoted = rejected = asked = 0
        review = sorted((c for c in items if c.decision == "review"), key=lambda c: -c.score)
        for c in review:
            if not ctx.llm_budget_left(triage=True):
                self.note = "model call budget used up; rest left for review. "
                break
            ctx.llm_calls += 1
            self.llm_calls += 1
            asked += 1
            try:
                out = await ctx.llm.generate_json(  # type: ignore[union-attr]
                    system=TRIAGE_SYSTEM, prompt=triage_prompt(c, ctx.settings), json_schema=TRIAGE_SCHEMA,
                    model_cls=TriageOut, task="jobradar_triage",
                    inputs={"score": c.score, "flags": c.review_flags, "missing": c.missing},
                )
            except (LLMError, ValueError) as e:
                ctx.log("warning", "triage", f"model call failed ({getattr(e, 'kind', type(e).__name__)}); kept as review")
                continue
            reason = " ".join(out.reason.split())[:200]
            if out.verdict == "match" and not c.review_flags:
                c.decision, promoted = "match", promoted + 1
                c.reason = f"{c.reason}. Triage: {reason}" if reason else c.reason
            elif out.verdict == "reject":
                c.decision, c.reject_reason, rejected = "rejected", f"triage: {reason or 'not a fit'}", rejected + 1
            elif reason:
                c.reason = f"{c.reason}. Triage: {reason}"
        ctx.triage_reserve = 0  # later steps may use what triage did not
        self.note += f"{asked} reviewed by model: {promoted} promoted, {rejected} rejected"
        return items


# ---------- 8. store ----------

class StoreAgent(Agent):
    name = "store"

    async def run(self, ctx: AgentContext, items: list[Candidate]) -> list[Candidate]:
        new = 0
        for start in range(0, len(items), BATCH):  # one transaction per batch, off the event loop
            new += await asyncio.to_thread(ctx.store.upsert_jobs, items[start:start + BATCH], ctx.run_id, ctx.now,
                                           ctx.flow_id)
        ctx.counts["new_jobs"] = new
        ctx.counts["matched"] = sum(1 for c in items if c.decision == "match")
        self.note = f"{new} new, {len(items) - new} updated"
        return items


def default_agents(sources: list[Source]) -> list[Agent]:
    return [FetchAgent(sources), NormaliseAgent(), DedupeAgent(), FilterAgent(), RequirementsAgent(), ScoreAgent(),
            TriageAgent(), StoreAgent()]


async def run_workflow(ctx: AgentContext, agents: list[Agent], first_input: list[Any]) -> list[Any]:
    items = first_input
    for seq, agent in enumerate(agents, 1):
        t0 = time.perf_counter()
        n_in = len(items) if agent.name != "fetch" else len(getattr(agent, "sources", []))
        try:
            items = await agent.run(ctx, items)
        except Exception as e:
            agent.status, agent.note = "failed", f"{type(e).__name__}"
            _record(ctx, seq, agent, n_in, 0, t0)
            raise
        _record(ctx, seq, agent, n_in, len(items), t0)
    return items


def _record(ctx: AgentContext, seq: int, agent: Agent, n_in: int, n_out: int, t0: float) -> None:
    ms = int((time.perf_counter() - t0) * 1000)
    ctx.log("info", agent.name, f"{agent.status}: {agent.note}".strip(": "))
    if ctx.run_id is not None:
        ctx.store.add_agent_step(ctx.run_id, seq, agent.name, ctx.model, agent.status, n_in, n_out, agent.llm_calls,
                                 ms, agent.note)
