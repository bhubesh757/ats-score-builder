"""Routes of the Flow tab: plugins, flows and the custom plugin builder (FLOW-SPEC section 6, docs/job-radar/API.md)."""
from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, ValidationError

from ..routes import ApiError, rate_limit
from .api import JobRadarState, S, run_out
from .flows import MAX_FLOWS, Flow, FlowError, FlowLlm, FlowSchedule, PluginInstance, validate_instances
from .plugins import builtins, custom, registry
from .plugins.base import Plugin
from .plugins.custom.models import TEMPLATES, credential_issues, kind_of, network_issues, validate
from .plugins.custom.templates import template_list
from .plugins.schema import with_defaults
from .plugins.secrets import SecretsOff
from .plugins.testing import run_test

router = APIRouter()
LIMITED = [Depends(rate_limit)]


def _bad(message: str) -> ApiError:
    return ApiError("bad_request", message, 400)


def _missing(what: str) -> ApiError:
    return ApiError("not_found", f"{what} not found.", 404)


def _parse(model: type[BaseModel], body: Any) -> Any:
    """Validation errors as 400, naming the field and the rule but never echoing what was sent."""
    try:
        return model.model_validate(body)
    except ValidationError as e:
        parts = [f"{'.'.join(str(x) for x in err['loc']) or 'body'}: {err['msg']}" for err in e.errors()[:5]]
        raise _bad("; ".join(parts)) from None


def _slug(name: str, taken: set[str], prefix: str = "") -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:36] or "item"
    slug, n = prefix + base, 2
    while slug in taken:
        slug, n = f"{prefix}{base}-{n}", n + 1
    return slug


# ---------- plugins ----------

def plugin_info(st: JobRadarState, p: Plugin) -> dict:
    m = p.manifest
    saved = st.runner.secrets.names(m.id)
    return {
        **m.model_dump(include={"id", "name", "kind", "origin", "description", "version", "configSchema", "network",
                                "attribution", "experimental"}),
        "secrets": [{"name": s.name, "label": s.label, "required": s.required, "set": s.name in saved,
                     "fromEnv": bool(s.name in p.env and getattr(st.runner.app, p.env[s.name], ""))}
                    for s in m.secrets],
    }


class TestReq(BaseModel):
    config: dict = {}
    limit: int = Field(5, ge=1, le=20)
    send: bool = False


async def _test(st: JobRadarState, request: Request, plugin: Plugin, body: TestReq,
                secrets: dict[str, str] | None = None, cache: bool = True) -> dict:
    given, errors = await asyncio.to_thread(plugin.clean, body.config)
    if errors:
        raise _bad(f"config: {errors[0][0]}: {errors[0][1]}")
    return await run_test(st.runner, plugin, with_defaults(plugin.manifest.configSchema, given), limit=body.limit,
                          send=body.send, secrets=secrets, cache=cache,
                          transport=getattr(request.app.state, "jobradar_transport", None))


@router.get("/plugins")
async def list_plugins(st: JobRadarState = S):
    return {"items": [plugin_info(st, p) for p in registry(st.store).values()]}


class SecretsReq(BaseModel):
    secrets: dict[str, str | None]


@router.put("/plugins/{plugin_id}/secrets")
async def put_secrets(plugin_id: str, body: dict, st: JobRadarState = S):
    plugin = builtins().get(plugin_id)
    if plugin is None:
        raise _missing("Built-in plugin")
    changes = _parse(SecretsReq, body).secrets
    _declared(changes, {s.name for s in plugin.manifest.secrets})
    try:
        st.runner.secrets.save(plugin_id, changes)
    except SecretsOff as e:
        raise _bad(str(e)) from None
    return plugin_info(st, plugin)


def _declared(secrets: dict, names: set[str]) -> None:
    if set(secrets) - names:
        raise _bad("secrets: a name is not declared by this plugin")
    if any(v and len(v) > 4000 for v in secrets.values()):
        raise _bad("secrets: a value is too long")


@router.post("/plugins/{plugin_id}/test", dependencies=LIMITED)
async def test_plugin(plugin_id: str, body: dict, request: Request, st: JobRadarState = S):
    plugin = registry(st.store).get(plugin_id)
    if plugin is None:
        raise _missing("Plugin")
    return await _test(st, request, plugin, _parse(TestReq, body))


# ---------- flows ----------

class FlowReq(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    instances: list[PluginInstance]
    schedule: FlowSchedule
    llm: FlowLlm
    baseUpdatedAt: str | None = None  # the updatedAt the edit started from


class NewFlowReq(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    instances: list[PluginInstance] = [PluginInstance(instanceId="dedupe", pluginId="dedupe"),
                                       PluginInstance(instanceId="store", pluginId="store")]
    schedule: FlowSchedule = FlowSchedule()
    llm: FlowLlm = FlowLlm()


def _flow_or_404(st: JobRadarState, flow_id: str) -> Flow:
    flow = st.store.get_flow(flow_id)
    if flow is None:
        raise _missing("Flow")
    return flow


async def _save_flow(st: JobRadarState, flow: Flow, base: str | None = None) -> dict:
    if not flow.name.strip():
        raise _bad("name: is required")
    try:
        # Off the event loop: a custom plugin's configSchema pattern may run for seconds.
        instances = await asyncio.to_thread(validate_instances, flow.instances, registry(st.store))
    except FlowError as e:
        raise _bad(str(e)) from None
    # Checked here, with no await before the save, so two edits from the same version cannot both get through.
    if base is not None and base != _flow_or_404(st, flow.id).updatedAt:
        raise ApiError("conflict", "This flow changed elsewhere.", 409)
    saved = st.store.save_flow(flow.model_copy(update={"name": flow.name.strip(), "instances": instances}))
    st.scheduler.wake.set()
    return saved.model_dump()


@router.get("/flows")
async def list_flows(request: Request, st: JobRadarState = S):
    scheduling = request.app.state.settings.JOBRADAR_SCHEDULER
    items = []
    for flow in st.store.list_flows():
        nxt = st.scheduler.next_run_at(flow) if scheduling else None
        items.append({**flow.model_dump(), "lastRun": run_out(st.store.last_run(flow.id)),
                      "nextRunAt": nxt.isoformat() if nxt else None})
    return {"items": items}


@router.post("/flows", status_code=201)
async def create_flow(body: dict, st: JobRadarState = S):
    req = _parse(NewFlowReq, body)
    flows = st.store.list_flows()
    if len(flows) >= MAX_FLOWS:
        raise _bad(f"at most {MAX_FLOWS} flows")
    flow_id = _slug(req.name, {f.id for f in flows})
    return await _save_flow(st, Flow(id=flow_id, **dict(req)))


@router.get("/flows/{flow_id}")
async def get_flow(flow_id: str, st: JobRadarState = S):
    return _flow_or_404(st, flow_id).model_dump()


@router.put("/flows/{flow_id}")
async def put_flow(flow_id: str, body: dict, st: JobRadarState = S):
    flow = _flow_or_404(st, flow_id)
    changes = dict(_parse(FlowReq, body))
    base = changes.pop("baseUpdatedAt")
    return await _save_flow(st, flow.model_copy(update=changes), base)


@router.delete("/flows/{flow_id}")
async def delete_flow(flow_id: str, st: JobRadarState = S):
    _flow_or_404(st, flow_id)
    if flow_id == "default":
        raise ApiError("conflict", "The default flow cannot be deleted.", 409)
    active = st.store.active_run_id()
    if active is not None and (st.store.get_run(active) or {}).get("flow_id") == flow_id:
        raise ApiError("conflict", "This flow is running.", 409)
    st.store.delete_flow(flow_id)
    st.scheduler.wake.set()
    return {"ok": True}


@router.post("/flows/{flow_id}/run", status_code=202, dependencies=LIMITED)
async def run_flow(flow_id: str, st: JobRadarState = S):
    _flow_or_404(st, flow_id)
    if st.store.active_run_id() is not None:
        raise ApiError("conflict", "A run is already in progress.", 409)
    return {"runId": st.runner.start_background("manual", flow_id)}


# ---------- custom plugins ----------

class DefinitionReq(BaseModel):
    template: str
    definition: dict


class DraftTestReq(TestReq, DefinitionReq):
    secrets: dict[str, str] = {}
    id: str | None = None


class CreateReq(DefinitionReq):
    secrets: dict[str, str | None] = {}


class UpdateReq(BaseModel):
    definition: dict
    secrets: dict[str, str | None] = {}


class ImportReq(DefinitionReq):
    jobradarPlugin: int


def _checked(template_id: str, definition: dict):
    """(definition to store, parsed definition, spec), or a 400 naming the first problems."""
    if template_id not in TEMPLATES:
        raise _bad("template: unknown template")
    issues, defn, spec = validate(template_id, definition)
    if not issues:
        issues = credential_issues(defn.spec)
    if issues:
        raise _bad("; ".join(f"{p}: {m}" for p, m in issues[:5]))
    return defn.model_dump(), defn, spec


def _binding(definition: dict) -> tuple:
    """Where requests, and so secrets, may go, and what they carry. Saved secrets do not survive a change to any
    of this."""
    spec = definition["spec"]
    return (spec.get("url"), spec.get("query") or {}, sorted(definition.get("allowedHosts") or []),
            spec.get("method") or "GET", spec.get("headers") or {},
            # compared as JSON text, so that true and 1 differ
            json.dumps([spec.get("body"), spec.get("tool"), spec.get("arguments") or {}], sort_keys=True))


def custom_out(row: dict) -> dict:
    definition = row["definition"]
    return {"id": row["id"], "template": row["template"], "kind": row["kind"], "version": row["version"],
            "definition": definition,
            "secrets": [{"name": s["name"], "set": s["name"] in row["secrets_enc"]} for s in definition["secrets"]],
            "createdAt": row["created_at"], "updatedAt": row["updated_at"]}


def _row_or_404(st: JobRadarState, plugin_id: str) -> dict:
    row = st.store.get_custom_plugin(plugin_id)
    if row is None:
        raise _missing("Plugin")
    return row


def _create(st: JobRadarState, template_id: str, definition: dict, secrets: dict) -> dict:
    stored, defn, _ = _checked(template_id, definition)
    _declared(secrets, {s.name for s in defn.secrets})
    try:
        st.runner.secrets.seal(secrets)  # refuse before anything is written
    except SecretsOff as e:
        raise _bad(str(e)) from None
    plugin_id = _slug(defn.name, {r["id"] for r in st.store.list_custom_plugins()}, "custom.")
    st.store.save_custom_plugin(plugin_id, defn.name, kind_of(template_id, stored["spec"]), template_id, stored)
    st.runner.secrets.save(plugin_id, secrets)
    return custom_out(st.store.get_custom_plugin(plugin_id))


def _used_by(st: JobRadarState, plugin_id: str) -> list[str]:
    return [f.name for f in st.store.list_flows() if any(i.pluginId == plugin_id for i in f.instances)]


@router.get("/custom-plugins")
async def list_custom(st: JobRadarState = S):
    return {"items": [custom_out(r) for r in st.store.list_custom_plugins()]}


@router.get("/custom-plugins/templates")
async def templates(st: JobRadarState = S):
    return {"items": template_list()}


@router.post("/custom-plugins/validate")
async def validate_definition(body: dict, st: JobRadarState = S):
    req = _parse(DefinitionReq, body)
    if req.template not in TEMPLATES:
        raise _bad("template: unknown template")
    issues, defn, _ = validate(req.template, req.definition)
    if not issues:
        issues = credential_issues(defn.spec)
    app = st.runner.app
    found = {p for p, _ in issues}
    issues += [(p, m) for p, m in network_issues(req.definition, allow_private=app.JOBRADAR_ALLOW_PRIVATE_NETWORKS,
                                                 allow_http=app.JOBRADAR_ALLOW_HTTP) if p not in found]
    return {"ok": not issues, "issues": [{"path": p, "message": m} for p, m in issues]}


@router.post("/custom-plugins/test", dependencies=LIMITED)
async def test_draft(body: dict, request: Request, st: JobRadarState = S):
    req = _parse(DraftTestReq, body)
    stored, defn, spec = _checked(req.template, req.definition)
    _declared(req.secrets, {s.name for s in defn.secrets})
    secrets: dict[str, str] = {}
    row = st.store.get_custom_plugin(req.id) if req.id else None
    if row and row["template"] == req.template and _binding(row["definition"]) == _binding(stored):
        secrets = st.runner.secrets.values(req.id)
    secrets.update({k: v for k, v in req.secrets.items() if v})
    plugin = custom.make(row["id"] if row else "custom.draft", req.template, row["version"] if row else 1, defn, spec)
    return await _test(st, request, plugin, req, secrets, cache=False)


@router.post("/custom-plugins/import", status_code=201, dependencies=LIMITED)
async def import_plugin(body: dict, st: JobRadarState = S):
    req = _parse(ImportReq, body)
    if req.jobradarPlugin != 1:
        raise _bad("jobradarPlugin: this export version is not supported")
    return _create(st, req.template, req.definition, {})


@router.post("/custom-plugins", status_code=201)
async def create_custom(body: dict, st: JobRadarState = S):
    req = _parse(CreateReq, body)
    return _create(st, req.template, req.definition, req.secrets)


@router.get("/custom-plugins/{plugin_id}")
async def get_custom(plugin_id: str, st: JobRadarState = S):
    return custom_out(_row_or_404(st, plugin_id))


@router.put("/custom-plugins/{plugin_id}")
async def update_custom(plugin_id: str, body: dict, st: JobRadarState = S):
    row = _row_or_404(st, plugin_id)
    req = _parse(UpdateReq, body)
    template_id = row["template"]
    stored, defn, _ = _checked(template_id, req.definition)
    declared = {s.name for s in defn.secrets}
    # A null may remove a secret that the new definition no longer declares.
    _declared({k: v for k, v in req.secrets.items() if v is not None}, declared)
    kind = kind_of(template_id, stored["spec"])
    used = _used_by(st, plugin_id)
    if kind != row["kind"] and used:
        raise ApiError("conflict", f"The mode cannot change while these flows use the plugin: {', '.join(used)}.", 409)
    try:
        st.runner.secrets.seal(req.secrets)
    except SecretsOff as e:
        raise _bad(str(e)) from None
    moved = _binding(row["definition"]) != _binding(stored)
    st.store.save_custom_plugin(plugin_id, defn.name, kind, template_id, stored)
    dropped = {name: None for name in row["secrets_enc"] if name not in declared}
    st.runner.secrets.save(plugin_id, {**req.secrets, **dropped}, clear=moved)
    return custom_out(st.store.get_custom_plugin(plugin_id))


@router.post("/custom-plugins/{plugin_id}/test", dependencies=LIMITED)
async def test_custom(plugin_id: str, body: dict, request: Request, st: JobRadarState = S):
    plugin = custom.build(_row_or_404(st, plugin_id))
    if plugin is None:
        raise _bad("this plugin's definition is no longer valid; edit and save it")
    return await _test(st, request, plugin, _parse(TestReq, body))


@router.get("/custom-plugins/{plugin_id}/export")
async def export_custom(plugin_id: str, st: JobRadarState = S):
    row = _row_or_404(st, plugin_id)
    return {"jobradarPlugin": 1, "template": row["template"], "definition": row["definition"]}


@router.delete("/custom-plugins/{plugin_id}")
async def delete_custom(plugin_id: str, st: JobRadarState = S):
    _row_or_404(st, plugin_id)
    used = _used_by(st, plugin_id)
    if used:
        raise ApiError("conflict", f"Remove the plugin from these flows first: {', '.join(used)}.", 409)
    st.store.delete_custom_plugin(plugin_id)
    return {"ok": True}
