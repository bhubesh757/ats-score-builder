import asyncio
import logging
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .config import VERSION, Settings, get_settings
from .gemini import GeminiError
from .routes import HTTP_STATUS, ApiError, RateLimiter, error_response, router, workspace
from .store import KeyBox, PostgresStore

# AI endpoints whose calls go to the usage log (metadata only: no text, no keys).
USAGE_PATHS = {"/api/llm/test", "/api/resume/structure", "/api/jd/analyze", "/api/requirements/fit",
               "/api/analyze", "/api/fix/rewrite", "/api/outreach"}

FIT_PATH = re.compile(r"^/api/jobradar/jobs/[^/]+/fit$")


def usage_endpoint(path: str) -> str | None:
    """The endpoint name to log usage under, or None for routes that make no AI calls."""
    if path in USAGE_PATHS:
        return path
    return "/api/jobradar/jobs/{id}/fit" if FIT_PATH.match(path) else None


log = logging.getLogger("ats")


def create_app(settings: Settings | None = None) -> FastAPI:
    s = settings or get_settings()
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if s.DATABASE_URL and getattr(app.state, "store", None) is None:
            app.state.store = await PostgresStore.connect(s.DATABASE_URL)
            log.info("storage: postgres")
        jr = getattr(app.state, "jobradar", None)
        if jr is not None:
            jr.store.recover_interrupted()
            from .jobradar.api import warm_job_checks
            warm = asyncio.create_task(asyncio.to_thread(warm_job_checks, jr))  # noqa: F841 - kept until shutdown
            if s.JOBRADAR_SCHEDULER:
                jr.scheduler.start()
        yield
        if jr is not None:
            await jr.scheduler.stop()
        st = getattr(app.state, "store", None)
        if st is not None:
            await st.close()

    app = FastAPI(title="ATS API", version=VERSION, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.settings = s
    app.state.store = None
    app.state.keybox = KeyBox(s.SETTINGS_SECRET)
    app.state.limiter = RateLimiter(s.RATE_LIMIT_PER_MINUTE)
    if s.JOBRADAR_ENABLED:
        from .jobradar.api import JobRadarState
        from .jobradar.runner import Runner
        from .jobradar.scheduler import Scheduler
        from .jobradar.store import Store

        jr_store = Store(s.JOBRADAR_DB_PATH)
        jr_runner = Runner(jr_store, s)
        app.state.jobradar = JobRadarState(jr_store, jr_runner, Scheduler(jr_store, jr_runner))

        async def saved_key():
            """The most recently saved key in Preferences, decrypted on the server; never logged or returned."""
            st = app.state.store
            for pid, model, enc in (await st.latest_keys() if st is not None else []):
                key = app.state.keybox.open(enc)  # None when it cannot be decrypted (e.g. SETTINGS_SECRET changed)
                if key:
                    return pid, model, key
            return None

        jr_runner.key_lookup = saved_key

    app.add_middleware(
        CORSMiddleware, allow_origins=s.CORS_ORIGINS, allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-LLM-Key", "X-LLM-Provider", "X-Workspace"], max_age=600,
        # Chrome Private Network Access: GitHub Pages (public) calling nova over Tailscale (100.x / ts.net).
        # Only answered for the allowed origins above.
        allow_private_network=True,
    )

    @app.middleware("http")
    async def limit_body(request: Request, call_next):
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > s.MAX_BODY_BYTES:
            return error_response("bad_request", "Request body is too large.", 413)
        return await call_next(request)

    @app.middleware("http")
    async def usage_log(request: Request, call_next):
        endpoint = usage_endpoint(request.url.path)
        if endpoint is None or request.method != "POST":
            return await call_next(request)
        started = time.monotonic()
        response = await call_next(request)
        st = getattr(app.state, "store", None)
        if st is not None:
            try:
                try:
                    ws = workspace(request)
                except ApiError:
                    ws = None
                await st.log_usage(
                    ws=ws, endpoint=endpoint, provider=getattr(request.state, "llm_provider", None),
                    model=getattr(request.state, "llm_model", None), status=response.status_code,
                    latency_ms=int((time.monotonic() - started) * 1000),
                    error_kind=getattr(request.state, "error_kind", None))
            except Exception as e:  # the log must never break a request
                log.warning("usage log failed type=%s", type(e).__name__)
        return response

    @app.exception_handler(GeminiError)
    async def _gemini(request: Request, e: GeminiError):
        request.state.error_kind = e.kind
        return error_response(e.kind, e.message, HTTP_STATUS.get(e.kind, 502))

    @app.exception_handler(ApiError)
    async def _api(request: Request, e: ApiError):
        request.state.error_kind = e.kind
        return error_response(e.kind, e.message, e.status, {"Retry-After": "60"} if e.status == 429 else None)

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: Request, e: RequestValidationError):
        # Build the message from locations and rule text only; never echo the submitted input.
        parts = [f"{'.'.join(str(x) for x in err['loc'][1:]) or 'body'}: {err['msg']}" for err in e.errors()[:5]]
        return error_response("bad_request", "Invalid request: " + "; ".join(parts), 422)

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, e: Exception):
        log.error("unhandled error type=%s", type(e).__name__)  # type only: messages may contain user data
        return error_response("server", "Unexpected server error.", 500)

    app.include_router(router)
    from .jobradar.api import router as jobradar_router

    app.include_router(jobradar_router)
    # Optional: serve the built frontend from the same origin (single-container deploy, e.g. on nova).
    if s.STATIC_DIR and Path(s.STATIC_DIR, "index.html").is_file():
        app.mount("/", StaticFiles(directory=s.STATIC_DIR, html=True), name="web")
    return app


app = create_app()
