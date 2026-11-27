"""Turns stored emails into retrieval documents with metadata preserved."""
from __future__ import annotations

from dataclasses import dataclass, field

from backend.database.models import Email
from backend.utils import clock


@dataclass
class EmailDocument:
    email_id: int
    user_id: int
    header: str
    body: str
    metadata: dict = field(default_factory=dict)


def to_document(email: Email) -> EmailDocument:
    received = clock.to_local(email.received_at)
    header = f"Subject: {email.subject}\nFrom: {email.sender}\nDate: {received.strftime('%d %b %Y %I:%M %p')}"
    meta = {
        "email_id": email.id,
        "user_id": email.user_id,
        "subject": email.subject[:300],
        "sender": email.sender[:200],
        "received_at": received.isoformat(),
        "received_ts": int(received.timestamp()),
        "category": email.effective_category or "",
        "priority": email.priority or "",
        "security": email.effective_security or "Legitimate",
        "thread_id": email.thread_id or "",
    }
    return EmailDocument(email_id=email.id, user_id=email.user_id, header=header, body=email.body or "", metadata=meta)
