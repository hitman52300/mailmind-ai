"""Pydantic schemas for deadline and action-item extraction."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

ACTION_TYPES = ["Submission", "Registration", "Payment", "Attendance", "Preparation", "Reply", "Document", "Review", "Other"]
DeadlineKind = Literal["deadline", "event"]


class ExtractedDeadline(BaseModel):
    title: str = Field(min_length=2, max_length=300)
    description: str = ""
    deadline: Optional[datetime] = None  # ISO-8601, timezone-aware, or null when unknown
    all_day: bool = False
    kind: DeadlineKind = "deadline"
    deadline_type: str = "other"
    source_email_id: str
    priority: str = "Medium"
    category: str = ""
    confidence: float = Field(ge=0, le=1)
    action_required: bool = True
    evidence: str = Field(min_length=1)
    needs_verification: bool = False
    verification_reason: str = ""
    change_type: Optional[str] = None  # extended|postponed|preponed|rescheduled|cancelled|updated
    topic_key: str = ""


class ExtractedTask(BaseModel):
    task_id: Optional[str] = None
    title: str = Field(min_length=2, max_length=300)
    description: str = ""
    source_email_id: str
    priority: str = "Medium"
    deadline: Optional[datetime] = None
    status: Literal["Pending", "Completed", "Dismissed"] = "Pending"
    action_type: str = "Other"
    mandatory: bool = True
    reason: str = ""
    confidence: float = Field(ge=0, le=1)
    evidence: str = Field(min_length=1)

    @field_validator("action_type")
    @classmethod
    def _type(cls, v: str) -> str:
        return v if v in ACTION_TYPES else "Other"


class LLMDeadlineItem(BaseModel):
    """Shape the LLM must return; validated and then checked against the email text."""

    title: str
    description: str = ""
    deadline: Optional[str] = None
    kind: DeadlineKind = "deadline"
    deadline_type: str = "other"
    confidence: float = Field(ge=0, le=1)
    action_required: bool = True
    evidence: str
    needs_verification: bool = False


class LLMDeadlineOutput(BaseModel):
    items: list[LLMDeadlineItem] = Field(default_factory=list)
