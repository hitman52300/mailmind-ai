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

from backend.services.app_service import MailMindService
from backend.utils.crypto import secret_key

TTL = 12 * 3600


def issue_token(user_id: int) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"uid": user_id, "exp": int(time.time()) + TTL}).encode()).decode()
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
    data = json.loads(base64.urlsafe_b64decode(payload.encode()))
    if data.get("exp", 0) < time.time():
        raise HTTPException(status_code=401, detail="Session expired")
    return int(data["uid"])


def current_service(x_session_token: str = Header(..., alias="X-Session-Token")) -> MailMindService:
    return MailMindService(verify_token(x_session_token))
