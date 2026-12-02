"""FastAPI application. Run: uvicorn backend.main:app --reload"""
from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from config import get_settings
from backend.api.deps import unverified_rate_key
from backend.api import assistant, auth, calendar, deadlines, emails, settings as settings_api
from backend import legal
from backend.database.connection import get_engine, init_db
from backend.services.notification_service import start_scheduler, stop_scheduler
from backend.utils.logging_config import get_logger, request_id_var
from backend.utils.rate_limit import RateLimiter

log = get_logger("api")
VERSION = "1.1.0"
_PROBES = ("/api/health", "/api/ready")
# Content-Security-Policy for the web UI: only same-origin scripts, no inline script, no framing, and forms/links
# can only navigate to us or Google sign-in. Inline styles are allowed (React style props). Remote images are
# blocked, so an email can never load a tracking pixel in the UI.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; "
       "form-action 'self' https://accounts.google.com")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.validate_for_production()  # fail fast on unsafe production config
    init_db()
    start_scheduler()
    log.info("MailMind API %s started (environment=%s, mode=%s)", VERSION, settings.environment, settings.mode)
    yield
    stop_scheduler()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="MailMind AI API", version=VERSION, lifespan=lifespan,
                  description="Intelligent email, deadline and task management agent. Demo Mode needs no credentials.",
                  # Interactive docs are handy locally but advertise the attack surface in production.
                  docs_url="/docs" if settings.docs_enabled else None,
                  redoc_url="/redoc" if settings.docs_enabled else None,
                  openapi_url="/openapi.json" if settings.docs_enabled else None)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origin_list, allow_credentials=False,
                       allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
                       allow_headers=["Content-Type", "X-Session-Token", "X-Request-ID"],
                       expose_headers=["X-Request-ID", "Retry-After"])
    limiter = RateLimiter(settings.rate_limit_per_minute)

    @app.middleware("http")
    async def request_context(request: Request, call_next):  # noqa: ANN001
        rid = "".join(c for c in request.headers.get("X-Request-ID", "")[:64] if c.isalnum() or c in "-_") \
            or uuid.uuid4().hex[:16]
        token = request_id_var.set(rid)
        start = time.perf_counter()
        try:
            path = request.url.path
            # Authenticated requests are limited per user; anonymous ones per client IP. Run uvicorn with
            # --proxy-headers behind a reverse proxy so request.client is the real visitor, not the proxy.
            token_hdr = request.headers.get("X-Session-Token")
            key = (unverified_rate_key(token_hdr) if token_hdr else None) or \
                f"ip:{request.client.host if request.client else 'unknown'}"
            if path.startswith("/api/") and path not in _PROBES and not limiter.allow(key):
                response = JSONResponse(status_code=429, content={"detail": "Too many requests. Slow down."},
                                        headers={"Retry-After": "60"})
            else:
                response = await call_next(request)
            if path not in _PROBES:
                log.info("%s %s -> %s (%.0f ms)", request.method, path, response.status_code,
                         (time.perf_counter() - start) * 1000)
            response.headers["X-Request-ID"] = rid
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("X-Frame-Options", "DENY")
            response.headers.setdefault("Referrer-Policy", "no-referrer")
            if path.startswith("/assets/") and response.status_code == 200:
                # Vite puts a content hash in every asset name, so they can be cached forever.
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            else:
                response.headers.setdefault("Cache-Control", "no-store")  # may contain email content/tokens
            if not path.startswith(("/api/", "/docs", "/redoc", "/openapi.json")):
                response.headers.setdefault("Content-Security-Policy", CSP)
            if settings.is_production:
                response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
            return response
        finally:
            request_id_var.reset(token)

    for r in (auth.router, emails.router, deadlines.router, assistant.router, calendar.router, settings_api.router):
        app.include_router(r)
    app.include_router(legal.router)  # public /about, /privacy, /terms (before the SPA catch-all)

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):  # never leak internals or secrets
        log.exception("Unhandled API error on %s", request.url.path)
        return JSONResponse(status_code=500, content={"detail": "Internal error. See server logs.",
                                                      "request_id": request_id_var.get()})

    @app.get("/api/health", tags=["ops"])
    def health() -> dict:
        """Liveness: the process is up. Cheap; safe for frequent probes."""
        s = get_settings()
        return {"status": "ok", "version": VERSION, "mode": s.mode, "llm_provider": s.llm_provider}

    @app.get("/api/ready", tags=["ops"])
    def ready() -> JSONResponse:
        """Readiness: dependencies (database) are reachable."""
        try:
            with get_engine().connect() as conn:
                conn.execute(text("SELECT 1"))
        except Exception as exc:
            log.error("Readiness check failed: %s", type(exc).__name__)
            return JSONResponse(status_code=503, content={"status": "unavailable", "database": "error"})
        return JSONResponse(content={"status": "ready", "database": "ok"})

    _mount_web_ui(app)
    return app


def web_ui_dir():  # -> Optional[Path]
    d = get_settings().web_dist_dir
    return d if (d / "index.html").is_file() else None


def _mount_web_ui(app: FastAPI) -> None:
    """Serve the built single-page app at "/" (same origin as the API, so no CORS in production)."""
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    root = web_ui_dir()
    if root is None:
        return
    if (root / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=root / "assets"), name="assets")
    index = root / "index.html"
    root_resolved = root.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        candidate = (root / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(root_resolved):
            return FileResponse(candidate)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})  # SPA fallback


app = create_app()
