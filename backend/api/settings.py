"""User preference routes."""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.api.deps import current_service
from backend.services.app_service import MailMindService

router = APIRouter(prefix="/api/settings", tags=["settings"])


class PreferencesUpdate(BaseModel):
    important_senders: Optional[list[str]] = Field(default=None, max_length=50)
    important_categories: Optional[list[str]] = Field(default=None, max_length=20)
    timezone: Optional[str] = Field(default=None, max_length=64)
    briefing_frequency: Optional[Literal["daily", "twice", "weekly", "off"]] = None
    notify_critical: Optional[bool] = None


@router.get("")
def get_preferences(svc: MailMindService = Depends(current_service)) -> dict:
    return svc.get_settings_view()


@router.patch("")
def update_preferences(body: PreferencesUpdate, svc: MailMindService = Depends(current_service)) -> dict:
    try:
        return svc.update_preferences(**body.model_dump(exclude_none=True))
    except Exception as exc:  # invalid timezone etc.
        raise HTTPException(status_code=400, detail=f"Invalid preference: {type(exc).__name__}") from exc
