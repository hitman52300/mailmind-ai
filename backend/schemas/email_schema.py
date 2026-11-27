"""Pydantic schemas for emails, classification, importance and security analysis."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator


class Category(str, Enum):
    ACADEMIC = "Academic"
    EXAMINATION = "Examination"
    ASSIGNMENT = "Assignment"
    PLACEMENT = "Placement and Internship"
    NOTICE = "College Notices"
    EVENTS = "Meetings and Events"
    ADMIN = "Administrative"
    PERSONAL = "Personal"
    PROMOTIONAL = "Promotional"
    SPAM = "Spam or Unimportant"


CATEGORIES = [c.value for c in Category]
PRIORITIES = ["Critical", "High", "Medium", "Low"]
SECURITY_LABELS = ["Spam", "Phishing", "Promotional", "Legitimate"]


class Attachment(BaseModel):
    filename: str
    mime_type: str = "application/octet-stream"
    size: int = 0
    attachment_id: Optional[str] = None  # Gmail attachment id; content is never auto-downloaded


class RawEmail(BaseModel):
    """Provider-independent email as fetched from Gmail or the demo dataset."""

    message_id: str = Field(min_length=1, max_length=128)
    thread_id: str = ""
    subject: str = ""
    sender: str = ""
    to: str = ""
    received_at: datetime
    body_text: str = ""
    body_html: str = ""
    attachments: list[Attachment] = Field(default_factory=list)
    is_read: bool = False
    is_replied: bool = False
    is_demo: bool = False

    @field_validator("received_at")
    @classmethod
    def _aware(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("received_at must be timezone-aware")
        return v


class ClassificationResult(BaseModel):
    category: str
    confidence: float = Field(ge=0, le=1)
    explanation: str
    scores: dict[str, float] = Field(default_factory=dict)
    method: str = "hybrid-rules"


class ImportanceResult(BaseModel):
    score: int = Field(ge=0, le=100)
    priority: str
    level: str  # Critical|High|Medium|Low|Spam/Suspicious
    reasons: list[str]
    factors: dict[str, float]
    required_action: str = ""
    needs_reply: bool = False


class SecurityResult(BaseModel):
    email_id: str
    classification: str  # Spam|Phishing|Promotional|Legitimate low priority|Important|Critical
    label: str  # Spam|Phishing|Promotional|Legitimate (stored label)
    spam_probability: float = Field(ge=0, le=1)
    risk_level: str  # None|Low|Medium|High
    reasons: list[str]
    indicators: dict[str, list[str]] = Field(default_factory=dict)
    recommended_action: str
    confidence: float = Field(ge=0, le=1)
    disclaimer: str = "Automated checks can miss threats; this is not a guarantee that an email is safe."


class LLMClassification(BaseModel):
    """Structured output expected from the LLM when it is used to refine classification."""

    category: str
    confidence: float = Field(ge=0, le=1)
    explanation: str = Field(max_length=500)

    @field_validator("category")
    @classmethod
    def _valid(cls, v: str) -> str:
        if v not in CATEGORIES:
            raise ValueError(f"unknown category {v}")
        return v
