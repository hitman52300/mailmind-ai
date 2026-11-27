"""Authentication routes: Demo Mode login, Google OAuth (read-only Gmail) connect/callback, disconnect."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse

from backend.api.deps import current_service, issue_token
from backend.database.connection import session_scope
from backend.database.repository import Repository, get_or_create_user
from backend.services import gmail_service
from backend.services.app_service import MailMindService

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/demo")
def demo_login() -> dict:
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
def google_callback(state: str, code: str = "", error: str = "") -> HTMLResponse:
    if error:
        return HTMLResponse(f"<h3>Google sign-in was cancelled or failed ({error}).</h3>", status_code=400)
    try:
        uid, creds = gmail_service.finish_web_flow(state, code)
        email, name = gmail_service.connected_email(creds)
    except gmail_service.GmailAuthError as exc:
        return HTMLResponse(f"<h3>{exc}</h3>", status_code=400)
    with session_scope() as s:
        user = get_or_create_user(s, email, name, mode="live")
        gmail_service.save_credentials(Repository(s, user.id), creds)
        uid = user.id
    token = issue_token(uid)
    return HTMLResponse("<h3>Gmail connected (read-only). You can close this tab and return to MailMind.</h3>"
                        f"<p>API session token (keep private): <code>{token}</code></p>")


@router.post("/disconnect")
def disconnect(svc: MailMindService = Depends(current_service)) -> dict:
    return {"disconnected": svc.disconnect_gmail()}


@router.get("/status")
def status(svc: MailMindService = Depends(current_service)) -> dict:
    return svc.status()


@router.delete("/account")
def delete_account(confirm: bool = False, svc: MailMindService = Depends(current_service)) -> dict:
    if not confirm:
        raise HTTPException(status_code=400, detail="Pass confirm=true to permanently delete all data")
    svc.disconnect_gmail()
    return {"deleted": svc.delete_all_data(delete_account=True)}
