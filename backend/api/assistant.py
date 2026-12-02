"""AI assistant route (agent + RAG) and agent logs."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from backend.api.deps import current_service
from backend.services.app_service import MailMindService

router = APIRouter(prefix="/api/assistant", tags=["assistant"])


class Ask(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    session_id: str = Field(default="api", max_length=64, pattern=r"^[A-Za-z0-9_\-]+$")


@router.post("/ask")
def ask(body: Ask, svc: MailMindService = Depends(current_service)) -> dict:
    return svc.ask(body.question, body.session_id)


@router.get("/history")
def history(session_id: str = Query("api", max_length=64, pattern=r"^[A-Za-z0-9_\-]+$"),
            svc: MailMindService = Depends(current_service)) -> list[dict]:
    return svc.chat_history(session_id)


@router.get("/search")
def search(q: str = Query(..., min_length=1, max_length=500), svc: MailMindService = Depends(current_service)) -> list[dict]:
    return svc.search(q[:500])


@router.get("/logs")
def logs(svc: MailMindService = Depends(current_service)) -> list[dict]:
    return svc.agent_logs()
