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


def _enrich_job(j: dict, filters: Filters, now) -> dict:
    from .validator import validate_cached
    return validate_cached(j, filters, now)


def job_summary(j: dict, *, filters: Filters | None = None, now=None) -> dict:
    req = j["requirements"] or {}
    out = {
        "id": j["id"], "company": j["company"] or "", "title": j["title"] or "", "location": j["location"] or "",
        "postedAt": j["posted_at"], "score": j["score"], "decision": j["decision"], "rejectReason": j["reject_reason"] or "",
        "reason": j["reason"] or "", "status": j["status"], "sources": list(dict.fromkeys(x["source"] for x in j["links"])),
        "links": j["links"], "matchedSkills": j["matched"] or [], "missingSkills": j["missing"] or [],
        "minExperience": j["min_experience"] if j["min_experience"] is not None else req.get("minExperience"),
        "salary": j["salary"] or "", "closed": j["closed"], "applyforgeJobId": j["applyforge_job_id"],
        "firstSeenAt": j["first_seen_at"], "lastSeenAt": j["last_seen_at"],
    }
    if filters is not None and now is not None:
        out.update(_enrich_job(j, filters, now))
    return out


def job_detail(store: Store, j: dict, *, filters: Filters | None = None, now=None) -> dict:
    req = j["requirements"] or {}
    out = job_summary(j, filters=filters, now=now)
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

def _all_enriched(st: JobRadarState, filters: Filters, now) -> list[dict]:
    return [job_summary(j, filters=filters, now=now) for j in st.store.all_jobs()]


def warm_job_checks(st: JobRadarState) -> None:
    """Runs the job checks once after a start, so the first page load does not wait for them."""
    _all_enriched(st, st.store.get_settings().filters, st.scheduler.now())


def _compute_facets(st: JobRadarState, items: list[dict], now) -> dict:
    base = st.store.job_facets(now)
    today_iso = now.date().isoformat()
    buckets = {"strong": 0, "good": 0, "stretch": 0, "low": 0, "needs_jd": 0, "invalid": 0, "today": 0}
    work_modes = {"remote": 0, "hybrid": 0, "onsite": 0, "unknown": 0}
    direct = scam = ghost = 0
    for it in items:
        bk = it.get("bucket", "low")
        if bk in buckets:
            buckets[bk] += 1
        if it.get("dateGroup") == today_iso:
            buckets["today"] += 1
        wm = it.get("workMode", "unknown")
        if wm in work_modes:
            work_modes[wm] += 1
        if it.get("directApply"):
            direct += 1
        if it.get("scamFlags"):
            scam += 1
        if (it.get("ghostScore") or 0) >= 40:
            ghost += 1
    base.update({
        "buckets": buckets,
        "workModes": work_modes,
        "directApply": direct,
        "scamFlagged": scam,
        "ghostFlagged": ghost,
        "todayIso": today_iso,
    })
    return base


@router.get("/jobs")
async def list_jobs(
    status: JobStatus | None = None, decision: str | None = Query(None, pattern="^(match|review|rejected)$"),
    minScore: int | None = Query(None, ge=0, le=100), source: str | None = Query(None, max_length=50),
    q: str | None = Query(None, max_length=100), excludeSource: str | None = Query(None, max_length=50),
    sort: str = Query("score", pattern="^(score|newest|seen|company|ghost)$"),
    maxAgeDays: int | None = Query(None, ge=1, le=365),
    remoteOnly: bool = False, hideClosed: bool = False, hideRejected: bool = False,
    bucket: str | None = Query(None, pattern="^(today|strong|good|stretch|low|needs_jd|invalid)$"),
    validity: str | None = Query(None, pattern="^(valid|caution|needs_jd|invalid)$"),
    workMode: str | None = Query(None, pattern="^(remote|hybrid|onsite|unknown)$"),
    directOnly: bool = False,
    page: int = Query(1, ge=1), pageSize: int = Query(50, ge=1, le=200),
    st: JobRadarState = S,
):
    now = st.scheduler.now()
    filters = st.store.get_settings().filters
    today_iso = now.date().isoformat()
    need_py = bool(bucket or validity or workMode or directOnly or sort == "ghost")

    if not need_py:
        rows, total = st.store.list_jobs(
            status=status, decision=decision, min_score=minScore, source=source, q=q,
            exclude_source=excludeSource, sort=sort, max_age_days=maxAgeDays,
            remote_only=remoteOnly, hide_closed=hideClosed, hide_rejected=hideRejected,
            page=page, page_size=pageSize, now=now,
        )
        all_en = _all_enriched(st, filters, now)
        items = [job_summary(j, filters=filters, now=now) for j in rows]
        return {"items": items, "total": total, "page": page, "pageSize": pageSize,
                "facets": _compute_facets(st, all_en, now)}

    # Enrich all jobs so bucket/validity/workMode/directOnly filtering & facets are 100% consistent
    all_raw = st.store.all_jobs()
    all_en = [job_summary(j, filters=filters, now=now) for j in all_raw]
    ql = (q or "").strip().lower()
    matched = []
    for raw, it in zip(all_raw, all_en, strict=True):
        if status and it["status"] != status:
            continue
        if decision and it["decision"] != decision:
            continue
        elif hideRejected and it["decision"] == "rejected":
            continue
        if minScore is not None and it["score"] < minScore:
            continue
        if source and source not in it["sources"]:
            continue
        if excludeSource and it["sources"] and all(
            s == excludeSource or s.startswith(excludeSource + ":") for s in it["sources"]
        ):
            continue
        if hideClosed and it["closed"]:
            continue
        if remoteOnly and it.get("workMode") != "remote":
            continue
        if workMode and it.get("workMode") != workMode:
            continue
        if directOnly and not it.get("directApply"):
            continue
        if validity and it.get("validity") != validity:
            continue
        if bucket == "today" and it.get("dateGroup") != today_iso:
            continue
        if bucket and bucket != "today" and it.get("bucket") != bucket:
            continue
        if maxAgeDays is not None and (it.get("ageDays") is None or it["ageDays"] > maxAgeDays):
            continue
        if ql:
            hay = " ".join([
                it["title"], it["company"], it["location"],
                " ".join(it["matchedSkills"]), raw.get("jd_text") or "",
            ]).lower()
            if ql not in hay:
                continue
        matched.append(it)

    if sort == "newest":
        matched.sort(key=lambda x: (x.get("dateGroup") or "", x["score"]), reverse=True)
    elif sort == "seen":
        matched.sort(key=lambda x: (x["firstSeenAt"] or "", x["score"]), reverse=True)
    elif sort == "company":
        matched.sort(key=lambda x: (x["company"].lower(), -x["score"]))
    elif sort == "ghost":
        matched.sort(key=lambda x: (x.get("ghostScore") or 0, -x["score"]))
    else:
        matched.sort(key=lambda x: (-x["score"], x["lastSeenAt"] or ""))

    total = len(matched)
    start = (page - 1) * pageSize
    return {
        "items": matched[start:start + pageSize],
        "total": total,
        "page": page,
        "pageSize": pageSize,
        "facets": _compute_facets(st, all_en, now),
    }


def _job_or_404(store: Store, job_id: str) -> dict:
    j = store.get_job(job_id)
    if not j:
        raise ApiError("not_found", "Job not found.", 404)
    return j


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, st: JobRadarState = S):
    return job_detail(st.store, _job_or_404(st.store, job_id),
                      filters=st.store.get_settings().filters, now=st.scheduler.now())


class StatusReq(BaseModel):
    status: JobStatus


@router.patch("/jobs/{job_id}")
async def set_status(job_id: str, body: StatusReq, st: JobRadarState = S):
    j = _job_or_404(st.store, job_id)
    if body.status != j["status"]:
        if body.status not in TRANSITIONS.get(j["status"], set()):
            raise ApiError("conflict", f"A job can't move from {j['status']} to {body.status}.", 409)
        st.store.set_status(job_id, body.status)
    return job_detail(st.store, _job_or_404(st.store, job_id),
                      filters=st.store.get_settings().filters, now=st.scheduler.now())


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
    return job_detail(st.store, _job_or_404(st.store, items[0].id), filters=settings.filters, now=ctx.now)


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


class BulkStatusReq(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=100)
    status: JobStatus


@router.post("/jobs/bulk-status")
async def bulk_status(body: BulkStatusReq, st: JobRadarState = S):
    updated = 0
    skipped = 0
    for jid in dict.fromkeys(body.ids):
        j = st.store.get_job(jid)
        if not j:
            skipped += 1
            continue
        if body.status == j["status"]:
            continue
        if body.status not in TRANSITIONS.get(j["status"], set()):
            skipped += 1
            continue
        st.store.set_status(jid, body.status, st.scheduler.now())
        updated += 1
    return {"updated": updated, "skipped": skipped}


class ExpandRolesReq(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    skills: list[str] = Field(default_factory=list, max_length=50)
    location: str = Field(default="", max_length=100)


@router.post("/ai/expand-roles", dependencies=[Depends(rate_limit)])
async def ai_expand_roles(body: ExpandRolesReq, st: JobRadarState = S):
    """Expands one target job title into related titles, skills, and search queries (AI with synonym fallback)."""
    from .expand import expand_roles

    try:
        llm, _ = await st.runner.llm()
    except Exception:  # noqa: BLE001 - no usable key: deterministic fallback works
        llm = None
    return await expand_roles(llm, body.title, body.skills, body.location)


FREE_PUBLIC_SOURCES: tuple[tuple[str, str, dict], ...] = (
    ("d-remotive", "remotive", {"limit": 100}),
    ("d-arbeitnow", "arbeitnow", {"maxPages": 2, "remoteOnly": False}),
    ("d-remoteok", "remoteok", {"limit": 100}),
    ("d-himalayas", "himalayas", {"country": "IN", "maxPages": 3}),
)


@router.get("/sources/coverage")
async def sources_coverage(st: JobRadarState = S):
    """Shows which major job platforms are enabled, keyed, and returning jobs right now."""
    from .plugins.builtin.sources import EmailAlerts
    from .plugins.builtin.more_sources import JSearch

    flow = st.store.get_flow("default")
    instances = {i.pluginId: i for i in (flow.instances if flow else [])}
    facets = st.store.job_facets(st.scheduler.now())
    counts: dict[str, int] = facets["sources"]
    has_jsearch_key = bool(st.runner.plugin_secrets(JSearch()).get("apiKey"))
    email_secrets = st.runner.plugin_secrets(EmailAlerts())
    has_gmail_key = bool(
        email_secrets.get("accessToken")
        or all(email_secrets.get(k) for k in ("clientId", "clientSecret", "refreshToken"))
    )
    has_jooble_key = bool(st.runner.app.JOOBLE_API_KEY or st.runner.secrets.names("jooble"))
    has_adzuna_key = bool(
        (st.runner.app.ADZUNA_APP_ID and st.runner.app.ADZUNA_APP_KEY)
        or {"appId", "appKey"} <= set(st.runner.secrets.names("adzuna"))
    )

    def _on(pid: str) -> bool:
        return bool(instances.get(pid) and instances[pid].enabled)

    def _entry(id_: str, label: str, kind: str, enabled: bool, needs_key: bool, has_key: bool,
               count_keys: list[str], note: str = "") -> dict:
        return {
            "id": id_, "label": label, "kind": kind, "enabled": enabled, "needsKey": needs_key,
            "configured": (has_key if needs_key else True) and enabled, "hasKey": has_key,
            "jobs": sum(counts.get(k, 0) for k in count_keys), "note": note,
        }

    items = [
        _entry("linkedin", "LinkedIn", "portal", _on("jsearch") or _on("email_alerts"), True,
               has_jsearch_key or has_gmail_key, ["linkedin", "linkedin_alert"],
               "Via JSearch (Google Jobs) or Gmail alerts"),
        _entry("naukri", "Naukri", "portal", _on("jsearch") or _on("email_alerts"), True,
               has_jsearch_key or has_gmail_key, ["naukri", "naukri_alert"],
               "Via JSearch (Google Jobs) or Gmail alerts"),
        _entry("indeed", "Indeed", "portal", _on("jsearch") or _on("email_alerts"), True,
               has_jsearch_key or has_gmail_key, ["indeed", "indeed_alert"],
               "Via JSearch (Google Jobs) or Gmail alerts"),
        _entry("foundit", "Foundit", "portal", _on("jsearch") or _on("email_alerts"), True,
               has_jsearch_key or has_gmail_key, ["foundit", "foundit_alert"],
               "Via JSearch (Google Jobs) or Gmail alerts"),
        _entry("remotive", "Remotive", "free", _on("remotive"), False, True, ["remotive"], "Free public API"),
        _entry("arbeitnow", "Arbeitnow", "free", _on("arbeitnow"), False, True, ["arbeitnow"], "Free public API"),
        _entry("remoteok", "Remote OK", "free", _on("remoteok"), False, True, ["remoteok"], "Free public API"),
        _entry("himalayas", "Himalayas", "free", _on("himalayas"), False, True, ["himalayas"], "Free public API"),
        _entry("greenhouse", "Greenhouse", "ats", _on("greenhouse"), False, True, ["greenhouse"], "Company boards"),
        _entry("lever", "Lever", "ats", _on("lever"), False, True, ["lever"], "Company boards"),
        _entry("ashby", "Ashby", "ats", _on("ashby"), False, True, ["ashby"], "Company boards"),
        _entry("adzuna", "Adzuna", "key", _on("adzuna"), True, has_adzuna_key, ["adzuna"], "API key required"),
        _entry("jooble", "Jooble", "key", _on("jooble"), True, has_jooble_key, ["jooble"], "Free API key required"),
    ]
    missing_free = [pid for _iid, pid, _cfg in FREE_PUBLIC_SOURCES if not _on(pid)]
    return {"items": items, "hasJsearchKey": has_jsearch_key, "hasGmailKey": has_gmail_key,
            "missingFree": missing_free, "totalJobs": facets["totalAll"]}


@router.post("/sources/enable-free")
async def enable_free_sources(st: JobRadarState = S):
    """One-click adds/enables the 4 free public job feeds (Remotive, Arbeitnow, Remote OK, Himalayas) in Default flow."""
    from .flows import KINDS, PluginInstance, validate_instances

    flow = st.store.get_flow("default")
    if flow is None:
        raise ApiError("not_found", "Default flow not found.", 404)
    plugins = registry(st.store)
    instances = list(flow.instances)
    added: list[str] = []
    enabled: list[str] = []
    for iid, pid, default_cfg in FREE_PUBLIC_SOURCES:
        existing = next((n for n, i in enumerate(instances) if i.pluginId == pid), None)
        if existing is not None:
            if not instances[existing].enabled:
                instances[existing] = instances[existing].model_copy(update={"enabled": True})
                enabled.append(pid)
            continue
        # Insert right after the last source so ordering invariant (sources -> steps -> outputs) holds.
        insert_at = 0
        for n, i in enumerate(instances):
            p = plugins.get(i.pluginId)
            if p and KINDS.index(p.manifest.kind) == 0:
                insert_at = n + 1
        instances.insert(insert_at, PluginInstance(instanceId=iid, pluginId=pid, enabled=True, config=default_cfg))
        added.append(pid)
    # Also ensure Gmail alert instance covers all 4 portals when present.
    for n, i in enumerate(instances):
        if i.pluginId == "email_alerts":
            cur = list(i.config.get("providers") or [])
            merged = list(dict.fromkeys([*cur, "linkedin", "naukri", "indeed", "foundit"]))
            if merged != cur:
                instances[n] = i.model_copy(update={"config": {**i.config, "providers": merged}})
    validated = validate_instances(instances, plugins)
    st.store.save_flow(flow.model_copy(update={"instances": validated}))
    st.scheduler.wake.set()
    return {"ok": True, "added": added, "enabled": enabled}


class ScanWebsiteReq(BaseModel):
    url: str = Field(min_length=8, max_length=2000)
    label: str = Field(default="", max_length=120)
    saveToWatchlist: bool = False
    maxPages: int = Field(default=8, ge=1, le=15)


async def _ingest_raw_jobs(st: JobRadarState, raw_jobs: list, *, max_llm: int = 4) -> list[dict]:
    if not raw_jobs:
        return []
    settings = st.store.get_settings()
    settings = settings.model_copy(update={"llm": settings.llm.model_copy(update={"maxCallsPerRun": max_llm})})
    now = st.scheduler.now()
    try:
        llm, model = await st.runner.llm()
    except Exception:  # noqa: BLE001
        llm, model = None, "none"
    ctx = AgentContext(store=st.store, run_id=None, settings=settings, now=now, llm=llm, model=model,
                       log=lambda *a, **k: None)
    items = await run_workflow(ctx, [NormaliseAgent(), FilterAgent(), RequirementsAgent(), ScoreAgent(), StoreAgent()],
                               raw_jobs)
    out = []
    for c in items:
        row = st.store.get_job(c.id)
        if row:
            out.append(job_summary(row, filters=settings.filters, now=now))
    return out


async def _do_scan(st: JobRadarState, request: Request, url: str, label: str = "",
                   save_watch: bool = False, max_pages: int = 8) -> dict:
    from .scanner import scan_website
    from .sources.base import SourceError

    transport = getattr(request.app.state, "jobradar_transport", None)
    http = st.runner.safe_http(transport)
    src_ctx = SourceContext(transport=transport, http=http,
                            sleep=getattr(request.app.state, "sleep", asyncio.sleep),
                            retries=1, secrets=secrets_from(request.app.state.settings))
    now = st.scheduler.now()
    since = now
    try:
        llm, _ = await st.runner.llm()
    except Exception:  # noqa: BLE001
        llm = None
    try:
        res = await scan_website(url, http, src_ctx, since, max_pages=max_pages, llm=llm)
    except SourceError as e:
        if save_watch:
            st.store.upsert_career_site(url, label=label, last_scanned_at=now, last_job_count=0, last_status="failed")
        raise ApiError("bad_request", e.text, 400) from None

    saved = await _ingest_raw_jobs(st, res["jobs"])
    bucket_counts = {"strong": 0, "good": 0, "stretch": 0, "low": 0, "needs_jd": 0, "invalid": 0}
    for j in saved:
        bk = j.get("bucket", "low")
        if bk in bucket_counts:
            bucket_counts[bk] += 1
    if save_watch:
        st.store.upsert_career_site(
            url, label=label or res["url"], detected_ats=res["detectedAts"],
            last_scanned_at=now, last_job_count=len(saved),
            last_status="ok" if saved else "empty",
        )
    return {
        "url": res["url"],
        "steps": res["steps"],
        "detectedAts": res["detectedAts"],
        "warnings": res["warnings"],
        "discovered": len(res["jobs"]),
        "saved": len(saved),
        "buckets": bucket_counts,
        "jobs": saved[:30],
    }


@router.post("/scan-website", dependencies=[Depends(rate_limit)])
async def scan_website_endpoint(body: ScanWebsiteReq, request: Request, st: JobRadarState = S):
    """Scans a company website/careers URL (ATS auto-detect + sitemap + JobPosting JSON-LD), validates & buckets all jobs."""
    return await _do_scan(st, request, body.url, body.label, body.saveToWatchlist, body.maxPages)


class SearchAllReq(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    location: str = Field(default="India", max_length=100)
    remoteOnly: bool = False
    includeWatchlist: bool = True
    datePosted: str = Field(default="week", pattern="^(all|today|3days|week|month)$")


@router.post("/search-all", dependencies=[Depends(rate_limit)])
async def search_all_platforms(body: SearchAllReq, request: Request, st: JobRadarState = S):
    """Searches ALL active platforms matching a title: JSearch (LinkedIn/Naukri/Indeed/Foundit/Glassdoor),
    free public APIs (Remotive, Arbeitnow, Remote OK, Himalayas), Adzuna/Jooble if keyed, and Watchlist sites."""
    from .expand import expand_roles, quick_search_urls
    from .plugins.builtin.more_sources import Arbeitnow, Himalayas, Jooble, JSearch, Remotive, RemoteOk
    from .plugins.builtin.sources import Adzuna
    from .sources.base import SourceError

    now = st.scheduler.now()
    title = body.title.strip()
    location = body.location.strip()
    country = "in" if "india" in location.lower() or not location else ""
    try:
        llm, _ = await st.runner.llm()
    except Exception:  # noqa: BLE001
        llm = None
    expanded = await expand_roles(llm, title, st.store.get_settings().filters.skills, location)
    roles = expanded["roles"][:3] or [title]

    results: list[dict] = []
    all_raw: list = []
    transport = getattr(request.app.state, "jobradar_transport", None)

    async def _run_plugin(plugin, cfg: dict, label: str, *, needs_key: bool = False) -> None:
        secrets = st.runner.plugin_secrets(plugin)
        if needs_key and not any(secrets.values()):
            results.append({"source": plugin.manifest.id, "label": label, "status": "needs_key",
                            "fetched": 0, "message": "Add API key to enable automatic results"})
            return
        ctx = st.runner.plugin_context(plugin, instance_id=f"search-{plugin.manifest.id}", flow_id="default",
                                       secrets=secrets, transport=transport, log=lambda *a: None)
        try:
            clean_cfg = plugin.configure(cfg)
            batch = await plugin.fetch(clean_cfg, ctx, now)
            all_raw.extend(batch)
            results.append({"source": plugin.manifest.id, "label": label, "status": "ok",
                            "fetched": len(batch), "message": f"Found {len(batch)} jobs"})
        except SourceError as e:
            results.append({"source": plugin.manifest.id, "label": label, "status": "error",
                            "fetched": 0, "message": e.text})
        except Exception as e:  # noqa: BLE001
            results.append({"source": plugin.manifest.id, "label": label, "status": "error",
                            "fetched": 0, "message": type(e).__name__})

    await asyncio.gather(
        _run_plugin(JSearch(), {
            "roles": roles, "location": location, "country": country or "in",
            "datePosted": body.datePosted, "remoteOnly": body.remoteOnly, "pages": 1,
        }, "LinkedIn, Naukri, Indeed (JSearch)", needs_key=True),
        _run_plugin(Adzuna(), {
            "country": country or "in", "what": title, "where": location,
            "maxDaysOld": {"today": 1, "3days": 3, "week": 7, "month": 30}.get(body.datePosted, 14), "pages": 1,
        }, "Adzuna", needs_key=True),
        _run_plugin(Jooble(), {"keywords": title, "location": location, "maxPages": 1, "perPage": 20},
                    "Jooble", needs_key=True),
        _run_plugin(Remotive(), {"search": title, "limit": 50}, "Remotive"),
        _run_plugin(Himalayas(), {"query": title, "country": "IN" if "india" in location.lower() else "", "maxPages": 2},
                    "Himalayas"),
        _run_plugin(Arbeitnow(), {"maxPages": 1, "remoteOnly": body.remoteOnly}, "Arbeitnow"),
        _run_plugin(RemoteOk(), {"limit": 50}, "Remote OK"),
    )

    if body.includeWatchlist:
        for site in st.store.list_career_sites()[:5]:
            if not site["enabled"]:
                continue
            try:
                sr = await _do_scan(st, request, site["url"], site["label"], save_watch=True, max_pages=5)
                results.append({"source": "website_scan", "label": site["label"] or site["url"],
                                "status": "ok", "fetched": sr["saved"], "message": f"Scanned {sr['saved']} jobs"})
            except ApiError as e:
                results.append({"source": "website_scan", "label": site["label"] or site["url"],
                                "status": "error", "fetched": 0, "message": e.message})

    saved = await _ingest_raw_jobs(st, all_raw)
    buckets = {"strong": 0, "good": 0, "stretch": 0, "low": 0, "needs_jd": 0, "invalid": 0}
    for j in saved:
        bk = j.get("bucket", "low")
        if bk in buckets:
            buckets[bk] += 1

    return {
        "title": title,
        "expandedRoles": expanded["roles"],
        "fromAi": expanded["fromAi"],
        "results": results,
        "fetched": len(all_raw),
        "saved": len(saved),
        "buckets": buckets,
        "portalLinks": quick_search_urls(title, location or "India"),
    }


# ---------- career-site watchlist ----------

class WatchlistReq(BaseModel):
    url: str = Field(min_length=8, max_length=2000)
    label: str = Field(default="", max_length=120)


@router.get("/watchlist")
async def list_watchlist(st: JobRadarState = S):
    return {"items": st.store.list_career_sites()}


@router.post("/watchlist", status_code=201)
async def add_watchlist(body: WatchlistReq, st: JobRadarState = S):
    sp = urlsplit(body.url.strip())
    if sp.scheme not in ("http", "https") or not sp.hostname:
        raise ApiError("bad_request", "Enter a full URL starting with https://", 400)
    return st.store.upsert_career_site(body.url.strip(), label=body.label or sp.hostname)


@router.delete("/watchlist/{site_id}")
async def remove_watchlist(site_id: int, st: JobRadarState = S):
    if not st.store.delete_career_site(site_id):
        raise ApiError("not_found", "Watchlist site not found.", 404)
    return {"ok": True}


@router.post("/watchlist/{site_id}/scan", dependencies=[Depends(rate_limit)])
async def scan_watchlist_site(site_id: int, request: Request, st: JobRadarState = S):
    site = st.store.get_career_site(site_id)
    if not site:
        raise ApiError("not_found", "Watchlist site not found.", 404)
    return await _do_scan(st, request, site["url"], site["label"], save_watch=True)


# ---------- saved smart views ----------

class SavedViewReq(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    query: dict[str, Any] = Field(default_factory=dict)


@router.get("/views")
async def list_views(st: JobRadarState = S):
    return {"items": st.store.list_saved_views()}


@router.post("/views", status_code=201)
async def create_view(body: SavedViewReq, st: JobRadarState = S):
    if not body.name.strip():
        raise ApiError("bad_request", "View name is required.", 400)
    return st.store.add_saved_view(body.name, body.query)


@router.delete("/views/{view_id}")
async def delete_view(view_id: int, st: JobRadarState = S):
    if not st.store.delete_saved_view(view_id):
        raise ApiError("not_found", "Saved view not found.", 404)
    return {"ok": True}


# ---------- funnel & ghost-rate analytics ----------

@router.get("/analytics")
async def analytics(st: JobRadarState = S):
    """Application funnel, 14-day fresh volume, and per-source quality/ghost-rate analytics."""
    from datetime import timedelta

    now = st.scheduler.now()
    filters = st.store.get_settings().filters
    items = _all_enriched(st, filters, now)
    by_status: dict[str, int] = {}
    by_source: dict[str, dict[str, Any]] = {}
    daily: dict[str, int] = {(now - timedelta(days=i)).date().isoformat(): 0 for i in range(13, -1, -1)}

    for j in items:
        s = j["status"]
        by_status[s] = by_status.get(s, 0) + 1
        dg = j.get("dateGroup", "")
        if dg in daily:
            daily[dg] += 1
        for src in j["sources"]:
            row = by_source.setdefault(src, {"source": src, "total": 0, "valid": 0, "invalid": 0,
                                             "ghost": 0, "scoreSum": 0, "strong": 0})
            row["total"] += 1
            row["scoreSum"] += j["score"]
            if j.get("validity") == "valid":
                row["valid"] += 1
            if j.get("validity") == "invalid":
                row["invalid"] += 1
            if (j.get("ghostScore") or 0) >= 40:
                row["ghost"] += 1
            if j.get("bucket") == "strong":
                row["strong"] += 1

    sources_out = []
    for row in by_source.values():
        t = max(1, row["total"])
        sources_out.append({
            "source": row["source"],
            "total": row["total"],
            "avgScore": round(row["scoreSum"] / t),
            "validPct": round((row["valid"] / t) * 100),
            "ghostPct": round((row["ghost"] / t) * 100),
            "invalid": row["invalid"],
            "strong": row["strong"],
        })
    sources_out.sort(key=lambda x: (-x["strong"], -x["avgScore"], -x["total"]))

    funnel_order = ["new", "shortlisted", "sent_to_applyforge", "applied", "assessment", "interview", "offer", "rejected"]
    funnel = [{"stage": st_name, "count": by_status.get(st_name, 0)} for st_name in funnel_order]
    return {
        "totalJobs": len(items),
        "funnel": funnel,
        "daily": [{"date": d, "count": n} for d, n in daily.items()],
        "sources": sources_out,
        "facets": _compute_facets(st, items, now),
    }


# ---------- AI copilot (NL search, deep audit, pitch, daily brief) ----------

class ParseQueryReq(BaseModel):
    query: str = Field(min_length=1, max_length=300)


async def _safe_llm(st: JobRadarState):
    try:
        llm, _ = await st.runner.llm()
        return llm
    except Exception:  # noqa: BLE001
        return None


@router.post("/ai/parse-query", dependencies=[Depends(rate_limit)])
async def ai_parse_query(body: ParseQueryReq, st: JobRadarState = S):
    """Converts a natural-language search request into structured Job Radar filters."""
    from .ai_copilot import parse_nl_query

    llm = await _safe_llm(st)
    filters = st.store.get_settings().filters
    return await parse_nl_query(llm, body.query, filters)


@router.post("/ai/brief", dependencies=[Depends(rate_limit)])
async def ai_daily_brief(st: JobRadarState = S):
    """Generates a daily AI Career Copilot brief across all buckets (top picks, risky skips, skill gap, plan)."""
    from .ai_copilot import generate_daily_brief

    now = st.scheduler.now()
    filters = st.store.get_settings().filters
    items = _all_enriched(st, filters, now)
    facets = _compute_facets(st, items, now)
    llm = await _safe_llm(st)
    return await generate_daily_brief(llm, items, facets, filters)


@router.post("/jobs/{job_id}/ai-audit", dependencies=[Depends(rate_limit)])
async def ai_audit_job(job_id: str, st: JobRadarState = S):
    """Deep AI JD validity, ghost-job risk, scam flag, and tailoring audit for one job."""
    from .ai_copilot import audit_job_with_ai
    from .validator import validate_and_classify

    job = _job_or_404(st.store, job_id)
    now = st.scheduler.now()
    filters = st.store.get_settings().filters
    base_val = validate_and_classify(
        job, filters, now,
        match_cutoff=max(75, filters.thresholds.match),
        good_cutoff=min(50, filters.thresholds.review),
    )
    llm = await _safe_llm(st)
    return await audit_job_with_ai(llm, job, base_val, filters)


@router.post("/jobs/{job_id}/ai-pitch", dependencies=[Depends(rate_limit)])
async def ai_pitch_job(job_id: str, st: JobRadarState = S):
    """Generates a tailored email subject, recruiter DM note (<=280 chars), cover blurb, and interview focus."""
    from .ai_copilot import generate_job_pitch

    job = _job_or_404(st.store, job_id)
    filters = st.store.get_settings().filters
    llm = await _safe_llm(st)
    return await generate_job_pitch(llm, job, filters)


# ---------- Job Search Engine SDK info ----------

@router.get("/sdk/info")
async def sdk_info(request: Request, st: JobRadarState = S):
    """Returns ready-to-use Python SDK setup snippet, CLI commands, and live key readiness."""
    from .sdk import sdk_status_summary

    s: Settings = request.app.state.settings
    return sdk_status_summary(s, st.store)


def error_json(kind: str, message: str, status: int) -> JSONResponse:  # pragma: no cover - helper for Kindred
    return JSONResponse({"error": {"kind": kind, "message": message}}, status_code=status)


# The Flow tab's routes; imported last because they use the helpers above.
from .flow_api import router as flow_router  # noqa: E402

router.include_router(flow_router)

__all__: list[Any] = ["router", "JobRadarState"]
