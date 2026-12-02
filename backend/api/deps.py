"""API authentication: signed session tokens (HMAC-SHA256) carried in the X-Session-Token header.

Tokens contain only the user id and an expiry; they never contain Google tokens.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from fastapi import Header, HTTPException

from config import get_settings
from backend.services.app_service import MailMindService
from backend.utils.crypto import secret_key


def _epoch(user_id: int) -> int | None:
    """Current session epoch of the user, or None if the user no longer exists."""
    from backend.database.connection import session_scope
    from backend.database.models import User

    with session_scope() as s:
        u = s.get(User, user_id)
        return None if u is None else (u.session_epoch or 0)


def issue_token(user_id: int) -> str:
    ttl = get_settings().session_ttl_hours * 3600
    claims = {"uid": user_id, "exp": int(time.time()) + ttl, "v": _epoch(user_id) or 0}
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
    sig = hmac.new(secret_key(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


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
        uid, exp, ver = int(data["uid"]), float(data.get("exp", 0)), int(data.get("v", 0))
    except (ValueError, KeyError, TypeError):
        raise HTTPException(status_code=401, detail="Malformed session token")
    if exp < time.time():
        raise HTTPException(status_code=401, detail="Session expired")
    current = _epoch(uid)
    if current is None or ver != current:
        raise HTTPException(status_code=401, detail="Session revoked. Please sign in again.")
    return uid


def current_service(x_session_token: str = Header(..., alias="X-Session-Token")) -> MailMindService:
    return MailMindService(verify_token(x_session_token))
