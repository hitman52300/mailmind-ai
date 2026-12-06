"""Authentication routes: Demo Mode login, Google OAuth (read-only Gmail) connect/callback, disconnect."""
from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

import hashlib
import hmac
from html import escape
from urllib.parse import parse_qs, urlencode, urlparse

from config import get_settings
from backend.api.deps import current_service, issue_token
from backend.services import gmail_service, supabase_auth
from backend.services.app_service import MailMindService
from backend.utils.rate_limit import RateLimiter

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _frontend_base() -> str | None:
    """Where to send the browser after Google sign-in: MAILMIND_FRONTEND_URL, or this server's root
    when it serves the built web UI itself (same origin). None = show a plain HTML page."""
    from backend.main import web_ui_dir

    s = get_settings()
    if s.frontend_url:
        return s.frontend_url.rstrip("/")
    return "" if web_ui_dir() is not None else None


@router.get("/config")
def public_config() -> dict:
    """Public, unauthenticated: what the login page should offer."""
    s = get_settings()
    return {"app_name": s.app_name, "environment": s.environment, "demo_enabled": s.enable_demo,
            "google_configured": gmail_service.oauth_configured(),
            "email_login_enabled": supabase_auth.enabled(),
            "google_login_url": "/api/auth/google/start", "calendar_write_enabled": s.enable_calendar_write}


_demo_limits: dict[str, RateLimiter] = {}


def _demo_allowed(client_ip: str) -> bool:
    s = get_settings()
    if "ip" not in _demo_limits:
        _demo_limits["ip"] = RateLimiter(s.demo_logins_per_ip_per_minute)
        _demo_limits["all"] = RateLimiter(s.demo_logins_per_minute)
    return _demo_limits["ip"].allow(client_ip) and _demo_limits["all"].allow("all")


@router.post("/demo")
def demo_login(request: Request) -> dict:
    if not get_settings().enable_demo:
        raise HTTPException(status_code=403, detail="Demo Mode is disabled on this deployment")
    if not _demo_allowed(request.client.host if request.client else "unknown"):
        raise HTTPException(status_code=429, detail="Too many demo sessions started. Try again in a minute.",
                            headers={"Retry-After": "60"})
    uid = MailMindService.demo_login(load=True)
    return {"session_token": issue_token(uid), "user_id": uid, "mode": "demo"}


# ------------------------------------------------------------------ Supabase email + password accounts

class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=200)


class SignUp(Credentials):
    password: str = Field(min_length=8, max_length=200)
    name: str = Field(default="", max_length=200)


class AccessToken(BaseModel):
    access_token: str = Field(min_length=10, max_length=8192)


class NewPassword(AccessToken):
    password: str = Field(min_length=8, max_length=200)


class EmailOnly(BaseModel):
    email: str = Field(min_length=3, max_length=320)


_email_limits: dict[str, RateLimiter] = {}


def _email_auth_allowed(request: Request) -> None:
    """Slow down password guessing: 20 attempts per minute per client address."""
    if "ip" not in _email_limits:
        _email_limits["ip"] = RateLimiter(20)
    if not _email_limits["ip"].allow(request.client.host if request.client else "unknown"):
        raise HTTPException(status_code=429, detail="Too many attempts. Wait a minute and try again.",
                            headers={"Retry-After": "60"})


def _session_for(user: dict) -> dict:
    uid = supabase_auth.local_user_id(user)
    return {"session_token": issue_token(uid), "user_id": uid, "mode": "live"}


def _supabase(fn, *args):  # noqa: ANN001, ANN202
    try:
        return fn(*args)
    except supabase_auth.SupabaseAuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


@router.post("/signup")
def email_signup(body: SignUp, request: Request) -> dict:
    """Create an account. If Supabase requires email confirmation, no session is returned yet."""
    _email_auth_allowed(request)
    res = _supabase(supabase_auth.sign_up, body.email.strip().lower(), body.password, body.name.strip())
    if not res["access_token"]:
        return {"confirmation_required": True}
    return _supabase(_session_for, res["user"])


@router.post("/login")
def email_login(body: Credentials, request: Request) -> dict:
    _email_auth_allowed(request)
    res = _supabase(supabase_auth.sign_in, body.email.strip().lower(), body.password)
    return _supabase(_session_for, res["user"])


@router.post("/supabase/session")
def supabase_session(body: AccessToken) -> dict:
    """Exchange a Supabase access token (from an email confirmation link) for a MailMind session."""
    user = _supabase(supabase_auth.user_for_token, body.access_token)
    return _supabase(_session_for, user)


@router.post("/password/forgot")
def forgot_password(body: EmailOnly, request: Request) -> dict:
    _email_auth_allowed(request)
    _supabase(supabase_auth.send_password_reset, body.email.strip().lower())
    return {"sent": True}  # same answer whether or not the address has an account


@router.post("/password/reset")
def reset_password(body: NewPassword) -> dict:
    """Set a new password with the access token from a reset link, then sign in."""
    user = _supabase(supabase_auth.update_password, body.access_token, body.password)
    return _supabase(_session_for, user)


# ------------------------------------------------------------------ Google (Gmail) OAuth

STATE_COOKIE = "mm_oauth_state"


def _bind_state_to_browser(response, authorization_url: str) -> None:  # noqa: ANN001
    """Login-CSRF protection: remember (a hash of) the OAuth state in an HttpOnly cookie on the browser that
    started sign-in. The callback only accepts a state whose hash matches this browser's cookie, so a callback
    link prepared by someone else cannot sign the victim into the attacker's account."""
    state = parse_qs(urlparse(authorization_url).query).get("state", [""])[0]
    s = get_settings()
    response.set_cookie(STATE_COOKIE, _state_hash(state), max_age=s.oauth_state_ttl_seconds, httponly=True,
                        secure=s.is_production or s.google_redirect_uri.startswith("https://"),
                        samesite="lax", path="/api/auth/google")


def _state_hash(state: str) -> str:
    return hashlib.sha256(f"mailmind-oauth:{state}".encode()).hexdigest()


@router.get("/google/login")
def google_login(svc: MailMindService = Depends(current_service)):
    """Same as /google/start, for clients that need the URL as JSON. Navigate the same browser to it."""
    try:
        url = gmail_service.start_web_flow(svc.user_id)
    except gmail_service.GmailAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    resp = JSONResponse({"authorization_url": url})
    _bind_state_to_browser(resp, url)
    return resp


@router.get("/google/start")
def google_start_new_user() -> RedirectResponse:
    """Start Google sign-in. Open this with a full-page navigation (not fetch)."""
    try:
        url = gmail_service.start_web_flow(None)
    except gmail_service.GmailAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    resp = RedirectResponse(url, status_code=303)
    _bind_state_to_browser(resp, url)
    return resp


def _clear_state(response):  # noqa: ANN001
    response.delete_cookie(STATE_COOKIE, path="/api/auth/google")
    return response


@router.get("/google/callback", response_class=HTMLResponse)
def google_callback(request: Request, background: BackgroundTasks, state: str = "", code: str = "", error: str = ""):
    frontend = _frontend_base()

    def fail(message: str):
        if frontend is not None:  # hand the error back to the web UI
            return RedirectResponse(f"{frontend}/#/auth/callback?" + urlencode({"error": message}), status_code=303)
        return HTMLResponse(f"<h3>{escape(message)}</h3>", status_code=400)

    if error:
        return _clear_state(fail(f"Google sign-in was cancelled or failed ({error})."))
    cookie = request.cookies.get(STATE_COOKIE, "")
    if not state or not hmac.compare_digest(cookie, _state_hash(state)):
        return _clear_state(fail("This sign-in link was not started in this browser. Please sign in again."))
    try:
        uid = gmail_service.complete_login(state, code)
    except gmail_service.GmailAuthError as exc:
        return _clear_state(fail(str(exc)))
    token = issue_token(uid)
    background.add_task(_first_sync, uid)
    if frontend is not None:
        # Everything after '#' is the URL fragment: browsers never send it to servers or in Referer headers.
        return _clear_state(RedirectResponse(
            f"{frontend}/#/auth/callback?" + urlencode({"token": token, "user_id": uid}), status_code=303))
    return _clear_state(HTMLResponse(
        "<h3>Gmail connected (read-only). You can close this tab and return to MailMind.</h3>"
        f"<p>API session token (keep private): <code>{token}</code></p>"))


def _first_sync(uid: int) -> None:
    """Fetch the newly connected inbox straight away, after the browser has been redirected."""
    import logging

    try:
        MailMindService(uid).synchronize_inbox()
    except Exception as exc:  # the person can always press Sync; never fail the sign-in over this
        logging.getLogger(__name__).warning("First sync after connecting Gmail failed: %s", type(exc).__name__)


@router.post("/logout")
def logout(svc: MailMindService = Depends(current_service)) -> dict:
    """Revoke every session token of this user (log out on all devices). Gmail stays connected."""
    svc.logout_everywhere()
    return {"logged_out": True}


@router.post("/disconnect")
def disconnect(svc: MailMindService = Depends(current_service)) -> dict:
    return {"disconnected": svc.disconnect_gmail()}


@router.get("/status")
def status(svc: MailMindService = Depends(current_service)) -> dict:
    return svc.status()


@router.delete("/account")
def delete_account(confirm: bool = False, keep_account: bool = False,
                   svc: MailMindService = Depends(current_service)) -> dict:
    """Delete all stored data. keep_account=true wipes emails/tasks/etc. but keeps the login and Gmail link."""
    if not confirm:
        raise HTTPException(status_code=400, detail="Pass confirm=true to permanently delete all data")
    if not keep_account:
        svc.disconnect_gmail()
    return {"deleted": svc.delete_all_data(delete_account=not keep_account)}
