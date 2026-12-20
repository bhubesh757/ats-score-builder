import asyncio
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from . import service
from .config import Settings
from .gemini import GeminiClient
from .schemas import (
    JD, AnalyzeReq, AnalyzeResp, Fit, FitReq, JdReq, Resume, RewriteReq, RewriteResp, StructureReq,
)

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


def _client_for(request: Request, model: str | None) -> GeminiClient:
    s = _settings(request)
    chosen = model or s.GEMINI_MODEL
    if chosen not in s.ALLOWED_MODELS:
        raise ApiError("bad_request", f'Model "{chosen}" is not allowed.', 400)
    return GeminiClient(
        s.GEMINI_API_KEY, chosen, base_url=s.GEMINI_BASE_URL, timeout=s.REQUEST_TIMEOUT,
        transport=getattr(request.app.state, "gemini_transport", None),
        sleep=getattr(request.app.state, "sleep", asyncio.sleep),
    )


@router.get("/health")
async def health(request: Request):
    return {"status": "ok", "configured": bool(_settings(request).GEMINI_API_KEY)}


gated = [Depends(rate_limit)]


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

