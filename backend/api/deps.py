"""API authentication: signed session tokens (HMAC-SHA256) carried in the X-Session-Token header.

Tokens contain only the user id and an expiry; they never contain Google tokens.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from datetime import datetime
from typing import Optional

from fastapi import Header, HTTPException

from config import get_settings
from backend.services.app_service import MailMindService
from backend.utils.crypto import secret_key


def _session_binding(user_id: int) -> tuple[int, str] | None:
    """(session epoch, account salt) of the user, or None if the user no longer exists."""
    from backend.database.connection import session_scope
    from backend.database.models import User

    with session_scope() as s:
        u = s.get(User, user_id)
        return None if u is None else (u.session_epoch or 0, u.session_salt or "")


def issue_token(user_id: int) -> str:
    ttl = get_settings().session_ttl_hours * 3600
    epoch, salt = _session_binding(user_id) or (0, "")
    claims = {"uid": user_id, "exp": int(time.time()) + ttl, "v": epoch, "s": salt}
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
    sig = hmac.new(secret_key(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def unverified_rate_key(token: str) -> str | None:
    """User id from a correctly *signed* token (no DB lookup, expiry not checked). Used only to pick a
    rate-limit bucket, so authenticated users behind one proxy/NAT don't share a single IP bucket."""
    try:
        payload, sig = token.rsplit(".", 1)
        expected = hmac.new(secret_key(), payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        return f"user:{int(json.loads(base64.urlsafe_b64decode(payload.encode()))['uid'])}"
    except Exception:
        return None


def verify_token(token: str) -> int:
    try:
        payload, sig = token.rsplit(".", 1)
    except ValueError:
        raise HTTPException(status_code=401, detail="Malformed session token")
    expected = hmac.new(secret_key(), payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        raise HTTPException(status_code=401, detail="Invalid session token")
    try:
        data = json.loads(base64.urlsafe_b64decode(payload.encode()))
        uid, exp, ver, salt = int(data["uid"]), float(data.get("exp", 0)), int(data.get("v", 0)), str(data.get("s", ""))
    except (ValueError, KeyError, TypeError):
        raise HTTPException(status_code=401, detail="Malformed session token")
    if exp < time.time():
        raise HTTPException(status_code=401, detail="Session expired")
    current = _session_binding(uid)
    if current is None or ver != current[0] or not hmac.compare_digest(salt, current[1]):
        raise HTTPException(status_code=401, detail="Session revoked. Please sign in again.")
    return uid


def current_service(x_session_token: str = Header(..., alias="X-Session-Token")) -> MailMindService:
    return MailMindService(verify_token(x_session_token))


def date_range(date_from: Optional[datetime], date_to: Optional[datetime]) -> tuple[Optional[datetime], Optional[datetime]]:
    """Accept naive values (what <input type="date"> sends) as the user's local time and validate the order."""
    from backend.utils import clock

    def aware(dt: Optional[datetime]) -> Optional[datetime]:
        return dt.replace(tzinfo=clock.tz()) if dt is not None and dt.tzinfo is None else dt

    date_from, date_to = aware(date_from), aware(date_to)
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="date_from must be before date_to")
    return date_from, date_to
