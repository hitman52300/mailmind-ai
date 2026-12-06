"""SQLAlchemy ORM models.

Every user-owned table carries ``user_id`` with a foreign key, and every query in
``repository.py`` filters by it (per-user data isolation). Datetimes are stored
as UTC and returned timezone-aware.
"""
from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import (
    JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, TypeDecorator, UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class UTCDateTime(TypeDecorator):
    """Stores aware datetimes as naive UTC and returns aware UTC datetimes."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: Optional[datetime], dialect):  # noqa: ANN001
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Naive datetimes are not allowed; pass a timezone-aware datetime")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value: Optional[datetime], dialect):  # noqa: ANN001
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    mode: Mapped[str] = mapped_column(String(10), default="demo")
    # Bumped on "log out everywhere"; session tokens carrying an older value are rejected.
    session_epoch: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Random per-account value carried in session tokens. A token for a deleted account can never match a
    # new account, even if the database hands out the same numeric id again (SQLite reuses rowids).
    session_salt: Mapped[str] = mapped_column(String(32), default=lambda: secrets.token_hex(8), server_default="")
    # Supabase Auth user id (UUID) when the account signs in with Supabase; None for Google-only/demo accounts.
    supabase_user_id: Mapped[Optional[str]] = mapped_column(String(64), unique=True, nullable=True)
    # The Gmail address whose mail this account reads (can differ from the login email).
    gmail_address: Mapped[Optional[str]] = mapped_column(String(320), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class OAuthToken(Base):
    __tablename__ = "oauth_tokens"
    __table_args__ = (UniqueConstraint("user_id", "provider", name="uq_token_user_provider"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(40))  # "google"
    encrypted_token: Mapped[str] = mapped_column(Text)  # Fernet-encrypted JSON, never plain text
    scopes: Mapped[list[Any]] = mapped_column(JSON, default=list)
    expires_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class OAuthState(Base):
    """Pending Google sign-in. Stored in the database (not process memory) so the callback works
    after a restart and when several workers or containers serve the app. Rows are single-use and expire."""
    __tablename__ = "oauth_states"
    state: Mapped[str] = mapped_column(String(128), primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    code_verifier: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    redirect_uri: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class Email(Base):
    __tablename__ = "emails"
    __table_args__ = (
        UniqueConstraint("user_id", "gmail_message_id", name="uq_email_user_msg"),
        Index("ix_email_user_received", "user_id", "received_at"),
        Index("ix_email_user_priority", "user_id", "priority"),
        Index("ix_email_user_category", "user_id", "category"),
        Index("ix_email_user_hash", "user_id", "content_hash"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    gmail_message_id: Mapped[str] = mapped_column(String(128))
    thread_id: Mapped[str] = mapped_column(String(128), default="")
    subject: Mapped[str] = mapped_column(String(998), default="")
    sender: Mapped[str] = mapped_column(String(400), default="")
    sender_domain: Mapped[str] = mapped_column(String(255), default="", index=True)
    recipient: Mapped[str] = mapped_column(String(1000), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    snippet: Mapped[str] = mapped_column(String(400), default="")
    received_at: Mapped[datetime] = mapped_column(UTCDateTime)
    attachments: Mapped[list[Any]] = mapped_column(JSON, default=list)
    links: Mapped[list[Any]] = mapped_column(JSON, default=list)
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    is_replied: Mapped[bool] = mapped_column(Boolean, default=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    is_duplicate_of: Mapped[Optional[int]] = mapped_column(ForeignKey("emails.id"), nullable=True)

    # classification
    category: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    category_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    classification_reason: Mapped[str] = mapped_column(Text, default="")
    user_category_override: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)

    # importance
    priority: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    importance_score: Mapped[int] = mapped_column(Integer, default=0)
    importance_reasons: Mapped[list[Any]] = mapped_column(JSON, default=list)
    importance_factors: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    required_action: Mapped[str] = mapped_column(Text, default="")
    needs_reply: Mapped[bool] = mapped_column(Boolean, default=False)
    summary: Mapped[str] = mapped_column(Text, default="")

    # security
    security_label: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    spam_probability: Mapped[float] = mapped_column(Float, default=0.0)
    risk_level: Mapped[str] = mapped_column(String(20), default="None")
    security_reasons: Mapped[list[Any]] = mapped_column(JSON, default=list)
    security_recommendation: Mapped[str] = mapped_column(Text, default="")
    security_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    user_security_override: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)

    processing_status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|processed|failed
    processing_error: Mapped[str] = mapped_column(Text, default="")
    processed_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    deadlines: Mapped[list["Deadline"]] = relationship(back_populates="email", cascade="all, delete-orphan",
                                                       foreign_keys="Deadline.email_id")

    @property
    def effective_category(self) -> Optional[str]:
        return self.user_category_override or self.category

    @property
    def effective_security(self) -> Optional[str]:
        return self.user_security_override or self.security_label


class Deadline(Base):
    __tablename__ = "deadlines"
    __table_args__ = (
        UniqueConstraint("user_id", "dedupe_key", name="uq_deadline_user_key"),
        Index("ix_deadline_user_due", "user_id", "deadline"),
        Index("ix_deadline_user_status", "user_id", "status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    email_id: Mapped[int] = mapped_column(ForeignKey("emails.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    deadline: Mapped[Optional[datetime]] = mapped_column(UTCDateTime, nullable=True)
    all_day: Mapped[bool] = mapped_column(Boolean, default=False)
    kind: Mapped[str] = mapped_column(String(20), default="deadline")  # deadline | event
    deadline_type: Mapped[str] = mapped_column(String(40), default="other")
    priority: Mapped[str] = mapped_column(String(20), default="Medium")
    category: Mapped[str] = mapped_column(String(60), default="")
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    evidence: Mapped[str] = mapped_column(Text, default="")
    action_required: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(20), default="Pending")  # Pending|Completed|Dismissed|Superseded|Cancelled
    needs_verification: Mapped[bool] = mapped_column(Boolean, default=False)
    verification_reason: Mapped[str] = mapped_column(Text, default="")
    topic_key: Mapped[str] = mapped_column(String(200), default="")
    change_type: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    supersedes_id: Mapped[Optional[int]] = mapped_column(ForeignKey("deadlines.id"), nullable=True)
    extractor: Mapped[str] = mapped_column(String(20), default="rules")
    dedupe_key: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)

    email: Mapped[Email] = relationship(back_populates="deadlines", foreign_keys=[email_id])


class DeadlineChange(Base):
    """Audit trail: a deadline is never silently overwritten."""

    __tablename__ = "deadline_changes"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    old_deadline_id: Mapped[int] = mapped_column(ForeignKey("deadlines.id", ondelete="CASCADE"))
    new_deadline_id: Mapped[Optional[int]] = mapped_column(ForeignKey("deadlines.id", ondelete="CASCADE"), nullable=True)
    change_type: Mapped[str] = mapped_column(String(20))  # extended|postponed|preponed|rescheduled|cancelled|conflict
    old_value: Mapped[Optional[datetime]] = mapped_column(UTCDateTime, nullable=True)
    new_value: Mapped[Optional[datetime]] = mapped_column(UTCDateTime, nullable=True)
    source_email_id: Mapped[int] = mapped_column(ForeignKey("emails.id", ondelete="CASCADE"))
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (
        UniqueConstraint("user_id", "dedupe_key", name="uq_task_user_key"),
        Index("ix_task_user_status", "user_id", "status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    email_id: Mapped[int] = mapped_column(ForeignKey("emails.id", ondelete="CASCADE"), index=True)
    deadline_id: Mapped[Optional[int]] = mapped_column(ForeignKey("deadlines.id", ondelete="SET NULL"), nullable=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    action_type: Mapped[str] = mapped_column(String(30), default="Other")
    mandatory: Mapped[bool] = mapped_column(Boolean, default=True)
    deadline: Mapped[Optional[datetime]] = mapped_column(UTCDateTime, nullable=True)
    priority: Mapped[str] = mapped_column(String(20), default="Medium")
    status: Mapped[str] = mapped_column(String(20), default="Pending")  # Pending|Completed|Dismissed
    reason: Mapped[str] = mapped_column(Text, default="")
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    evidence: Mapped[str] = mapped_column(Text, default="")
    completed_evidence: Mapped[str] = mapped_column(Text, default="")
    source_email_ids: Mapped[list[Any]] = mapped_column(JSON, default=list)
    dedupe_key: Mapped[str] = mapped_column(String(300))
    user_edited: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class EmailChunk(Base):
    __tablename__ = "email_chunks"
    __table_args__ = (UniqueConstraint("email_id", "chunk_index", name="uq_chunk_email_idx"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    email_id: Mapped[int] = mapped_column(ForeignKey("emails.id", ondelete="CASCADE"), index=True)
    chunk_index: Mapped[int] = mapped_column(Integer)
    chunk_text: Mapped[str] = mapped_column(Text)
    chunk_metadata: Mapped[dict[str, Any]] = mapped_column("metadata", JSON, default=dict)
    embedding_reference: Mapped[str] = mapped_column(String(200), default="")


class CalendarEvent(Base):
    __tablename__ = "calendar_events"
    __table_args__ = (UniqueConstraint("user_id", "deadline_id", name="uq_cal_user_deadline"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    deadline_id: Mapped[int] = mapped_column(ForeignKey("deadlines.id", ondelete="CASCADE"))
    google_event_id: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="pending_confirmation")  # pending_confirmation|created|failed|local_only
    confirmation_token: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class AgentLog(Base):
    __tablename__ = "agent_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    session_id: Mapped[str] = mapped_column(String(64), default="")
    task: Mapped[str] = mapped_column(Text, default="")
    tool_name: Mapped[str] = mapped_column(String(80))
    arguments: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20))  # success|error|rejected
    execution_time: Mapped[float] = mapped_column(Float, default=0.0)  # milliseconds
    error_message: Mapped[str] = mapped_column(Text, default="")
    result_summary: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class SyncState(Base):
    __tablename__ = "sync_state"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    last_history_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    last_sync_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="never")  # never|running|ok|error
    started_at: Mapped[Optional[datetime]] = mapped_column(UTCDateTime, nullable=True)  # sync lock timestamp
    error: Mapped[str] = mapped_column(Text, default="")
    emails_fetched: Mapped[int] = mapped_column(Integer, default=0)
    emails_skipped: Mapped[int] = mapped_column(Integer, default=0)


class UserPreference(Base):
    __tablename__ = "user_preferences"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    important_senders: Mapped[list[Any]] = mapped_column(JSON, default=list)
    important_categories: Mapped[list[Any]] = mapped_column(JSON, default=list)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata")
    briefing_frequency: Mapped[str] = mapped_column(String(20), default="daily")  # daily|twice|weekly|off
    notify_critical: Mapped[bool] = mapped_column(Boolean, default=True)
    calendar_enabled: Mapped[bool] = mapped_column(Boolean, default=False)


class Briefing(Base):
    __tablename__ = "briefings"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(Text)
    content: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    session_id: Mapped[str] = mapped_column(String(64), index=True)
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    message_metadata: Mapped[dict[str, Any]] = mapped_column("metadata", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
