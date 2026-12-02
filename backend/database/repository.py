"""Data access layer.

``Repository`` is always bound to a single ``user_id``; every query it issues
filters on that id, so one user can never read or modify another user's data.
All queries use SQLAlchemy expressions (parameterised, no string-built SQL).
"""
from __future__ import annotations

from datetime import datetime
from typing import Iterable, Optional, Sequence

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from backend.database.models import (
    AgentLog, Briefing, CalendarEvent, ChatMessage, Deadline, DeadlineChange, Email, EmailChunk, OAuthToken,
    SyncState, Task, User, UserPreference,
)

def _like_escape(value: str) -> str:
    """Make %, _ and the escape character match literally inside a LIKE pattern."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


PRIORITY_ORDER = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}


def get_or_create_user(session: Session, email: str, name: str = "", mode: str = "demo") -> User:
    user = session.scalar(select(User).where(User.email == email.lower()))
    if user is None:
        user = User(email=email.lower(), name=name, mode=mode)
        session.add(user)
        session.flush()
        session.add(UserPreference(user_id=user.id))
        session.add(SyncState(user_id=user.id))
        session.flush()
    return user


class Repository:
    def __init__(self, session: Session, user_id: int):
        if not isinstance(user_id, int) or user_id <= 0:
            raise ValueError("A valid user_id is required")
        self.s = session
        self.user_id = user_id

    # ------------------------------------------------------------------ users
    def user(self) -> User:
        return self.s.get(User, self.user_id)  # type: ignore[return-value]

    def preferences(self) -> UserPreference:
        pref = self.s.get(UserPreference, self.user_id)
        if pref is None:
            pref = UserPreference(user_id=self.user_id)
            self.s.add(pref)
            self.s.flush()
        return pref

    def sync_state(self) -> SyncState:
        st = self.s.scalar(select(SyncState).where(SyncState.user_id == self.user_id))
        if st is None:
            st = SyncState(user_id=self.user_id)
            self.s.add(st)
            self.s.flush()
        return st

    # ----------------------------------------------------------------- tokens
    def get_token(self, provider: str = "google") -> Optional[OAuthToken]:
        return self.s.scalar(select(OAuthToken).where(OAuthToken.user_id == self.user_id, OAuthToken.provider == provider))

    def save_token(self, encrypted: str, scopes: list[str], expires_at: Optional[datetime], provider: str = "google") -> None:
        tok = self.get_token(provider)
        if tok is None:
            tok = OAuthToken(user_id=self.user_id, provider=provider, encrypted_token=encrypted)
            self.s.add(tok)
        tok.encrypted_token = encrypted
        tok.scopes = scopes
        tok.expires_at = expires_at
        self.s.flush()

    def delete_token(self, provider: str = "google") -> None:
        self.s.execute(delete(OAuthToken).where(OAuthToken.user_id == self.user_id, OAuthToken.provider == provider))

    # ----------------------------------------------------------------- emails
    def _emails(self):
        return select(Email).where(Email.user_id == self.user_id)

    def get_email(self, email_id: int) -> Optional[Email]:
        return self.s.scalar(self._emails().where(Email.id == email_id))

    def get_email_by_message_id(self, message_id: str) -> Optional[Email]:
        return self.s.scalar(self._emails().where(Email.gmail_message_id == message_id))

    def find_by_hash(self, h: str) -> Optional[Email]:
        return self.s.scalar(self._emails().where(Email.content_hash == h).order_by(Email.id))

    def add_email(self, email: Email) -> Email:
        email.user_id = self.user_id
        self.s.add(email)
        self.s.flush()
        return email

    def list_emails(
        self,
        *,
        categories: Optional[Sequence[str]] = None,
        priorities: Optional[Sequence[str]] = None,
        sender: Optional[str] = None,
        search: Optional[str] = None,
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None,
        security: Optional[Sequence[str]] = None,
        exclude_security: Optional[Sequence[str]] = None,
        only_processed: bool = False,
        include_duplicates: bool = False,
        limit: int = 500,
        offset: int = 0,
    ) -> list[Email]:
        q = self._emails()
        if not include_duplicates:
            q = q.where(Email.is_duplicate_of.is_(None))
        if only_processed:
            q = q.where(Email.processing_status == "processed")
        if categories:
            q = q.where(func.coalesce(Email.user_category_override, Email.category).in_(list(categories)))
        if priorities:
            q = q.where(Email.priority.in_(list(priorities)))
        if security:
            q = q.where(func.coalesce(Email.user_security_override, Email.security_label).in_(list(security)))
        if exclude_security:
            q = q.where(func.coalesce(Email.user_security_override, Email.security_label).not_in(list(exclude_security)))
        if sender:
            q = q.where(Email.sender.ilike(f"%{_like_escape(sender)}%", escape="\\"))
        if search:
            like = f"%{_like_escape(search)}%"
            q = q.where(or_(Email.subject.ilike(like, escape="\\"), Email.body.ilike(like, escape="\\"),
                            Email.sender.ilike(like, escape="\\")))
        if date_from:
            q = q.where(Email.received_at >= date_from)
        if date_to:
            q = q.where(Email.received_at <= date_to)
        q = q.order_by(Email.received_at.desc(), Email.id.desc()).limit(max(1, min(limit, 5000))).offset(max(0, offset))
        return list(self.s.scalars(q))

    def count_emails(self) -> int:
        return self.s.scalar(select(func.count()).select_from(Email).where(Email.user_id == self.user_id,
                                                                            Email.is_duplicate_of.is_(None))) or 0

    def senders(self) -> list[str]:
        rows = self.s.execute(select(Email.sender).where(Email.user_id == self.user_id).distinct())
        return sorted(r[0] for r in rows)

    def thread_emails(self, thread_id: str) -> list[Email]:
        return list(self.s.scalars(self._emails().where(Email.thread_id == thread_id).order_by(Email.received_at)))

    # -------------------------------------------------------------- deadlines
    def _deadlines(self):
        return select(Deadline).where(Deadline.user_id == self.user_id)

    def get_deadline(self, deadline_id: int) -> Optional[Deadline]:
        return self.s.scalar(self._deadlines().where(Deadline.id == deadline_id))

    def get_deadline_by_key(self, key: str) -> Optional[Deadline]:
        return self.s.scalar(self._deadlines().where(Deadline.dedupe_key == key))

    def add_deadline(self, d: Deadline) -> Deadline:
        d.user_id = self.user_id
        self.s.add(d)
        self.s.flush()
        return d

    def deadlines_for_email(self, email_id: int) -> list[Deadline]:
        return list(self.s.scalars(self._deadlines().where(Deadline.email_id == email_id).order_by(Deadline.deadline)))

    def list_deadlines(
        self,
        *,
        statuses: Optional[Iterable[str]] = None,
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None,
        kinds: Optional[Iterable[str]] = None,
        include_undated: bool = True,
    ) -> list[Deadline]:
        q = self._deadlines()
        if statuses:
            q = q.where(Deadline.status.in_(list(statuses)))
        if kinds:
            q = q.where(Deadline.kind.in_(list(kinds)))
        if date_from is not None or date_to is not None:
            cond = []
            if date_from is not None:
                cond.append(Deadline.deadline >= date_from)
            if date_to is not None:
                cond.append(Deadline.deadline <= date_to)
            from sqlalchemy import and_
            dated = and_(*cond)
            q = q.where(or_(dated, Deadline.deadline.is_(None)) if include_undated else dated)
        rows = list(self.s.scalars(q))
        far = datetime.max.replace(tzinfo=None)
        rows.sort(key=lambda d: (d.deadline.replace(tzinfo=None) if d.deadline else far, PRIORITY_ORDER.get(d.priority, 9)))
        return rows

    def active_deadlines_by_topic(self, topic_tokens: set[str]) -> list[Deadline]:
        rows = self.s.scalars(self._deadlines().where(Deadline.status.in_(["Pending", "Completed"])))
        return [d for d in rows if topic_tokens & set(d.topic_key.split())]

    def add_change(self, change: DeadlineChange) -> None:
        change.user_id = self.user_id
        self.s.add(change)
        self.s.flush()

    def list_changes(self, since: Optional[datetime] = None) -> list[DeadlineChange]:
        q = select(DeadlineChange).where(DeadlineChange.user_id == self.user_id)
        if since:
            q = q.where(DeadlineChange.created_at >= since)
        return list(self.s.scalars(q.order_by(DeadlineChange.id.desc())))

    def changes_for_deadline(self, deadline_id: int) -> list[DeadlineChange]:
        q = select(DeadlineChange).where(
            DeadlineChange.user_id == self.user_id,
            or_(DeadlineChange.old_deadline_id == deadline_id, DeadlineChange.new_deadline_id == deadline_id),
        )
        return list(self.s.scalars(q))

    # ------------------------------------------------------------------ tasks
    def _tasks(self):
        return select(Task).where(Task.user_id == self.user_id)

    def get_task(self, task_id: int) -> Optional[Task]:
        return self.s.scalar(self._tasks().where(Task.id == task_id))

    def get_task_by_key(self, key: str) -> Optional[Task]:
        return self.s.scalar(self._tasks().where(Task.dedupe_key == key))

    def add_task(self, t: Task) -> Task:
        t.user_id = self.user_id
        self.s.add(t)
        self.s.flush()
        return t

    def list_tasks(self, statuses: Optional[Iterable[str]] = None) -> list[Task]:
        q = self._tasks()
        if statuses:
            q = q.where(Task.status.in_(list(statuses)))
        return list(self.s.scalars(q.order_by(Task.id)))

    def tasks_for_email(self, email_id: int) -> list[Task]:
        return [t for t in self.s.scalars(self._tasks()) if email_id in (t.source_email_ids or []) or t.email_id == email_id]

    # ----------------------------------------------------------------- chunks
    def replace_chunks(self, email_id: int, chunks: list[EmailChunk]) -> None:
        self.s.execute(delete(EmailChunk).where(EmailChunk.user_id == self.user_id, EmailChunk.email_id == email_id))
        for c in chunks:
            c.user_id = self.user_id
            self.s.add(c)
        self.s.flush()

    def list_chunks(self) -> list[EmailChunk]:
        return list(self.s.scalars(select(EmailChunk).where(EmailChunk.user_id == self.user_id).order_by(EmailChunk.id)))

    # --------------------------------------------------------------- calendar
    def calendar_event_for(self, deadline_id: int) -> Optional[CalendarEvent]:
        return self.s.scalar(select(CalendarEvent).where(CalendarEvent.user_id == self.user_id,
                                                         CalendarEvent.deadline_id == deadline_id))

    def upsert_calendar_event(self, deadline_id: int, **fields) -> CalendarEvent:
        ev = self.calendar_event_for(deadline_id)
        if ev is None:
            ev = CalendarEvent(user_id=self.user_id, deadline_id=deadline_id)
            self.s.add(ev)
        for k, v in fields.items():
            setattr(ev, k, v)
        self.s.flush()
        return ev

    def list_calendar_events(self) -> list[CalendarEvent]:
        return list(self.s.scalars(select(CalendarEvent).where(CalendarEvent.user_id == self.user_id)))

    # ------------------------------------------------------------- agent logs
    def log_agent(self, **fields) -> None:
        self.s.add(AgentLog(user_id=self.user_id, **fields))
        self.s.flush()

    def agent_logs(self, limit: int = 100) -> list[AgentLog]:
        return list(self.s.scalars(select(AgentLog).where(AgentLog.user_id == self.user_id)
                                   .order_by(AgentLog.id.desc()).limit(limit)))

    # ------------------------------------------------------- briefings / chat
    def save_briefing(self, kind: str, text: str, content: dict) -> Briefing:
        b = Briefing(user_id=self.user_id, kind=kind, text=text, content=content)
        self.s.add(b)
        self.s.flush()
        return b

    def latest_briefing(self) -> Optional[Briefing]:
        return self.s.scalar(select(Briefing).where(Briefing.user_id == self.user_id).order_by(Briefing.id.desc()))

    def add_chat(self, session_id: str, role: str, content: str, metadata: Optional[dict] = None) -> None:
        self.s.add(ChatMessage(user_id=self.user_id, session_id=session_id, role=role, content=content,
                               message_metadata=metadata or {}))
        self.s.flush()

    def chat_history(self, session_id: str, limit: int = 20) -> list[ChatMessage]:
        rows = list(self.s.scalars(select(ChatMessage).where(ChatMessage.user_id == self.user_id,
                                                             ChatMessage.session_id == session_id)
                                   .order_by(ChatMessage.id.desc()).limit(limit)))
        return list(reversed(rows))

    # ---------------------------------------------------------- data deletion
    def delete_all_user_data(self, delete_account: bool = False) -> dict[str, int]:
        counts: dict[str, int] = {}
        for model in (ChatMessage, Briefing, AgentLog, CalendarEvent, DeadlineChange, Task, EmailChunk, Deadline):
            res = self.s.execute(delete(model).where(model.user_id == self.user_id))
            counts[model.__tablename__] = res.rowcount or 0
        self.s.execute(Email.__table__.update().where(Email.user_id == self.user_id).values(is_duplicate_of=None))
        res = self.s.execute(delete(Email).where(Email.user_id == self.user_id))
        counts["emails"] = res.rowcount or 0
        self.s.execute(delete(OAuthToken).where(OAuthToken.user_id == self.user_id))
        st = self.sync_state()
        st.last_history_id, st.last_sync_at, st.status, st.emails_fetched = None, None, "never", 0
        if delete_account:
            self.s.execute(delete(SyncState).where(SyncState.user_id == self.user_id))
            self.s.execute(delete(UserPreference).where(UserPreference.user_id == self.user_id))
            self.s.execute(delete(User).where(User.id == self.user_id))
        self.s.flush()
        return counts
