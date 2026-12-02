"""Deadline and task routes, including the "What should I do next?" ranking."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from backend.api.deps import current_service
from backend.services.app_service import MailMindService

router = APIRouter(prefix="/api", tags=["deadlines"])


@router.get("/deadlines")
def deadlines(window: Literal["upcoming", "today", "tomorrow", "week", "overdue", "completed", "verify", "all"] = "upcoming",
              svc: MailMindService = Depends(current_service)) -> list[dict]:
    return svc.deadlines(window)


@router.get("/deadlines/changes")
def changes(svc: MailMindService = Depends(current_service)) -> list[dict]:
    return svc.deadline_changes()


class DeadlineStatus(BaseModel):
    status: Literal["Pending", "Completed", "Dismissed"]


@router.patch("/deadlines/{deadline_id}")
def set_deadline(deadline_id: int, body: DeadlineStatus, svc: MailMindService = Depends(current_service)) -> dict:
    try:
        return svc.set_deadline_status(deadline_id, body.status)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/tasks")
def tasks(status: Optional[Literal["Pending", "Completed", "Dismissed"]] = None,
          svc: MailMindService = Depends(current_service)) -> list[dict]:
    return svc.tasks([status] if status else None)


@router.get("/tasks/ranked")
def ranked(svc: MailMindService = Depends(current_service)) -> dict:
    return svc.ranked_tasks()


class TaskUpdate(BaseModel):
    status: Optional[Literal["Pending", "Completed", "Dismissed"]] = None
    title: Optional[str] = Field(default=None, min_length=1, max_length=300)

    @field_validator("title")
    @classmethod
    def _title_not_blank(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.strip():
            raise ValueError("title must not be blank")
        return v.strip() if v is not None else v
    deadline: Optional[datetime] = None


@router.patch("/tasks/{task_id}")
def update_task(task_id: int, body: TaskUpdate, svc: MailMindService = Depends(current_service)) -> dict:
    try:
        return svc.update_task(task_id, body.status, body.title, body.deadline)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
