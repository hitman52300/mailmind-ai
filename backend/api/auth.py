"""Authentication routes: Demo Mode login, Google OAuth (read-only Gmail) connect/callback, disconnect."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse

from html import escape
from urllib.parse import urlencode

from config import get_settings
from backend.api.deps import current_service, issue_token
from backend.services import gmail_service
from backend.services.app_service import MailMindService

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
            "google_login_url": "/api/auth/google/start", "calendar_write_enabled": s.enable_calendar_write}


@router.post("/demo")
def demo_login() -> dict:
    if not get_settings().enable_demo:
        raise HTTPException(status_code=403, detail="Demo Mode is disabled on this deployment")
    uid = MailMindService.demo_login(load=True)
    return {"session_token": issue_token(uid), "user_id": uid, "mode": "demo"}


@router.get("/google/login")
def google_login(svc: MailMindService = Depends(current_service)) -> dict:
    try:
        return {"authorization_url": gmail_service.start_web_flow(svc.user_id)}
    except gmail_service.GmailAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/google/start")
def google_start_new_user() -> RedirectResponse:
    """Start OAuth for a new live-mode user (no session yet)."""
    try:
        return RedirectResponse(gmail_service.start_web_flow(None))
    except gmail_service.GmailAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/google/callback", response_class=HTMLResponse)
def google_callback(state: str = "", code: str = "", error: str = ""):
    frontend = _frontend_base()

    def fail(message: str):
        if frontend is not None:  # hand the error back to the web UI
            return RedirectResponse(f"{frontend}/#/auth/callback?" + urlencode({"error": message}), status_code=303)
        return HTMLResponse(f"<h3>{escape(message)}</h3>", status_code=400)

    if error:
        return fail(f"Google sign-in was cancelled or failed ({error}).")
    try:
        uid = gmail_service.complete_login(state, code)
    except gmail_service.GmailAuthError as exc:
        return fail(str(exc))
    token = issue_token(uid)
    if frontend is not None:
        # Everything after '#' is the URL fragment: browsers never send it to servers or in Referer headers.
        return RedirectResponse(f"{frontend}/#/auth/callback?" + urlencode({"token": token, "user_id": uid}),
                                status_code=303)
    return HTMLResponse("<h3>Gmail connected (read-only). You can close this tab and return to MailMind.</h3>"
                        f"<p>API session token (keep private): <code>{token}</code></p>")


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
