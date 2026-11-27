"""FastAPI application. Run: uvicorn backend.main:app --reload"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from config import get_settings
from backend.api import assistant, auth, calendar, deadlines, emails
from backend.database.connection import init_db
from backend.services.notification_service import start_scheduler, stop_scheduler
from backend.utils.logging_config import get_logger

log = get_logger("api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    start_scheduler()
    yield
    stop_scheduler()


app = FastAPI(title="MailMind AI API", version="1.0.0", lifespan=lifespan,
              description="Intelligent email, deadline and task management agent. Demo Mode needs no credentials.")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:8501"], allow_methods=["*"], allow_headers=["*"])
for r in (auth.router, emails.router, deadlines.router, assistant.router, calendar.router):
    app.include_router(r)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):  # never leak internals or secrets
    log.exception("Unhandled API error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal error. See server logs."})


@app.get("/api/health")
def health() -> dict:
    s = get_settings()
    return {"status": "ok", "mode": s.mode, "llm_provider": s.llm_provider}
