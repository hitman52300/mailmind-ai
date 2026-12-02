"""Calendar routes: preview -> explicit confirmation -> create (or keep locally / .ics)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from backend.api.deps import current_service
from backend.services.app_service import MailMindService
from backend.services.calendar_service import CalendarError

router = APIRouter(prefix="/api/calendar", tags=["calendar"])


@router.get("")
def items(svc: MailMindService = Depends(current_service)) -> list[dict]:
    """All dated deadlines/events, for a calendar view."""
    return svc.calendar_items()


@router.post("/{deadline_id}/prepare")
def prepare(deadline_id: int, svc: MailMindService = Depends(current_service)) -> dict:
    try:
        return svc.calendar_prepare(deadline_id)
    except CalendarError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class Confirm(BaseModel):
    confirmation_token: str


@router.post("/{deadline_id}/confirm")
def confirm(deadline_id: int, body: Confirm, svc: MailMindService = Depends(current_service)) -> dict:
    try:
        return svc.calendar_confirm(deadline_id, body.confirmation_token)
    except CalendarError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/{deadline_id}/ics")
def ics(deadline_id: int, svc: MailMindService = Depends(current_service)) -> Response:
    try:
        return Response(svc.ics(deadline_id), media_type="text/calendar",
                        headers={"Content-Disposition": f"attachment; filename=deadline-{deadline_id}.ics"})
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
