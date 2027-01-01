"""Built-in steps: thin adapters over the existing agents and rule checks (FLOW-SPEC 3)."""
from __future__ import annotations

import re
import time

from ...models import Candidate, Filters, Thresholds
from ...pipeline.agents import Agent, DedupeAgent, RequirementsAgent, ScoreAgent, TriageAgent, in_batches
from ...pipeline.filters import check_age, check_allow, check_block, check_experience, check_location, check_role, run_checks
from ..base import Manifest, Plugin, PluginContext
from .sources import boolean, integer, schema, strings

NEUTRAL = Filters(roles=[], locations=[], companiesAllow=[], companiesBlock=[], blockWords=[], skills=[],
                  maxAgeDays=60, maxMinExperience=40, stretchExperience=40)
TODAY = Filters()  # the schema defaults


def rejected(items: list[Candidate]) -> int:
    return sum(1 for c in items if c.decision == "rejected")


class Step(Plugin):
    def __init__(self, id: str, name: str, description: str, config: dict):
        self.manifest = Manifest(id=id, name=name, kind="step", description=description, configSchema=config)

    async def run_agent(self, ctx: PluginContext, agent: Agent, items: list[Candidate]) -> list[Candidate]:
        assert ctx.agent is not None
        t0, before = time.perf_counter(), ctx.agent.llm_calls
        out = await agent.run(ctx.agent, items)
        ctx.llm_calls += ctx.agent.llm_calls - before
        ctx.note = agent.note
        ctx.records.append((agent.name, agent.status, len(items), len(out), agent.llm_calls,
                            int((time.perf_counter() - t0) * 1000), agent.note))
        return out


class Dedupe(Step):
    def __init__(self):
        super().__init__("dedupe", "Dedupe", "Merge the same job from several sources.", schema())

    async def apply(self, config, ctx, items):
        return await self.run_agent(ctx, DedupeAgent(), items)


class CheckStep(Step):
    """A rule filter: runs only its own checks and appends review flags."""

    filter_step = True
    checks: tuple = ()

    def filters(self, config: dict) -> dict:
        return {k: config[k] for k in config if k in Filters.model_fields}

    def check_one(self, config: dict, c: Candidate, now) -> None:
        run_checks(c, Filters(**{**NEUTRAL.model_dump(), **self.filters(config)}), now, self.checks)

    async def apply(self, config, ctx, items):
        t0, before = time.perf_counter(), rejected(items)
        await in_batches(lambda c: self.check_one(config, c, ctx.now), [c for c in items if c.decision != "rejected"])
        ctx.note = f"{rejected(items) - before} rejected by rules"
        ctx.records.append(("filter", "ok", len(items), len(items), 0, int((time.perf_counter() - t0) * 1000), ctx.note))
        return items


class KeywordFilter(CheckStep):
    checks = (check_block, check_age, check_role, check_experience, check_allow)

    def __init__(self):
        super().__init__("keyword_filter", "Keyword filter", "Reject by company, words, age, role and experience.",
                         schema(roles=strings("Roles", TODAY.roles), companiesBlock=strings("Blocked companies",
                                                                                           TODAY.companiesBlock),
                                companiesAllow=strings("Only these companies"), blockWords=strings("Blocked words",
                                                                                                  TODAY.blockWords),
                                maxAgeDays=integer("Posted within days", TODAY.maxAgeDays, 1, 60),
                                maxMinExperience={"type": "number", "title": "Most years asked", "minimum": 0,
                                                  "maximum": 40, "default": TODAY.maxMinExperience},
                                stretchExperience={"type": "number", "title": "Stretch years", "minimum": 0,
                                                   "maximum": 40, "default": TODAY.stretchExperience}))


class LocationFilter(CheckStep):
    checks = (check_location,)

    def __init__(self):
        super().__init__("location_filter", "Location filter", "Keep jobs in your locations.",
                         schema(locations=strings("Locations", TODAY.locations), remoteOnly=boolean("Remote only")))

    def check_one(self, config: dict, c: Candidate, now) -> None:
        super().check_one(config, c, now)
        if config.get("remoteOnly") and c.decision != "rejected" and "remote" not in c.location.lower():
            c.decision, c.reject_reason = "rejected", "not a remote job"


# ---------- salary ----------

CURRENCIES = (("INR", r"₹|\bINR\b|\bRs\.?(?=[\s\d])|\bLPA\b|\blakhs?\b"), ("USD", r"\$|\bUSD\b"),
              ("EUR", r"€|\bEUR\b"), ("GBP", r"£|\bGBP\b"))
AMOUNT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(k\b|lpa\b|lakhs?\b|l\b|cr\b|crores?\b)?", re.I)
UNITS = {"k": 1e3, "l": 1e5, "lpa": 1e5, "lakh": 1e5, "lakhs": 1e5, "cr": 1e7, "crore": 1e7, "crores": 1e7}


def annual_salary(text: str) -> tuple[float, str] | None:
    """(upper bound per year, currency). The currency is "" when the text names none; None when there is no number."""
    text = (text or "")[:300]
    currency = next((c for c, pattern in CURRENCIES if re.search(pattern, text, re.I)), "")
    found = [(float(n.replace(",", "")), UNITS.get(unit.lower(), 0)) for n, unit in AMOUNT.findall(text)]
    if not found:
        return None
    # "12 - 18 LPA": the unit written after the range applies to both ends.
    unit = max((u for _, u in found), default=0)
    upper = max(n * (u or (unit if n < 1000 else 0) or 1) for n, u in found)
    if re.search(r"(?:/|per|a)\s*month|monthly", text, re.I):
        upper *= 12
    elif re.search(r"(?:/|per|an)\s*hour|hourly", text, re.I):
        upper *= 2080
    return (upper, currency) if upper > 0 else None


class SalaryFilter(Step):
    filter_step = True

    def __init__(self):
        super().__init__("salary_filter", "Salary filter", "Reject jobs that pay less than your minimum.", schema(
            currency={"type": "string", "title": "Currency", "enum": ["INR", "USD", "EUR", "GBP"], "default": "INR"},
            minAnnual={"type": "number", "title": "Minimum per year", "minimum": 0, "default": 0},
            rejectUnknown=boolean("Reject when the salary is unknown")))

    async def apply(self, config, ctx, items):
        t0, before = time.perf_counter(), rejected(items)

        def check(c: Candidate) -> None:
            found = annual_salary(c.salary)
            if found is None or found[1] != config["currency"]:  # no conversion between currencies
                if config["rejectUnknown"]:
                    c.decision, c.reject_reason = "rejected", "salary unknown"
                else:
                    c.review_flags.append("salary unknown")
            elif found[0] < config["minAnnual"]:
                c.decision = "rejected"
                c.reject_reason = f"pays up to {config['currency']} {found[0]:,.0f} a year (your minimum is higher)"

        await in_batches(check, [c for c in items if c.decision != "rejected"])
        ctx.note = f"{rejected(items) - before} rejected by salary"
        ctx.records.append(("filter", "ok", len(items), len(items), 0, int((time.perf_counter() - t0) * 1000), ctx.note))
        return items


class ResumeMatch(Step):
    def __init__(self):
        super().__init__("resume_match", "Resume match", "Extract each job's requirements and score it against your "
                         "skills.", schema(skills=strings("Your skills", TODAY.skills),
                                           matchThreshold=integer("Match score", TODAY.thresholds.match, 0, 100),
                                           reviewThreshold=integer("Review score", TODAY.thresholds.review, 0, 100),
                                           useAi=boolean("Use your model to read requirements", True)))

    def check(self, config):
        if config["reviewThreshold"] > config["matchThreshold"]:
            return "reviewThreshold", "must not be above the match score"
        return None

    def filters(self, config: dict) -> dict:
        return {"skills": config["skills"],
                "thresholds": Thresholds(match=config["matchThreshold"], review=config["reviewThreshold"])}

    async def apply(self, config, ctx, items):
        assert ctx.agent is not None
        llm = ctx.agent.llm
        if not config["useAi"]:
            ctx.agent.llm = None
        try:
            items = await self.run_agent(ctx, RequirementsAgent(), items)
        finally:
            ctx.agent.llm = llm
        return await self.run_agent(ctx, ScoreAgent(), items)


class AiTriage(Step):
    def __init__(self):
        super().__init__("ai_triage", "AI triage", "Your model gives a second opinion on jobs left for review.",
                         schema())

    async def apply(self, config, ctx, items):
        assert ctx.agent is not None
        ctx.agent.settings.llm.triageReview = True
        return await self.run_agent(ctx, TriageAgent(), items)


STEPS = [Dedupe(), KeywordFilter(), LocationFilter(), SalaryFilter(), ResumeMatch(), AiTriage()]
