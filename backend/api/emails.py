"""Email routes: sync, list/search, details, security dashboard, user corrections, summaries, briefings."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.api.deps import current_service, date_range
from backend.services.app_service import MailMindService

router = APIRouter(prefix="/api/emails", tags=["emails"])


class Correction(BaseModel):
    category: Optional[str] = None
    security: Optional[Literal["Spam", "Phishing", "Promotional", "Legitimate"]] = None


@router.post("/sync")
def sync(svc: MailMindService = Depends(current_service)) -> dict:
    return svc.synchronize_inbox()


@router.get("")
def list_emails(search: Optional[str] = Query(None, max_length=200), category: Optional[list[str]] = Query(None),
                priority: Optional[list[str]] = Query(None), sender: Optional[str] = Query(None, max_length=200),
                date_from: Optional[datetime] = None, date_to: Optional[datetime] = None,
                limit: int = Query(200, ge=1, le=1000), offset: int = Query(0, ge=0),
                svc: MailMindService = Depends(current_service)) -> list[dict]:
    date_from, date_to = date_range(date_from, date_to)
    return svc.emails(categories=category, priorities=priority, sender=sender, search=search, date_from=date_from,
                      date_to=date_to, limit=limit, offset=offset)


@router.get("/important")
def important(svc: MailMindService = Depends(current_service)) -> list[dict]:
    return svc.important_emails()


@router.get("/security")
def security_overview(svc: MailMindService = Depends(current_service)) -> dict:
    return svc.security_overview()


@router.get("/dashboard")
def dashboard(svc: MailMindService = Depends(current_service)) -> dict:
    return svc.dashboard()


@router.get("/briefing")
def briefing(kind: Literal["morning", "evening", "weekly"] = "morning", svc: MailMindService = Depends(current_service)) -> dict:
    return svc.briefing(kind)


@router.get("/summary")
def summary(date_from: Optional[datetime] = None, date_to: Optional[datetime] = None, category: Optional[str] = None,
            svc: MailMindService = Depends(current_service)) -> dict:
    date_from, date_to = date_range(date_from, date_to)
    return svc.summarize(date_from, date_to, category)


@router.get("/unanswered")
def unanswered(svc: MailMindService = Depends(current_service)) -> list[dict]:
    return svc.unanswered()


@router.get("/senders")
def senders(svc: MailMindService = Depends(current_service)) -> list[str]:
    return svc.senders()


@router.get("/{email_id}")
def email_detail(email_id: int, svc: MailMindService = Depends(current_service)) -> dict:
    d = svc.email_detail(email_id)
    if d is None:
        raise HTTPException(status_code=404, detail="Email not found")
    return d


class EmailPatch(BaseModel):
    is_read: bool


@router.patch("/{email_id}")
def patch_email(email_id: int, body: EmailPatch, svc: MailMindService = Depends(current_service)) -> dict:
    try:
        return svc.set_read(email_id, body.is_read)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/{email_id}/correct")
def correct(email_id: int, body: Correction, svc: MailMindService = Depends(current_service)) -> dict:
    try:
        return svc.correct_email(email_id, body.category, body.security)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class DraftRequest(BaseModel):
    intent: Literal["professional", "accept", "clarify", "follow_up", "decline", "summary"] = "professional"
    instructions: str = Field(default="", max_length=1000)


@router.post("/{email_id}/draft-reply")
def draft(email_id: int, body: DraftRequest, svc: MailMindService = Depends(current_service)) -> dict:
    try:
        return svc.draft_reply(email_id, body.intent, body.instructions)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
