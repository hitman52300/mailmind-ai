"""Supabase Auth (email + password) for MailMind accounts.

The browser never talks to Supabase directly: the API calls Supabase Auth's REST endpoints with the project's
publishable key, verifies the returned user, and then issues MailMind's own session token. That keeps the web
UI free of a new SDK and of extra Content-Security-Policy origins.

Supabase decides who a person is; MailMind still keeps its own ``users`` row (linked by the Supabase user id)
and stores the Gmail connection on it.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

import httpx

from config import get_settings

log = logging.getLogger(__name__)


class SupabaseAuthError(Exception):
    """A message that is safe to show to the person signing in."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def enabled() -> bool:
    return get_settings().supabase_enabled


def _base() -> str:
    s = get_settings()
    if not s.supabase_enabled:
        raise SupabaseAuthError("Email sign-in is not configured on this server.", 503)
    return s.supabase_url.rstrip("/") + "/auth/v1"  # type: ignore[union-attr]


def _headers(bearer: Optional[str] = None) -> dict[str, str]:
    key = get_settings().supabase_publishable_key or ""
    h = {"apikey": key, "Content-Type": "application/json"}
    if bearer:
        h["Authorization"] = f"Bearer {bearer}"
    return h


def _message(resp: httpx.Response) -> str:
    try:
        data = resp.json()
    except ValueError:
        return ""
    return str(data.get("msg") or data.get("error_description") or data.get("message") or data.get("error") or "")


def _call(method: str, path: str, *, json: Any = None, params: Optional[dict] = None,
          bearer: Optional[str] = None) -> dict:
    try:
        resp = httpx.request(method, _base() + path, json=json, params=params, headers=_headers(bearer),
                             timeout=get_settings().supabase_timeout_seconds)
    except httpx.HTTPError as exc:
        log.warning("Supabase Auth request failed: %s", type(exc).__name__)
        raise SupabaseAuthError("Could not reach the sign-in service. Try again in a moment.", 502) from exc
    if resp.status_code >= 400:
        msg = _message(resp)
        log.info("Supabase Auth %s %s -> %s", method, path, resp.status_code)
        if resp.status_code == 429:
            raise SupabaseAuthError("Too many attempts. Wait a minute and try again.", 429)
        if resp.status_code >= 500:
            raise SupabaseAuthError("The sign-in service had a problem. Try again in a moment.", 502)
        if resp.status_code in (401, 403) and path == "/user":
            raise SupabaseAuthError("This sign-in link has expired. Please sign in again.", 401)
        raise SupabaseAuthError(msg or "Sign-in failed.", 400 if resp.status_code != 401 else 401)
    try:
        return resp.json() if resp.content else {}
    except ValueError:
        return {}


def _redirect_url() -> Optional[str]:
    """Where Supabase's confirmation and reset emails send people: the web UI, which finishes sign-in."""
    s = get_settings()
    base = (s.frontend_url or "").rstrip("/")
    return f"{base}/" if base else None


def _check_user(user: dict) -> dict:
    if not user.get("id") or not user.get("email"):
        raise SupabaseAuthError("The sign-in service did not return an account.", 401)
    return user


def sign_up(email: str, password: str, name: str = "") -> dict:
    """Create an account. Returns {"user": ..., "access_token": ... or None}. No token means the person must
    first confirm their email (Supabase's default)."""
    params = {"redirect_to": r} if (r := _redirect_url()) else None
    data = _call("POST", "/signup", json={"email": email, "password": password, "data": {"name": name}},
                 params=params)
    user = data.get("user") or (data if data.get("id") else {})
    if user and user.get("identities") == []:
        # Supabase hides whether an address is registered; an empty identity list means it already is.
        raise SupabaseAuthError("An account with this email already exists. Log in instead.", 409)
    return {"user": user, "access_token": data.get("access_token")}


def sign_in(email: str, password: str) -> dict:
    data = _call("POST", "/token", params={"grant_type": "password"}, json={"email": email, "password": password})
    if not data.get("access_token"):
        raise SupabaseAuthError("Sign-in failed.", 401)
    return {"user": _check_user(data.get("user") or {}), "access_token": data["access_token"]}


def user_for_token(access_token: str) -> dict:
    """Verify a Supabase access token with Supabase itself (works for both legacy and asymmetric JWT keys)."""
    if not access_token or len(access_token) > 8192:
        raise SupabaseAuthError("Missing or invalid sign-in token.", 401)
    return _check_user(_call("GET", "/user", bearer=access_token))


def send_password_reset(email: str) -> None:
    params = {"redirect_to": r} if (r := _redirect_url()) else None
    _call("POST", "/recover", json={"email": email}, params=params)


def update_password(access_token: str, password: str) -> dict:
    return _check_user(_call("PUT", "/user", json={"password": password}, bearer=access_token))


def local_user_id(user: dict) -> int:
    """Find or create the MailMind account for a verified Supabase user."""
    from sqlalchemy import select

    from backend.database.connection import session_scope
    from backend.database.models import User
    from backend.database.repository import get_or_create_user
    from backend.services import gmail_service

    sid, email = str(user["id"]), str(user["email"]).strip().lower()
    if not gmail_service.email_allowed(email):
        raise SupabaseAuthError("This email address is not allowed to use this MailMind deployment.", 403)
    if not user.get("email_confirmed_at") and not user.get("confirmed_at"):
        raise SupabaseAuthError("Confirm your email address first. Check your inbox for the link.", 403)
    meta = user.get("user_metadata") or {}
    name = str(meta.get("name") or meta.get("full_name") or email.split("@")[0])[:200]
    with session_scope() as s:
        u = s.scalar(select(User).where(User.supabase_user_id == sid))
        if u is None:
            # A confirmed email proves ownership, so an existing (Google sign-in) account with that address
            # is linked instead of duplicated. Demo accounts use a reserved domain and can never match.
            u = get_or_create_user(s, email, name, mode="live")
            if u.supabase_user_id and u.supabase_user_id != sid:
                raise SupabaseAuthError("This email is linked to a different account.", 409)
            u.supabase_user_id = sid
            if u.mode == "demo":
                u.mode = "live"
        elif u.email != email:
            u.email = email  # the person changed their address in Supabase
        return u.id
