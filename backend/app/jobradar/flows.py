"""Flows: ordered plugin instances (sources, then steps, then outputs) with their own schedule.

The "default" flow is the single source of truth for the older /settings API: its d-* instances are read as
JobRadarSettings and patched when settings are saved (FLOW-SPEC 5.2).
"""
from __future__ import annotations

import re

from pydantic import BaseModel, Field

from .models import Filters, JobRadarSettings, LlmSettings, Schedule
from .plugins import builtins
from .plugins.base import Plugin
from .plugins.builtin.steps import NEUTRAL
from .plugins.schema import with_defaults

MAX_FLOWS, MAX_INSTANCES = 20, 30
INSTANCE_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
KINDS = ("source", "step", "output")
DEFAULT_PLUGINS = {
    "d-samples": "samples", "d-greenhouse": "greenhouse", "d-lever": "lever", "d-ashby": "ashby",
    "d-adzuna": "adzuna", "d-gmail": "email_alerts", "d-dedupe": "dedupe", "d-keyword": "keyword_filter",
    "d-location": "location_filter", "d-resume": "resume_match", "d-triage": "ai_triage", "d-store": "store",
}
BOARDS = ("greenhouse", "lever", "ashby")
KEYWORD_KEYS = ("roles", "companiesBlock", "companiesAllow", "blockWords", "maxAgeDays", "maxMinExperience",
                "stretchExperience")


class PluginInstance(BaseModel):
    instanceId: str
    pluginId: str
    enabled: bool = True
    config: dict = {}


class FlowSchedule(Schedule):
    enabled: bool = False


class FlowLlm(BaseModel):
    maxCallsPerRun: int = Field(40, ge=0, le=500)


class Flow(BaseModel):
    id: str
    name: str
    isDefault: bool = False
    instances: list[PluginInstance] = []
    schedule: FlowSchedule = FlowSchedule()
    llm: FlowLlm = FlowLlm()
    createdAt: str = ""
    updatedAt: str = ""


class FlowError(ValueError):
    pass


def validate_instances(instances: list[PluginInstance], plugins: dict[str, Plugin]) -> list[PluginInstance]:
    """Checks a flow before it is saved; returns it with unknown config keys dropped.

    Messages have the form "instance <instanceId>: <field>: <rule>" so the page can show them on the field.
    """
    if len(instances) > MAX_INSTANCES:
        raise FlowError(f"a flow holds at most {MAX_INSTANCES} plugins")
    seen: set[str] = set()
    rank, stored = 0, False
    out = []
    for i in instances:
        def fail(field: str, rule: str, iid: str = i.instanceId):
            raise FlowError(f"instance {iid}: {field}: {rule}")

        if not INSTANCE_ID.match(i.instanceId):
            raise FlowError("instanceId must be 1-40 letters, digits, - or _")
        if i.instanceId in seen:
            fail("instanceId", "is used twice")
        seen.add(i.instanceId)
        plugin = plugins.get(i.pluginId)
        if plugin is None:
            fail("pluginId", "unknown plugin")
        kind = KINDS.index(plugin.manifest.kind)
        if kind < rank:
            fail("pluginId", "sources come first, then steps, then outputs")
        rank = kind
        config, errors = plugin.clean(i.config)
        if errors:
            fail(*errors[0])
        if i.enabled and i.pluginId == "tailor" and not stored:
            fail("pluginId", "needs the Store output earlier in the flow")
        stored = stored or (i.enabled and i.pluginId == "store")
        out.append(i.model_copy(update={"config": config}))
    return out


# ---------- the default flow and the older settings ----------

def _step_configs(s: JobRadarSettings) -> dict[str, dict]:
    f = s.filters
    return {
        "d-keyword": {k: getattr(f, k) for k in KEYWORD_KEYS},
        "d-location": {"locations": f.locations},
        "d-resume": {"skills": f.skills, "matchThreshold": f.thresholds.match, "reviewThreshold": f.thresholds.review},
    }


def default_flow(s: JobRadarSettings) -> Flow:
    src = s.sources
    steps = _step_configs(s)
    specs: dict[str, tuple[bool, dict]] = {
        "d-samples": (src.samples.enabled, {}),
        **{f"d-{b}": (bool(getattr(src, b)), {"companies": getattr(src, b)}) for b in BOARDS},
        "d-adzuna": (src.adzuna.enabled, src.adzuna.model_dump(exclude={"enabled"})),
        "d-gmail": (src.gmail.enabled, {"providers": ["linkedin", "naukri", "indeed", "foundit"], "query": src.gmail.query}),
        "d-dedupe": (True, {}),
        "d-keyword": (True, steps["d-keyword"]),
        "d-location": (True, {**steps["d-location"], "remoteOnly": False}),
        "d-resume": (True, {**steps["d-resume"], "useAi": True}),
        "d-triage": (s.llm.triageReview, {}),
        "d-store": (True, {}),
    }
    return Flow(
        id="default", name="Default", isDefault=True,
        instances=[PluginInstance(instanceId=i, pluginId=DEFAULT_PLUGINS[i], enabled=on, config=cfg)
                   for i, (on, cfg) in specs.items()],
        schedule=FlowSchedule(enabled=True, hours=s.schedule.hours, timezone=s.schedule.timezone),
        llm=FlowLlm(maxCallsPerRun=s.llm.maxCallsPerRun),
    )


def merged_filters(instances: list[PluginInstance], plugins: dict[str, Plugin]) -> Filters:
    """All enabled steps' filter settings on a neutral base. Invalid steps are left out (they fail on their own)."""
    values = NEUTRAL.model_dump()
    for i in instances:
        plugin = plugins.get(i.pluginId)
        if i.enabled and plugin is not None and plugin.manifest.kind == "step" and not plugin.clean(i.config)[1]:
            values.update(plugin.filters(with_defaults(plugin.manifest.configSchema, i.config)))
    return Filters.model_validate(values)


def settings_from_flow(flow: Flow) -> JobRadarSettings:
    plugins = builtins()
    by_id = {i.instanceId: i for i in flow.instances if i.pluginId == DEFAULT_PLUGINS.get(i.instanceId)}

    def config(iid: str) -> dict:
        i = by_id.get(iid)
        return with_defaults(plugins[i.pluginId].manifest.configSchema, i.config) if i else {}

    def on(iid: str) -> bool:
        return iid in by_id and by_id[iid].enabled

    values = NEUTRAL.model_dump()
    for iid in ("d-keyword", "d-location", "d-resume"):
        if iid in by_id:
            values.update(plugins[DEFAULT_PLUGINS[iid]].filters(config(iid)))
    sources: dict = {"samples": {"enabled": on("d-samples")},
                     **{b: config(f"d-{b}").get("companies", []) if on(f"d-{b}") else [] for b in BOARDS},
                     "adzuna": {**config("d-adzuna"), "enabled": on("d-adzuna")}}
    gmail = {"enabled": on("d-gmail")}
    if config("d-gmail").get("query"):
        gmail["query"] = config("d-gmail")["query"]
    sources["gmail"] = gmail
    return JobRadarSettings.model_validate({
        "filters": values, "sources": sources,
        "schedule": {"hours": flow.schedule.hours, "timezone": flow.schedule.timezone},
        "llm": LlmSettings(maxCallsPerRun=flow.llm.maxCallsPerRun, triageReview=on("d-triage")).model_dump(),
    })


def patch_flow(flow: Flow, s: JobRadarSettings) -> Flow:
    """Writes saved settings into the d-* instances. Other instances are never touched."""
    instances = list(flow.instances)
    order = list(DEFAULT_PLUGINS)

    def position(i: PluginInstance) -> tuple[int, int]:
        kind = builtins().get(i.pluginId)
        return (KINDS.index(kind.manifest.kind) if kind else 1,
                order.index(i.instanceId) if i.instanceId in order else -1)  # your own instances keep their place

    def put(iid: str, enabled: bool | None, config: dict | None, needed: bool = True) -> None:
        for n, i in enumerate(instances):
            if i.instanceId == iid:
                update: dict = {}
                if enabled is not None:
                    update["enabled"] = enabled
                if config is not None:
                    update["config"] = {**i.config, **config}
                instances[n] = i.model_copy(update=update)
                return
        if needed:
            new = PluginInstance(instanceId=iid, pluginId=DEFAULT_PLUGINS[iid], enabled=enabled is not False,
                                 config=config or {})
            at = next((n for n, i in enumerate(instances) if position(i) > position(new)), len(instances))
            instances.insert(at, new)

    src = s.sources
    put("d-samples", src.samples.enabled, None, needed=src.samples.enabled)
    for board in BOARDS:
        slugs = getattr(src, board)
        if slugs:
            put(f"d-{board}", True, {"companies": slugs})
        else:
            put(f"d-{board}", False, None, needed=False)
    put("d-adzuna", src.adzuna.enabled, src.adzuna.model_dump(exclude={"enabled"}), needed=src.adzuna.enabled)
    put("d-gmail", src.gmail.enabled, {"query": src.gmail.query}, needed=src.gmail.enabled)
    neutral = _step_configs(JobRadarSettings(filters=NEUTRAL))
    for iid, config in _step_configs(s).items():
        put(iid, None, config, needed=config != neutral[iid])
    put("d-triage", s.llm.triageReview, None, needed=s.llm.triageReview)
    return flow.model_copy(update={
        "instances": instances,
        "schedule": FlowSchedule(enabled=flow.schedule.enabled, hours=s.schedule.hours, timezone=s.schedule.timezone),
        "llm": FlowLlm(maxCallsPerRun=s.llm.maxCallsPerRun),
    })
