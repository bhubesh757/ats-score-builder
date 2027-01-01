"""A step that rejects, keeps, flags or tags jobs by a condition (FLOW-SPEC 4.4)."""
from __future__ import annotations

import asyncio
import operator
from datetime import datetime
from typing import Any

from ....text import first_keyword
from ...models import Candidate
from ...pipeline.agents import in_batches
from ...pipeline.filters import location_ok
from .. import template
from ..base import PluginContext
from ..builtin.steps import annual_salary
from .common import CustomPlugin, add_tag
from .regex import search_all

COMPARE = {"gt": operator.gt, "gte": operator.ge, "lt": operator.lt, "lte": operator.le, "eq": operator.eq}
TEXT = {"title": "title", "company": "company", "location": "location", "jdText": "jd_text", "salary": "salary"}


def _values(value: Any, config: dict) -> list[str]:
    """A list from a condition value; a whole {{config.x}} that is a list expands."""
    out: list[str] = []
    for v in value if isinstance(value, list) else [value]:
        rendered = template.render_json(v, {"config": config})
        out += [str(x) for x in rendered] if isinstance(rendered, list) else [str(rendered)]
    return [x for x in out if x.strip()]


def _number(field: str, c: Candidate, now: datetime) -> float | None:
    if field == "score":
        return c.score if c.breakdown else None  # not scored yet
    if field == "minExperience":
        return c.min_experience
    if field == "ageDays":
        return (now - c.posted_at).total_seconds() / 86400 if c.posted_at else None
    found = annual_salary(c.salary)
    return found[0] if found else None


def _leaves(node: dict):
    for key in ("all", "any"):
        if key in node:
            for child in node[key]:
                yield from _leaves(child)
            return
    if "not" in node:
        yield from _leaves(node["not"])
        return
    yield node


def evaluate(node: dict, c: Candidate, config: dict, now: datetime, found: dict, missing: list) -> bool:
    if "all" in node:
        return all([evaluate(n, c, config, now, found, missing) for n in node["all"]])
    if "any" in node:
        return any([evaluate(n, c, config, now, found, missing) for n in node["any"]])
    if "not" in node:
        return not evaluate(node["not"], c, config, now, found, missing)
    field, op = node["field"], node["op"]
    if op == "isRemote":
        return "remote" in c.location.lower()
    if op == "inLocations":
        places = _values(node["value"], config)
        return bool(places) and location_ok(c.location, places) is True
    if op in COMPARE:
        number = _number(field, c, now)
        if number is None:
            missing.append(field)
            return False
        return COMPARE[op](number, node["value"])
    text = getattr(c, TEXT[field])
    wanted = _values(node["value"], config)
    if op == "regex":
        return any(found[(p, text)] for p in wanted)
    hit = first_keyword(text, wanted) is not None
    return hit if op == "contains" else bool(wanted) and not hit


class RuleStep(CustomPlugin):
    filter_step = True

    async def apply(self, config: dict, ctx: PluginContext, items: list[Candidate]) -> list[Candidate]:
        spec = self.spec
        alive = [c for c in items if c.decision != "rejected"]
        patterns: dict[str, set[str]] = {}
        for leaf in _leaves(spec.when):
            if leaf["op"] == "regex":
                for pattern in _values(leaf["value"], config):
                    patterns.setdefault(pattern, set()).update(getattr(c, TEXT[leaf["field"]]) for c in alive)
        found: dict[tuple[str, str], bool] = {}
        for pattern, texts in patterns.items():  # one child process per pattern
            ordered = list(texts)
            results = await asyncio.to_thread(search_all, pattern, ordered)
            found.update({(pattern, t): r for t, r in zip(ordered, results, strict=True)})
        hits = 0

        def judge(c: Candidate) -> None:
            nonlocal hits
            missing: list[str] = []
            matched = evaluate(spec.when, c, config, ctx.now, found, missing)
            if missing:
                c.review_flags.append(f"{spec.label}: not checkable")
            if spec.action in ("reject", "keep"):
                if matched == (spec.action == "reject"):
                    c.decision, c.reject_reason, hits = "rejected", f"rule: {spec.label}", hits + 1
            elif matched:
                hits += 1
                if spec.action == "flag":
                    c.review_flags.append(spec.label)
                else:
                    add_tag(c, spec.label)
            if c.decision == "match" and (missing or (matched and spec.action == "flag")):
                c.decision = "review"

        await in_batches(judge, alive)
        verb = {"reject": "rejected", "keep": "rejected", "flag": "flagged", "tag": "tagged"}[spec.action]
        ctx.note = f"{hits} {verb}"
        ctx.records.append(("filter", "ok", len(items), len(items), 0, 0, f"{spec.label}: {ctx.note}"))
        return items
