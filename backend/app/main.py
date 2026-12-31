import logging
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

log = logging.getLogger("ats")


def create_app(settings: Settings | None = None) -> FastAPI:
    s = settings or get_settings()
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if s.DATABASE_URL and getattr(app.state, "store", None) is None:
            app.state.store = await PostgresStore.connect(s.DATABASE_URL)
            log.info("storage: postgres")
        yield
        st = getattr(app.state, "store", None)
        if st is not None:
            await st.close()

    app = FastAPI(title="ATS API", version=VERSION, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.settings = s
    app.state.store = None
    app.state.keybox = KeyBox(s.SETTINGS_SECRET)
    app.state.limiter = RateLimiter(s.RATE_LIMIT_PER_MINUTE)

    app.add_middleware(
        CORSMiddleware, allow_origins=s.CORS_ORIGINS, allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-LLM-Key", "X-Workspace"], max_age=600,
    )

    @app.middleware("http")
    async def private_network(request: Request, call_next):
        """Chrome's Private Network Access: a public page (GitHub Pages) calling nova over Tailscale (100.x / ts.net)
        sends a preflight with Access-Control-Request-Private-Network; allow it for the allowed origins only."""
        response = await call_next(request)
        if (request.method == "OPTIONS" and request.headers.get("access-control-request-private-network") == "true"
                and request.headers.get("origin") in s.CORS_ORIGINS):
            response.headers["Access-Control-Allow-Private-Network"] = "true"
        return response

    @app.middleware("http")
    async def limit_body(request: Request, call_next):
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > s.MAX_BODY_BYTES:
            return error_response("bad_request", "Request body is too large.", 413)
        return await call_next(request)

    @app.middleware("http")
    async def usage_log(request: Request, call_next):
        if request.url.path not in USAGE_PATHS or request.method != "POST":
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
                    ws=ws, endpoint=request.url.path, provider=getattr(request.state, "llm_provider", None),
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
    # Optional: serve the built frontend from the same origin (single-container deploy, e.g. on nova).
    if s.STATIC_DIR and Path(s.STATIC_DIR, "index.html").is_file():
        app.mount("/", StaticFiles(directory=s.STATIC_DIR, html=True), name="web")
    return app


app = create_app()
