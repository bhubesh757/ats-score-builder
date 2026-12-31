import asyncio
import re
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from . import service
from .config import VERSION, Settings
from .llm import LLMClient, make_client, provider_configured
from .schemas import (
    JD, AnalyzeReq, AnalyzeResp, Fit, FitReq, JdReq, OutreachReq, OutreachResp, Resume, RewriteReq, RewriteResp,
    StructureReq, TestKeyReq, TestKeyResp,
)

KEY_HEADER = "X-LLM-Key"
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


def provider_for(request: Request) -> str:
    return "openrouter" if client_key(request) else _settings(request).LLM_PROVIDER


def _client_for(request: Request, model: str | None) -> LLMClient:
    s = _settings(request)
    key = client_key(request)
    if key or s.LLM_PROVIDER in ("gemini", "openrouter"):
        chosen = (model or s.GEMINI_MODEL).removeprefix("google/")
        if chosen not in s.ALLOWED_MODELS:
            raise ApiError("bad_request", f'Model "{chosen}" is not allowed.', 400)
    else:
        chosen = None  # other providers use the model set on the server; the browser's choice is ignored
    if not key and not provider_configured(s):
        raise ApiError("no_key", "No AI key is set. Add your OpenRouter key in Preferences, then test it.", 503)
    return make_client(
        s, chosen, api_key=key,
        transport=getattr(request.app.state, "gemini_transport", None),
        sleep=getattr(request.app.state, "sleep", asyncio.sleep),
    )


@router.get("/health")
async def health(request: Request):
    s = _settings(request)
    return {
        "status": "ok", "version": VERSION, "configured": provider_configured(s), "provider": s.LLM_PROVIDER,
        "clientKeys": s.ALLOW_CLIENT_KEYS, "models": s.ALLOWED_MODELS, "defaultModel": s.GEMINI_MODEL,
    }


gated = [Depends(rate_limit)]


@router.post("/llm/test", response_model=TestKeyResp, dependencies=gated)
async def test_key(body: TestKeyReq, request: Request):
    """Checks the key (the user's, else the server's) with one tiny real model call."""
    c = _client_for(request, body.model)
    started = time.monotonic()
    ok = await service.ping(c)
    return TestKeyResp(
        ok=ok, provider=provider_for(request), model=c.model,
        keySource="user" if client_key(request) else "server", latencyMs=int((time.monotonic() - started) * 1000),
    )


@router.post("/resume/structure", response_model=Resume, dependencies=gated)
async def structure(body: StructureReq, request: Request):
    return await service.structure_resume(_client_for(request, body.model), body.resumeText)


@router.post("/jd/analyze", response_model=JD, dependencies=gated)
async def jd_analyze(body: JdReq, request: Request):
    return await service.analyze_jd(_client_for(request, body.model), body.jdText)


@router.post("/requirements/fit", response_model=Fit, dependencies=gated)
async def fit(body: FitReq, request: Request):
    return await service.requirements_fit(_client_for(request, body.model), body.resume, body.jd)


@router.post("/analyze", response_model=AnalyzeResp, dependencies=gated)
async def analyze(body: AnalyzeReq, request: Request):
    return await service.analyze(_client_for(request, body.model), body.resumeText, body.jdText)


@router.post("/fix/rewrite", response_model=RewriteResp, dependencies=gated)
async def rewrite(body: RewriteReq, request: Request):
    return await service.rewrite_with_guard(_client_for(request, body.model), body)



@router.post("/outreach", response_model=OutreachResp, dependencies=gated)
async def outreach(body: OutreachReq, request: Request):
    """Referral email + LinkedIn drafts. Drafts only: nothing is sent anywhere."""
    return await service.outreach(_client_for(request, body.model), body)
