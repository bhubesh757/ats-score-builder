import asyncio
import re
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from . import service
from .config import VERSION, Settings
from .store import Store, hint, workspace_id
from .llm import LLMClient, make_client, provider_configured
from .schemas import (
    JD, AnalyzeReq, AnalyzeResp, Fit, FitReq, JdReq, OutreachReq, OutreachResp, Resume, RewriteReq, RewriteResp,
    PackIn, SettingsIn, StructureReq, TestKeyReq, TestKeyResp,
)

KEY_HEADER = "X-LLM-Key"
WS_HEADER = "X-Workspace"
_WS_RE = re.compile(r"^[A-Za-z0-9_\-]{32,128}$")
_KEY_RE = re.compile(r"^[A-Za-z0-9_\-.:]{8,256}$")

router = APIRouter(prefix="/api")

HTTP_STATUS = {
    "no_key": 503, "auth": 502, "quota": 429, "server": 502, "network": 502,
    "not_found": 502, "schema_unsupported": 502, "invalid_response": 502, "bad_request": 502,
}


def error_response(kind: str, message: str, status: int, headers: dict | None = None) -> JSONResponse:
    return JSONResponse({"error": {"kind": kind, "message": message}}, status_code=status, headers=headers)


class ApiError(Exception):
    def __init__(self, kind: str, message: str, status: int):
        self.kind, self.message, self.status = kind, message, status


class RateLimiter:
    """Sliding one-minute window per client IP, in memory (single process)."""

    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, ip: str, now: float | None = None) -> int | None:
        """Returns None when allowed, else seconds to wait."""
        now = time.monotonic() if now is None else now
        q = self.hits[ip]
        while q and now - q[0] >= 60:
            q.popleft()
        if len(q) >= self.per_minute:
            return max(1, int(60 - (now - q[0])) + 1)
        q.append(now)
        if len(self.hits) > 10_000:  # bound memory
            for k in [k for k, v in self.hits.items() if not v or now - v[-1] >= 60]:
                del self.hits[k]
        return None


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def rate_limit(request: Request) -> None:
    ip = request.client.host if request.client else "unknown"
    wait = request.app.state.limiter.check(ip)
    if wait is not None:
        raise ApiError("quota", "Too many requests. Please wait a minute and try again.", 429) from None


def client_key(request: Request) -> str | None:
    """The user's own OpenRouter key from the X-LLM-Key header: used for this request only, never stored or logged."""
    key = request.headers.get(KEY_HEADER, "").strip()
    if not key:
        return None
    if not _settings(request).ALLOW_CLIENT_KEYS:
        raise ApiError("bad_request", "This server does not accept user API keys.", 400)
    if not _KEY_RE.match(key):
        raise ApiError("auth", "That API key does not look valid. Paste the whole OpenRouter key (sk-or-...).", 400)
    return key


def workspace(request: Request, required: bool = False) -> str | None:
    """The hashed workspace id from the X-Workspace header (a random secret the browser keeps)."""
    secret = request.headers.get(WS_HEADER, "").strip()
    if not secret:
        if required:
            raise ApiError("bad_request", "Missing workspace. Reload the page and try again.", 400)
        return None
    if not _WS_RE.match(secret):
        raise ApiError("bad_request", "Invalid workspace id.", 400)
    return workspace_id(secret)


def store_of(request: Request) -> Store:
    st = getattr(request.app.state, "store", None)
    if st is None:
        raise ApiError("storage_disabled", "Storage is not set up on this server (no DATABASE_URL).", 503)
    return st


async def resolve_key(request: Request) -> tuple[str | None, str]:
    """(key, source): the header key, else the key saved for this workspace, else the server's own provider."""
    key = client_key(request)
    if key:
        return key, "user"
    ws = workspace(request)
    st = getattr(request.app.state, "store", None)
    if ws and st is not None:
        saved = request.app.state.keybox.open(await st.get_key_enc(ws))
        if saved:
            return saved, "saved"
    return None, "server"


async def _client_for(request: Request, model: str | None) -> LLMClient:
    s = _settings(request)
    key, source = await resolve_key(request)
    request.state.key_source = source
    if key or s.LLM_PROVIDER in ("gemini", "openrouter"):
        chosen = (model or s.GEMINI_MODEL).removeprefix("google/")
        if chosen not in s.ALLOWED_MODELS:
            raise ApiError("bad_request", f'Model "{chosen}" is not allowed.', 400)
    else:
        chosen = None  # other providers use the model set on the server; the browser's choice is ignored
    if not key and not provider_configured(s):
        raise ApiError("no_key", "No AI key is set. Add your OpenRouter key in Preferences, then test it.", 503)
    c = make_client(
        s, chosen, api_key=key,
        transport=getattr(request.app.state, "gemini_transport", None),
        sleep=getattr(request.app.state, "sleep", asyncio.sleep),
    )
    request.state.llm_provider = "openrouter" if key else s.LLM_PROVIDER
    request.state.llm_model = c.model
    return c


@router.get("/health")
async def health(request: Request):
    s = _settings(request)
    return {
        "status": "ok", "version": VERSION, "configured": provider_configured(s), "provider": s.LLM_PROVIDER,
        "clientKeys": s.ALLOW_CLIENT_KEYS,
        "storage": getattr(getattr(request.app.state, "store", None), "kind", "none"), "models": s.ALLOWED_MODELS, "defaultModel": s.GEMINI_MODEL,
    }


gated = [Depends(rate_limit)]


@router.post("/llm/test", response_model=TestKeyResp, dependencies=gated)
async def test_key(body: TestKeyReq, request: Request):
    """Checks the key (the user's, else the server's) with one tiny real model call."""
    c = await _client_for(request, body.model)
    started = time.monotonic()
    ok = await service.ping(c)
    return TestKeyResp(
        ok=ok, provider=request.state.llm_provider, model=c.model,
        keySource=request.state.key_source, latencyMs=int((time.monotonic() - started) * 1000),
    )


@router.post("/resume/structure", response_model=Resume, dependencies=gated)
async def structure(body: StructureReq, request: Request):
    return await service.structure_resume(await _client_for(request, body.model), body.resumeText)


@router.post("/jd/analyze", response_model=JD, dependencies=gated)
async def jd_analyze(body: JdReq, request: Request):
    return await service.analyze_jd(await _client_for(request, body.model), body.jdText)


@router.post("/requirements/fit", response_model=Fit, dependencies=gated)
async def fit(body: FitReq, request: Request):
    return await service.requirements_fit(await _client_for(request, body.model), body.resume, body.jd)


@router.post("/analyze", response_model=AnalyzeResp, dependencies=gated)
async def analyze(body: AnalyzeReq, request: Request):
    return await service.analyze(await _client_for(request, body.model), body.resumeText, body.jdText)


@router.post("/fix/rewrite", response_model=RewriteResp, dependencies=gated)
async def rewrite(body: RewriteReq, request: Request):
    return await service.rewrite_with_guard(await _client_for(request, body.model), body)



@router.post("/outreach", response_model=OutreachResp, dependencies=gated)
async def outreach(body: OutreachReq, request: Request):
    """Referral email + LinkedIn drafts. Drafts only: nothing is sent anywhere."""
    return await service.outreach(await _client_for(request, body.model), body)


# ---------- storage: settings, role pack history, usage ----------

@router.get("/settings")
async def get_user_settings(request: Request):
    return await store_of(request).get_settings(workspace(request, required=True))


@router.put("/settings", dependencies=gated)
async def put_user_settings(body: SettingsIn, request: Request):
    """Saves model and target; apiKey: a new key (encrypted at rest), "" removes the saved key, absent keeps it."""
    st, ws, s = store_of(request), workspace(request, required=True), _settings(request)
    if body.model is not None and body.model.removeprefix("google/") not in s.ALLOWED_MODELS:
        raise ApiError("bad_request", f'Model "{body.model}" is not allowed.', 400)
    enc = key_hint = None
    set_key = body.apiKey is not None
    if body.apiKey:
        key = body.apiKey.strip()
        if not _KEY_RE.match(key):
            raise ApiError("auth", "That API key does not look valid. Paste the whole OpenRouter key (sk-or-...).", 400)
        box = request.app.state.keybox
        if not box.enabled:
            raise ApiError("storage_disabled", "This server cannot store keys (no SETTINGS_SECRET).", 503)
        enc, key_hint = box.seal(key), hint(key)
    await st.put_settings(ws, model=body.model, target=body.target, api_key_enc=enc, key_hint=key_hint, set_key=set_key)
    return await st.get_settings(ws)


@router.get("/history")
async def list_history(request: Request):
    return {"items": await store_of(request).list_packs(workspace(request, required=True))}


@router.post("/history", status_code=201, dependencies=gated)
async def add_history(body: PackIn, request: Request):
    return await store_of(request).add_pack(
        workspace(request, required=True), company=body.company, role_title=body.roleTitle,
        score_before=body.scoreBefore, score_after=body.scoreAfter, data=body.data)


@router.get("/history/{pack_id}")
async def get_history(pack_id: str, request: Request):
    row = await store_of(request).get_pack(workspace(request, required=True), pack_id)
    if row is None:
        raise ApiError("not_found", "That role pack was not found.", 404)
    return row


@router.put("/history/{pack_id}", status_code=204, dependencies=gated)
async def update_history(pack_id: str, body: PackIn, request: Request):
    if not await store_of(request).update_pack(
            workspace(request, required=True), pack_id, company=body.company, role_title=body.roleTitle,
            score_before=body.scoreBefore, score_after=body.scoreAfter, data=body.data):
        raise ApiError("not_found", "That role pack was not found.", 404)


@router.delete("/history/{pack_id}", status_code=204)
async def delete_history(pack_id: str, request: Request):
    if not await store_of(request).delete_pack(workspace(request, required=True), pack_id):
        raise ApiError("not_found", "That role pack was not found.", 404)


@router.get("/usage")
async def usage(request: Request):
    return await store_of(request).usage_summary(workspace(request, required=True))
