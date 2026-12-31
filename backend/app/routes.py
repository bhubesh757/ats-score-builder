import asyncio
import re
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from . import service
from .config import VERSION, Settings
from .store import LEGACY_KEY_PROVIDER, Store, hint, workspace_id
from .llm import FallbackLLM, LLMClient, make_client, openrouter_model, provider_configured
from .providers import (
    ModelCache, Provider, active_providers, fetch_live_models, get_provider, make_provider_client, server_base_url,
    server_default_model, server_key, server_usable,
)
from .schemas import (
    JD, AnalyzeReq, AnalyzeResp, Fit, FitReq, JdReq, OutreachReq, OutreachResp, Resume, RewriteReq, RewriteResp,
    PackIn, SettingsIn, StructureReq, TestKeyReq, TestKeyResp,
)

KEY_HEADER = "X-LLM-Key"
WS_HEADER = "X-Workspace"
PROVIDER_HEADER = "X-LLM-Provider"
_WS_RE = re.compile(r"^[A-Za-z0-9_\-]{32,128}$")
_KEY_RE = re.compile(r"^[\x21-\x7e]{8,300}$")  # printable ASCII, no whitespace
MODEL_RE = re.compile(r"^[A-Za-z0-9._:/@-]{1,120}$")
_model_cache = ModelCache()

router = APIRouter(prefix="/api")

HTTP_STATUS = {
    "no_key": 503, "auth": 502, "quota": 429, "server": 502, "network": 502, "timeout": 504,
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


def _bad_key(label: str = "OpenRouter", prefix: str = "sk-or-") -> ApiError:
    tail = f" ({prefix}...)" if prefix else ""
    return ApiError("auth", f"That API key does not look valid. Paste the whole {label} key{tail}.", 400)


def client_key(request: Request, p: Provider | None = None) -> str | None:
    """The user's own key from the X-LLM-Key header: used for this request only, never stored or logged."""
    key = request.headers.get(KEY_HEADER, "").strip()
    if not key:
        return None
    if not _settings(request).ALLOW_CLIENT_KEYS:
        raise ApiError("bad_request", "This server does not accept user API keys.", 400)
    if not _KEY_RE.match(key):
        raise _bad_key(*((p.label, p.key_prefix) if p else ()))
    return key


def chosen_provider(request: Request) -> Provider | None:
    """The provider from the X-LLM-Provider header; None when the header is absent (legacy clients)."""
    pid = request.headers.get(PROVIDER_HEADER, "").strip()
    if not pid:
        return None
    p = get_provider(_settings(request), pid.lower())
    if p is None:
        raise ApiError("bad_request", f"Unknown AI provider \"{pid[:40]}\".", 400)
    return p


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


async def saved_key(request: Request, provider: str) -> str | None:
    ws = workspace(request)
    st = getattr(request.app.state, "store", None)
    if ws and st is not None:
        return request.app.state.keybox.open(await st.get_key_enc(ws, provider))
    return None


async def resolve_key(request: Request, p: Provider | None = None) -> tuple[str | None, str]:
    """(key, source): the header key, else the key saved for this workspace (for provider p, or OpenRouter for
    legacy clients), else (None, "server"): the caller decides whether the server can serve it."""
    key = client_key(request, p)
    if key:
        return key, "user"
    saved = await saved_key(request, p.id if p else LEGACY_KEY_PROVIDER)
    if saved:
        return saved, "saved"
    return None, "server"


def _transport(request: Request):
    return getattr(request.app.state, "gemini_transport", None)


def _check_model(s: Settings, p: Provider, model: str, source: str) -> None:
    if not MODEL_RE.match(model):
        raise ApiError("bad_request", "That model id is not valid.", 400)
    if source != "server" or not p.needs_key:
        return  # the user's own key (they pay) or a keyless local server: any well-formed id
    if p.id in ("gemini", "openrouter"):
        ok = model.removeprefix("google/") in s.ALLOWED_MODELS
    else:
        ok = model in {i for i, _ in p.models} | {server_default_model(s, p)}
    if not ok:
        raise ApiError("bad_request", f'Model "{model}" is not allowed with the server\'s key. Add your own key to use it.', 400)


async def _client_for_provider(request: Request, p: Provider, model: str | None) -> LLMClient:
    s = _settings(request)
    key, source = await resolve_key(request, p)
    request.state.key_source = source
    base_url = None
    if source == "server":
        if not server_usable(s, p):
            raise ApiError("no_key", f"No API key for {p.label}. Add your {p.label} key in Preferences, then test it.", 503)
        key, base_url = server_key(s, p), server_base_url(s, p)
    chosen = (model or "").strip() or (server_default_model(s, p) if source == "server" else p.default_model)
    if p.kind == "mock":
        chosen = "mock"
    _check_model(s, p, chosen, source)
    if p.id == "openrouter":
        chosen = openrouter_model(chosen)
    elif p.kind == "gemini":
        chosen = chosen.removeprefix("google/").removeprefix("models/")
    sleep = getattr(request.app.state, "sleep", asyncio.sleep)
    request.state.llm_provider = p.id
    request.state.llm_model = chosen
    backups = [m for m in p.fallback_models if m != chosen][: s.MAX_FALLBACKS] if s.MODEL_FALLBACK else []
    if source == "server":  # the server's key stays within its allowlist
        backups = [m for m in backups if _model_ok(s, p, m, source)]
    if not backups:
        return make_provider_client(s, p, chosen, key or "", base_url=base_url, transport=_transport(request), sleep=sleep)
    quick = s.model_copy(update={"REQUEST_TIMEOUT": min(s.REQUEST_TIMEOUT, s.FALLBACK_TIMEOUT)})
    clients = [make_provider_client(quick, p, chosen, key or "", base_url=base_url, transport=_transport(request), sleep=sleep)]
    for i, m in enumerate(backups):
        last = i == len(backups) - 1
        clients.append(make_provider_client(s if last else quick, p, m, key or "", base_url=base_url,
                                            transport=_transport(request), sleep=sleep))

    def switched(model: str) -> None:
        request.state.llm_model = model

    return FallbackLLM(clients, on_switch=switched)


def _model_ok(s: Settings, p: Provider, model: str, source: str) -> bool:
    try:
        _check_model(s, p, model, source)
        return True
    except ApiError:
        return False


async def _client_for(request: Request, model: str | None) -> LLMClient:
    p = chosen_provider(request)
    if p is not None:
        return await _client_for_provider(request, p, model)
    # Legacy clients (no X-LLM-Provider): a header or saved key means OpenRouter, else the server's provider.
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
        transport=_transport(request),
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
        "providers": [p.id for p in active_providers(s)],
    }


gated = [Depends(rate_limit)]


# ---------- providers and their models ----------

@router.get("/providers")
async def providers(request: Request):
    s = _settings(request)
    return {"providers": [p.public(server_key=server_usable(s, p)) for p in active_providers(s)],
            "defaultProvider": s.LLM_PROVIDER}


@router.get("/providers/{pid}/models", dependencies=gated)
async def provider_models(pid: str, request: Request):
    """The provider's live model list (cached ~10 min per provider and key), else the curated static list."""
    s = _settings(request)
    p = get_provider(s, pid.strip().lower())
    if p is None:
        raise ApiError("bad_request", f"Unknown AI provider \"{pid[:40]}\".", 400)
    if p.kind == "mock":
        return {"models": p.static_models(), "source": "static"}
    key, source = await resolve_key(request, p)
    base_url = None
    if source == "server":
        key = server_key(s, p) or None
        base_url = server_base_url(s, p) if key or not p.needs_key else None
    cache_key = "" if p.id == "openrouter" else key or ""  # OpenRouter's catalogue is public: one shared entry
    rows = _model_cache.get(p.id, cache_key) if p.id != "ollama" else None
    if rows is None and (key or not p.needs_key or p.id == "openrouter"):
        rows = await fetch_live_models(s, p, key or "", base_url=base_url, transport=_transport(request))
        if rows is not None and p.id != "ollama":
            _model_cache.put(p.id, cache_key, rows)
    if rows:
        return {"models": rows, "source": "live"}
    return {"models": p.static_models(), "source": "static"}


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

def _settings_view(s: Settings, raw: dict) -> dict:
    hints: dict = raw.get("hints") or {}
    ids = [p.id for p in active_providers(s)]
    keys = {pid: {"hasKey": pid in hints, "keyHint": hints.get(pid)} for pid in ids}
    top = raw.get("provider") or LEGACY_KEY_PROVIDER
    return {"provider": raw.get("provider"), "model": raw.get("model"), "target": raw.get("target"), "keys": keys,
            "hasKey": top in hints, "keyHint": hints.get(top)}


@router.get("/settings")
async def get_user_settings(request: Request):
    return _settings_view(_settings(request), await store_of(request).get_settings(workspace(request, required=True)))


@router.put("/settings", dependencies=gated)
async def put_user_settings(body: SettingsIn, request: Request):
    """Saves provider, model and target. keys: {providerId: key} sets a key (encrypted at rest), "" removes it;
    providers left out keep theirs. Legacy apiKey is the key for `provider` (or OpenRouter)."""
    st, ws, s = store_of(request), workspace(request, required=True), _settings(request)
    known = {p.id: p for p in active_providers(s)}
    provider = body.provider.strip().lower() if body.provider is not None else None
    if provider is not None and provider not in known:
        raise ApiError("bad_request", f'Unknown AI provider "{body.provider[:40]}".', 400)
    if body.model is not None:
        effective = provider or (await st.get_settings(ws)).get("provider")
        if effective is None:  # legacy client: the model is for the server's Gemini/OpenRouter list
            if body.model.removeprefix("google/") not in s.ALLOWED_MODELS:
                raise ApiError("bad_request", f'Model "{body.model}" is not allowed.', 400)
        elif not MODEL_RE.match(body.model):
            raise ApiError("bad_request", "That model id is not valid.", 400)
    raw_keys: dict[str, str] = {}
    for pid, key in (body.keys or {}).items():
        pid = pid.strip().lower()
        if pid not in known:
            raise ApiError("bad_request", f'Unknown AI provider "{pid[:40]}".', 400)
        raw_keys[pid] = key
    if body.apiKey is not None:
        raw_keys.setdefault(provider or LEGACY_KEY_PROVIDER, body.apiKey)
    updates: dict[str, tuple[str, str] | None] = {}
    box = request.app.state.keybox
    for pid, key in raw_keys.items():
        key = key.strip()
        if not key:
            updates[pid] = None
            continue
        if not _KEY_RE.match(key):
            raise _bad_key(known[pid].label, known[pid].key_prefix)
        if not box.enabled:
            raise ApiError("storage_disabled", "This server cannot store keys (no SETTINGS_SECRET).", 503)
        updates[pid] = (box.seal(key), hint(key))
    await st.put_settings(ws, provider=provider, model=body.model, target=body.target, keys=updates)
    return _settings_view(s, await st.get_settings(ws))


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
