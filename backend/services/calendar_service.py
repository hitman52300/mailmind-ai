"""Module H: Google Calendar integration with an explicit confirmation workflow.

Step 1 ``prepare_event``  -> validates the deadline and returns a preview (title,
                             date/time, description, source email) plus a one-time
                             confirmation token. Nothing is written anywhere.
Step 2 ``confirm_event``  -> only with that token (i.e. after the user clicked
                             "Confirm") the event is created in Google Calendar,
                             if calendar write access is enabled and authorised.
                             Otherwise the deadline is kept in MailMind's own task
                             dashboard (status ``local_only``) and an .ics file can
                             be downloaded instead.

Duplicates are prevented locally (one event per deadline) and remotely (events
carry a private extended property ``mailmind_deadline_id``).
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from config import get_settings
from backend.database.repository import Repository
from backend.utils import clock
from backend.utils.logging_config import get_logger

log = get_logger("calendar")


class CalendarError(RuntimeError):
    pass


def _event_body(d, email) -> dict:
    tzname = clock.tz().key
    start = clock.to_local(d.deadline)
    desc = (f"{d.description}\n\nEvidence: \"{d.evidence}\"\nSource email: {email.subject} - from {email.sender} "
            f"on {clock.fmt(email.received_at)}\nCreated by MailMind AI after your confirmation.")
    if d.all_day and d.kind == "deadline":
        body_time = {"start": {"dateTime": (start - timedelta(minutes=30)).isoformat(), "timeZone": tzname},
                     "end": {"dateTime": start.isoformat(), "timeZone": tzname}}
    else:
        body_time = {"start": {"dateTime": start.isoformat(), "timeZone": tzname},
                     "end": {"dateTime": (start + timedelta(hours=1)).isoformat(), "timeZone": tzname}}
    title = ("Deadline: " if d.kind == "deadline" else "") + d.title
    return {"summary": title[:250], "description": desc[:7000], **body_time,
            "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": 24 * 60},
                                                             {"method": "popup", "minutes": 60}]},
            "extendedProperties": {"private": {"mailmind_deadline_id": str(d.id)}}}


def prepare_event(repo: Repository, deadline_id: int) -> dict:
    d = repo.get_deadline(deadline_id)
    if d is None:
        raise CalendarError("Deadline not found.")
    if d.deadline is None:
        raise CalendarError("This item has no confirmed date, so it cannot be added to a calendar. Please verify the date first.")
    if d.status in ("Superseded", "Cancelled"):
        raise CalendarError(f"This deadline is {d.status.lower()} by a newer email; add the latest version instead.")
    existing = repo.calendar_event_for(deadline_id)
    if existing and existing.status == "created":
        return {"duplicate": True, "message": "This deadline is already in your Google Calendar.", "google_event_id": existing.google_event_id}
    email = repo.get_email(d.email_id)
    token = secrets.token_urlsafe(16)
    repo.upsert_calendar_event(deadline_id, status="pending_confirmation", confirmation_token=token, error="")
    body = _event_body(d, email)
    warnings = []
    if d.needs_verification:
        warnings.append(f"Date needs verification: {d.verification_reason}")
    if clock.to_local(d.deadline) < clock.now():
        warnings.append("This date is in the past.")
    return {
        "duplicate": False, "deadline_id": d.id, "confirmation_token": token, "title": body["summary"],
        "start": body["start"]["dateTime"], "end": body["end"]["dateTime"], "timezone": body["start"]["timeZone"],
        "description": body["description"], "source_email": {"id": email.id, "subject": email.subject,
                                                             "sender": email.sender, "received_at": clock.fmt(email.received_at)},
        "warnings": warnings, "calendar_available": calendar_available(repo),
    }


def calendar_available(repo: Repository) -> bool:
    if not get_settings().enable_calendar_write:
        return False
    tok = repo.get_token()
    return bool(tok and any("calendar" in s for s in (tok.scopes or [])))


def confirm_event(repo: Repository, deadline_id: int, confirmation_token: str, *,
                  service_factory: Optional[Any] = None) -> dict:
    ev = repo.calendar_event_for(deadline_id)
    if ev is None or not confirmation_token or ev.confirmation_token != confirmation_token:
        raise CalendarError("Missing or invalid confirmation. Review the event preview and confirm again.")
    if ev.status == "created":
        return {"status": "created", "google_event_id": ev.google_event_id, "duplicate": True}
    d = repo.get_deadline(deadline_id)
    email = repo.get_email(d.email_id)
    ev.confirmation_token = None  # one-time use
    if not calendar_available(repo) and service_factory is None:
        ev.status = "local_only"
        ev.error = "Google Calendar not connected or write access disabled; kept in MailMind's task dashboard."
        return {"status": "local_only", "message": ev.error, "ics": to_ics(d, email)}
    try:
        svc = service_factory() if service_factory else _calendar_service(repo)
        dup = svc.events().list(calendarId="primary", privateExtendedProperty=f"mailmind_deadline_id={d.id}",
                                maxResults=1).execute().get("items", [])
        if dup:
            ev.status, ev.google_event_id = "created", dup[0]["id"]
            return {"status": "created", "google_event_id": dup[0]["id"], "duplicate": True}
        created = svc.events().insert(calendarId="primary", body=_event_body(d, email)).execute()
        ev.status, ev.google_event_id, ev.error = "created", created.get("id"), ""
        log.info("Created calendar event for deadline %s", d.id)
        return {"status": "created", "google_event_id": created.get("id"), "html_link": created.get("htmlLink")}
    except Exception as exc:
        ev.status = "failed"
        ev.error = f"Calendar API error: {type(exc).__name__}. The deadline remains in your MailMind dashboard."
        log.error("Calendar insert failed for deadline %s: %s", d.id, type(exc).__name__)
        return {"status": "failed", "message": ev.error, "ics": to_ics(d, email)}


def _calendar_service(repo: Repository):
    from googleapiclient.discovery import build
    from backend.services.gmail_service import load_credentials

    return build("calendar", "v3", credentials=load_credentials(repo), cache_discovery=False)


def to_ics(d, email) -> str:
    def fmt(dt: datetime) -> str:
        return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    start = d.deadline
    end = start + timedelta(hours=1)
    def esc(s: str) -> str:  # RFC 5545 3.3.11 TEXT escaping; CR is dropped so it cannot start a new property
        s = s.replace("\r\n", "\n").replace("\r", "\n")
        return s.replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;").replace("\n", "\\n")

    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//MailMind AI//EN", "BEGIN:VEVENT",
        f"UID:mailmind-deadline-{d.id}@mailmind.local", f"DTSTAMP:{fmt(datetime.now(timezone.utc))}",
        f"DTSTART:{fmt(start)}", f"DTEND:{fmt(end)}", f"SUMMARY:{esc(d.title)}",
        f"DESCRIPTION:{esc(d.description + ' | Source: ' + email.subject)}", "END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


def _fold(line: str, limit: int = 75) -> str:
    """RFC 5545 3.1: lines longer than 75 octets are split with CRLF + one space, never inside a UTF-8 character."""
    out, current, size = [], "", 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > limit:
            out.append(current)
            current, size = " ", 1
        current += ch
        size += n
    out.append(current)
    return "\r\n".join(out)
