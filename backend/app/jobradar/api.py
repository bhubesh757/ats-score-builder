"""Job Radar HTTP API (/api/jobradar). Contract: docs/job-radar/API.md."""
from __future__ import annotations

import asyncio
import hmac
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..config import Settings
from ..routes import ApiError, rate_limit
from ..service import structure_resume
from .applyforge import ApplyForgeClient, ApplyForgeError
from .insights import alerts, check_links, digest, mark_digest_sent, preview, rescore_all, skill_gaps, source_health
from .models import TRANSITIONS, Filters, JobRadarSettings, JobStatus
from .paste import PasteError, fetch_pasted
from .plugins import registry
from .pipeline.agents import (
    AgentContext, FilterAgent, NormaliseAgent, RequirementsAgent, ScoreAgent, StoreAgent, run_workflow,
)
from .runner import Runner, secrets_from
from .scheduler import Scheduler
from .sources.base import SourceContext
from .store import LockBusy, Store

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
DEFAULT_PORTS = {"http": 80, "https": 443}


def _origin(url: str) -> tuple[str, str, int | None] | None:
    try:
        parts = urlsplit(url)
        return parts.scheme, parts.hostname or "", parts.port or DEFAULT_PORTS.get(parts.scheme)
    except ValueError:
        return None


def same_site_only(request: Request) -> None:
    """A page on another site can send a simple POST without asking first (CORS only hides the answer), so a
    change is refused when the browser names a foreign Origin. No Origin header (curl, scripts) is allowed."""
    origin = request.headers.get("origin")
    if request.method not in UNSAFE_METHODS or origin is None:
        return
    allowed = request.app.state.settings.CORS_ORIGINS
    if "*" in allowed or origin in (o.rstrip("/") for o in allowed):
        return
    # The app's own pages: a TLS proxy (tailscale serve) talks plain HTTP to us and names the scheme it was asked with.
    scheme = request.headers.get("x-forwarded-proto", "").split(",")[0].strip() or request.url.scheme
    own = _origin(f"{scheme}://{request.headers.get('host', '')}")
    if own is None or _origin(origin) != own:
        raise ApiError("auth", "This request came from another website and was refused.", 403)


router = APIRouter(prefix="/api/jobradar", dependencies=[Depends(same_site_only)])


class JobRadarState:
    def __init__(self, store: Store, runner: Runner, scheduler: Scheduler):
        self.store, self.runner, self.scheduler = store, runner, scheduler


def _state(request: Request) -> JobRadarState:
    st = getattr(request.app.state, "jobradar", None)
    s: Settings = request.app.state.settings
    if st is None or not s.JOBRADAR_ENABLED:
        raise ApiError("not_found", "Job Radar is turned off on this server (set JOBRADAR_ENABLED=true).", 404)
    if s.JOBRADAR_TOKEN:
        got = request.headers.get("authorization", "")
        if not hmac.compare_digest(got.encode(), f"Bearer {s.JOBRADAR_TOKEN}".encode()):
            raise ApiError("auth", "Job Radar needs its access token.", 401)
    return st


S = Depends(_state)


# ---------- serialisers ----------

def run_out(r: dict | None) -> dict | None:
    if not r:
        return None
    from .store import parse_dt
    start, end = parse_dt(r["started_at"]), parse_dt(r["finished_at"])
    return {"id": r["id"], "trigger": r["trigger"], "status": r["status"], "startedAt": r["started_at"],
            "finishedAt": r["finished_at"], "durationMs": int((end - start).total_seconds() * 1000) if start and end else None,
            "fetched": r["fetched"], "newJobs": r["new_jobs"], "matched": r["matched"], "error": r["error"] or "",
            "flowId": r["flow_id"] or "default"}


def job_summary(j: dict) -> dict:
    req = j["requirements"] or {}
    return {
        "id": j["id"], "company": j["company"] or "", "title": j["title"] or "", "location": j["location"] or "",
        "postedAt": j["posted_at"], "score": j["score"], "decision": j["decision"], "rejectReason": j["reject_reason"] or "",
        "reason": j["reason"] or "", "status": j["status"], "sources": list(dict.fromkeys(x["source"] for x in j["links"])),
        "links": j["links"], "matchedSkills": j["matched"] or [], "missingSkills": j["missing"] or [],
        "minExperience": j["min_experience"] if j["min_experience"] is not None else req.get("minExperience"),
        "salary": j["salary"] or "", "closed": j["closed"], "applyforgeJobId": j["applyforge_job_id"],
        "firstSeenAt": j["first_seen_at"], "lastSeenAt": j["last_seen_at"],
    }


def job_detail(store: Store, j: dict) -> dict:
    req = j["requirements"] or {}
    out = job_summary(j)
    out.update({
        "jdText": j["jd_text"] or "",
        "requirements": {"mustHave": req.get("mustHave", []), "niceToHave": req.get("niceToHave", []),
                         "matched": j["matched"] or [], "gaps": j["missing"] or [],
                         "minExperience": out["minExperience"]},
        "breakdown": {k: (j["breakdown"] or {}).get(k, 0) for k in ("skills", "experience", "title", "domain", "company")},
        "events": [{"from": e["from_status"] or "", "to": e["to_status"], "at": e["at"]} for e in store.events(j["id"])],
    })
    return out


async def status_out(st: JobRadarState, request: Request) -> dict:
    s: Settings = request.app.state.settings
    store, sch = st.store, st.scheduler
    sched = store.get_settings().schedule
    last_ok = store.last_success_at()
    nxt = sch.next_run_at() if s.JOBRADAR_SCHEDULER else None
    _, model = await st.runner.llm()
    return {
        "enabled": True, "paused": store.paused(), "schedulerRunning": sch.running,
        "schedule": {"hours": sched.hours, "timezone": sched.timezone},
        "lastRun": run_out(store.last_run()), "lastSuccessAt": last_ok.isoformat() if last_ok else None,
        "nextRunAt": nxt.isoformat() if nxt else None, "activeRunId": store.active_run_id(),
        "alerts": alerts(store, sch.now(), s.JOBRADAR_SCHEDULER), "totals": store.run_totals(),
        "llm": {"provider": st.runner.llm_provider, "model": model},
    }


# ---------- status / runs ----------

@router.get("/status")
async def get_status(request: Request, st: JobRadarState = S):
    return await status_out(st, request)


class PauseReq(BaseModel):
    paused: bool


@router.post("/pause")
async def pause(body: PauseReq, request: Request, st: JobRadarState = S):
    st.store.set_paused(body.paused)
    st.scheduler.wake.set()
    return await status_out(st, request)


@router.get("/runs")
async def list_runs(page: int = Query(1, ge=1), pageSize: int = Query(20, ge=1, le=100),
                    flowId: str | None = Query(None, max_length=80), st: JobRadarState = S):
    rows, total = st.store.list_runs(page, pageSize, flowId)
    return {"items": [run_out(r) for r in rows], "total": total, "totals": st.store.run_totals()}


@router.get("/runs/{run_id}")
async def get_run(run_id: int, st: JobRadarState = S):
    r = st.store.get_run(run_id)
    if not r:
        raise ApiError("not_found", "Run not found.", 404)
    out = run_out(r)
    out["sources"] = [{"source": x["source"], "status": x["status"], "fetched": x["fetched"], "durationMs": x["duration_ms"],
                       "errorCode": x["error_code"], "errorText": x["error_text"]} for x in st.store.run_sources(run_id)]
    out["logs"] = [{"at": x["at"], "level": x["level"], "stage": x["stage"], "source": x["source"] or "",
                    "message": x["message"]} for x in st.store.logs(run_id)]
    out["agents"] = [{"agent": x["agent"], "model": x["model"], "status": x["status"], "itemsIn": x["items_in"],
                      "itemsOut": x["items_out"], "llmCalls": x["llm_calls"], "durationMs": x["duration_ms"],
                      "note": x["note"]} for x in st.store.agent_steps(run_id)]
    plugins = registry(st.store)
    out["steps"] = [{
        "seq": x["seq"], "instanceId": x["instance_id"], "pluginId": x["plugin_id"],
        "name": plugins[x["plugin_id"]].manifest.name if x["plugin_id"] in plugins else x["plugin_id"],
        "kind": x["kind"], "status": x["status"], "itemsIn": x["items_in"], "itemsOut": x["items_out"],
        "llmCalls": x["llm_calls"], "durationMs": x["duration_ms"], "errorCode": x["error_code"],
        "errorText": x["error_text"], "note": x["note"]} for x in st.store.run_steps(run_id)]
    return out


@router.post("/runs", status_code=202, dependencies=[Depends(rate_limit)])
async def run_now(st: JobRadarState = S):
    if st.store.active_run_id() is not None:
        raise ApiError("conflict", "A run is already in progress.", 409)
    try:
        run_id = st.runner.start_background("manual")
    except LockBusy:
        raise ApiError("conflict", "A run is already in progress.", 409) from None
    return {"runId": run_id}


# ---------- jobs ----------

@router.get("/jobs")
async def list_jobs(
    status: JobStatus | None = None, decision: str | None = Query(None, pattern="^(match|review|rejected)$"),
    minScore: int | None = Query(None, ge=0, le=100), source: str | None = Query(None, max_length=50),
    q: str | None = Query(None, max_length=100), excludeSource: str | None = Query(None, max_length=50),
    page: int = Query(1, ge=1), pageSize: int = Query(50, ge=1, le=200),
    st: JobRadarState = S,
):
    rows, total = st.store.list_jobs(status=status, decision=decision, min_score=minScore, source=source, q=q,
                                     exclude_source=excludeSource, page=page, page_size=pageSize)
    return {"items": [job_summary(j) for j in rows], "total": total, "page": page, "pageSize": pageSize}


def _job_or_404(store: Store, job_id: str) -> dict:
    j = store.get_job(job_id)
    if not j:
        raise ApiError("not_found", "Job not found.", 404)
    return j


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, st: JobRadarState = S):
    return job_detail(st.store, _job_or_404(st.store, job_id))


class StatusReq(BaseModel):
    status: JobStatus


@router.patch("/jobs/{job_id}")
async def set_status(job_id: str, body: StatusReq, st: JobRadarState = S):
    j = _job_or_404(st.store, job_id)
    if body.status != j["status"]:
        if body.status not in TRANSITIONS.get(j["status"], set()):
            raise ApiError("conflict", f"A job can't move from {j['status']} to {body.status}.", 409)
        st.store.set_status(job_id, body.status)
    return job_detail(st.store, _job_or_404(st.store, job_id))


@router.post("/jobs/{job_id}/applyforge")
async def send_applyforge(job_id: str, request: Request, st: JobRadarState = S):
    j = _job_or_404(st.store, job_id)
    if j["applyforge_job_id"]:
        return {"ok": True, "applyforgeJobId": j["applyforge_job_id"], "alreadySent": True}
    if j["status"] not in ("shortlisted", "sent_to_applyforge"):
        raise ApiError("conflict", "Shortlist the job before sending it to ApplyForge.", 409)
    client = ApplyForgeClient.from_settings(request.app.state.settings,
                                            getattr(request.app.state, "applyforge_transport", None))
    try:
        af_id = await client.send(j)
    except ApplyForgeError as e:
        kind = {"not_configured": "bad_request"}.get(e.kind, e.kind if e.kind in ("auth", "network") else "server")
        raise ApiError(kind, e.message, 400 if e.kind == "not_configured" else 502) from None
    st.store.set_job_fields(job_id, applyforge_job_id=af_id)
    if j["status"] == "shortlisted":
        st.store.set_status(job_id, "sent_to_applyforge")
    return {"ok": True, "applyforgeJobId": af_id, "alreadySent": False}


class PasteReq(BaseModel):
    url: str = Field(min_length=8, max_length=2000)
    text: str = Field("", max_length=50_000)


@router.post("/jobs/paste", dependencies=[Depends(rate_limit)])
async def paste(body: PasteReq, request: Request, st: JobRadarState = S):
    s: Settings = request.app.state.settings
    transport = getattr(request.app.state, "jobradar_transport", None)
    ctx_src = SourceContext(transport=transport, http=st.runner.safe_http(transport),
                            sleep=getattr(request.app.state, "sleep", asyncio.sleep), retries=1,
                            secrets=secrets_from(s))
    try:
        raw = await fetch_pasted(body.url, body.text, ctx_src)
    except PasteError as e:
        raise ApiError("bad_request", str(e), 400) from None
    settings = st.store.get_settings()
    llm, model = await st.runner.llm()
    settings = settings.model_copy(update={"llm": settings.llm.model_copy(update={"maxCallsPerRun": 2})})
    ctx = AgentContext(store=st.store, run_id=None, settings=settings, now=st.scheduler.now(), llm=llm, model=model,
                       log=lambda *a, **k: None)
    items = await run_workflow(ctx, [NormaliseAgent(), FilterAgent(), RequirementsAgent(), ScoreAgent(), StoreAgent()],
                               [raw])
    if not items:
        raise ApiError("bad_request", "That link has no job title.", 400)
    return job_detail(st.store, _job_or_404(st.store, items[0].id))


@router.post("/jobs/check-links", dependencies=[Depends(rate_limit)])
async def jobs_check_links(request: Request, st: JobRadarState = S):
    transport = getattr(request.app.state, "jobradar_transport", None)
    return await check_links(st.store, transport, http=st.runner.safe_http(transport))


# ---------- settings ----------

@router.get("/settings")
async def get_settings_(st: JobRadarState = S):
    return st.store.get_settings().model_dump()


@router.put("/settings")
async def put_settings(body: JobRadarSettings, st: JobRadarState = S):
    if body.filters.thresholds.review > body.filters.thresholds.match:
        raise ApiError("bad_request", "The review threshold must not be above the match threshold.", 400)
    st.store.save_settings(body)
    rescore_all(st.store, body.filters, st.scheduler.now())
    st.scheduler.wake.set()
    return body.model_dump()


class PreviewReq(BaseModel):
    filters: Filters


@router.post("/settings/preview")
async def settings_preview(body: PreviewReq, st: JobRadarState = S):
    return preview(st.store, body.filters, st.scheduler.now())


# ---------- insights ----------

@router.get("/insights/skill-gaps")
async def gaps(limit: int = Query(10, ge=1, le=50), st: JobRadarState = S):
    return skill_gaps(st.store, limit)


@router.get("/insights/sources")
async def sources_health(st: JobRadarState = S):
    return {"items": source_health(st.store)}


@router.get("/digest")
async def get_digest(st: JobRadarState = S):
    return digest(st.store)


@router.post("/digest/mark-sent")
async def digest_sent(st: JobRadarState = S):
    return {"sentAt": mark_digest_sent(st.store, st.scheduler.now())}


class ProfileReq(BaseModel):
    resumeText: str = Field(min_length=1, max_length=50_000)


@router.post("/profile/from-resume", dependencies=[Depends(rate_limit)])
async def profile_from_resume(body: ProfileReq, request: Request, st: JobRadarState = S):
    """Profile agent: suggests skills and years of experience from a resume (same model as the other agents)."""
    from .profile import profile_from_resume as run_profile

    llm, _ = await st.runner.llm()
    return await run_profile(llm, body.resumeText, structure_resume)


@router.post("/jobs/{job_id}/people", dependencies=[Depends(rate_limit)])
async def job_people(job_id: str, st: JobRadarState = S):
    """People agent: titles to look for at the company, as LinkedIn search links, and a connection note."""
    from .people import suggest_people

    job = _job_or_404(st.store, job_id)
    try:
        llm, _ = await st.runner.llm()
    except Exception:  # no saved key: the plain suggestions still work
        llm = None
    return await suggest_people(llm, job)


class FitCheckReq(BaseModel):
    resumeText: str = Field(min_length=1, max_length=50_000)
    model: str | None = Field(default=None, max_length=120)


@router.post("/jobs/{job_id}/fit", dependencies=[Depends(rate_limit)])
async def job_fit(job_id: str, body: FitCheckReq, request: Request, st: JobRadarState = S):
    """ATS check of the user's resume against this job's stored JD. Same analysis and the same key choice as
    POST /api/analyze when the browser names a provider (X-LLM-Provider / X-LLM-Key); otherwise the key saved in
    Preferences. The resume is used for this request only and is not stored."""
    from .. import service
    from ..routes import _client_for

    job = _job_or_404(st.store, job_id)
    if not (job["jd_text"] or "").strip():
        raise ApiError("bad_request", "This job has no description to check against.", 422)
    if request.headers.get("x-llm-provider") or request.headers.get("x-llm-key"):
        llm = await _client_for(request, body.model)
    else:
        llm, _ = await st.runner.llm()
        if llm is None:
            raise ApiError("not_configured", "Add an API key in Preferences to check your fit.", 503)
        request.state.llm_provider = st.runner.llm_provider
        request.state.llm_model = getattr(llm, "model", None)
    out = await service.analyze(llm, body.resumeText, job["jd_text"])
    return {"jobId": job_id, "jdText": job["jd_text"], **out.model_dump()}


def error_json(kind: str, message: str, status: int) -> JSONResponse:  # pragma: no cover - helper for Kindred
    return JSONResponse({"error": {"kind": kind, "message": message}}, status_code=status)


# The Flow tab's routes; imported last because they use the helpers above.
from .flow_api import router as flow_router  # noqa: E402

router.include_router(flow_router)

__all__: list[Any] = ["router", "JobRadarState"]
