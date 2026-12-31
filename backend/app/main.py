import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .config import VERSION, Settings, get_settings
from .gemini import GeminiError
from .routes import HTTP_STATUS, ApiError, RateLimiter, error_response, router

log = logging.getLogger("ats")


def create_app(settings: Settings | None = None) -> FastAPI:
    s = settings or get_settings()
    app = FastAPI(title="ATS API", version=VERSION, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = s
    app.state.limiter = RateLimiter(s.RATE_LIMIT_PER_MINUTE)

    app.add_middleware(
        CORSMiddleware, allow_origins=s.CORS_ORIGINS, allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-LLM-Key"], max_age=600,
    )

    @app.middleware("http")
    async def limit_body(request: Request, call_next):
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > s.MAX_BODY_BYTES:
            return error_response("bad_request", "Request body is too large.", 413)
        return await call_next(request)

    @app.exception_handler(GeminiError)
    async def _gemini(_: Request, e: GeminiError):
        return error_response(e.kind, e.message, HTTP_STATUS.get(e.kind, 502))

    @app.exception_handler(ApiError)
    async def _api(_: Request, e: ApiError):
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
