"""Module A + B (live): Google OAuth 2.0 and Gmail API ingestion.

* Read-only Gmail scope by default; Calendar and send scopes are requested only
  when explicitly enabled in configuration.
* Passwords are never requested. Tokens are stored Fernet-encrypted in the DB
  and are never logged or sent to the frontend.
* Expired access tokens are refreshed automatically; a revoked refresh token
  disconnects the account with a clear error.
* Incremental sync uses the Gmail History API (``startHistoryId``) and falls back
  to a bounded time-window query when the history id is too old.
* Rate limits (429) and transient 5xx/network errors are retried with
  exponential backoff. Attachments are listed (name/type/size) but never
  downloaded or opened.
"""
from __future__ import annotations

import base64
import json
import random
import secrets
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Optional

from config import get_settings
from backend.database.repository import Repository
from backend.schemas.email_schema import Attachment, RawEmail
from backend.utils import crypto
from backend.utils.logging_config import get_logger

log = get_logger("gmail")

GMAIL_READONLY = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_SEND = "https://www.googleapis.com/auth/gmail.send"
CALENDAR_EVENTS = "https://www.googleapis.com/auth/calendar.events"
BASE_SCOPES = ["openid", "https://www.googleapis.com/auth/userinfo.email", "https://www.googleapis.com/auth/userinfo.profile"]


class GmailAuthError(RuntimeError):
    """OAuth missing, expired beyond refresh, or revoked."""


class GmailAPIError(RuntimeError):
    pass


def required_scopes() -> list[str]:
    s = get_settings()
    scopes = BASE_SCOPES + [GMAIL_READONLY]
    if s.enable_calendar_write:
        scopes.append(CALENDAR_EVENTS)
    if s.enable_gmail_send:
        scopes.append(GMAIL_SEND)
    return scopes


def client_config() -> Optional[dict]:
    """OAuth client JSON from MAILMIND_GOOGLE_CLIENT_SECRETS_JSON, else from the secrets file. None if absent/invalid."""
    s = get_settings()
    try:
        if s.google_client_secrets_json:
            data = json.loads(s.google_client_secrets_json)
        elif s.google_client_secrets_file.exists():
            data = json.loads(s.google_client_secrets_file.read_text())
        else:
            return None
    except (ValueError, OSError):
        log.error("Google OAuth client configuration is not valid JSON")
        return None
    return data if isinstance(data, dict) and ("web" in data or "installed" in data) else None


def oauth_configured() -> bool:
    return client_config() is not None


def _client_type() -> str:
    return "installed" if "installed" in (client_config() or {}) else "web"


# ------------------------------------------------------------------ OAuth flows
def _flow(redirect_uri: str, state: Optional[str] = None):
    from google_auth_oauthlib.flow import Flow

    cfg = client_config()
    if cfg is None:
        raise GmailAuthError("Google OAuth client is not configured. See README > Gmail setup.")
    return Flow.from_client_config(cfg, scopes=required_scopes(), redirect_uri=redirect_uri, state=state)


def _purge_expired_states(session) -> None:  # noqa: ANN001
    from sqlalchemy import delete

    from backend.database.models import OAuthState

    cutoff = datetime.now(timezone.utc).timestamp() - get_settings().oauth_state_ttl_seconds
    session.execute(delete(OAuthState).where(OAuthState.created_at < datetime.fromtimestamp(cutoff, timezone.utc)))


def start_web_flow(user_id: Optional[int], redirect_uri: Optional[str] = None) -> str:
    """Return the Google consent URL for a web-type OAuth client.

    ``redirect_uri`` defaults to the FastAPI callback; the Streamlit UI passes its own public URL.
    The state and PKCE verifier are stored in the database so any worker can finish the flow.
    """
    from backend.database.connection import session_scope
    from backend.database.models import OAuthState

    if not oauth_configured():
        raise GmailAuthError("Google OAuth client file not found. See README > Gmail setup.")
    redirect_uri = redirect_uri or get_settings().google_redirect_uri
    flow = _flow(redirect_uri)
    state = secrets.token_urlsafe(32)
    url, _ = flow.authorization_url(access_type="offline", include_granted_scopes="true", prompt="consent", state=state)
    with session_scope() as sess:
        _purge_expired_states(sess)
        sess.add(OAuthState(state=state, user_id=user_id, redirect_uri=redirect_uri,
                            code_verifier=getattr(flow, "code_verifier", None)))
    return url


def finish_web_flow(state: str, code: str) -> tuple[Optional[int], Any]:
    """Exchange the authorization code. The state is single-use and must not be expired."""
    from backend.database.connection import session_scope
    from backend.database.models import OAuthState

    if not state or not code:
        raise GmailAuthError("Google did not return an authorization code. Please try again.")
    with session_scope() as sess:
        pending = sess.get(OAuthState, state)
        if pending is not None:
            sess.delete(pending)  # single use, even if the exchange below fails
            data = {"user_id": pending.user_id, "code_verifier": pending.code_verifier,
                    "redirect_uri": pending.redirect_uri, "created_at": pending.created_at}
        else:
            data = None
    age = (datetime.now(timezone.utc) - data["created_at"]).total_seconds() if data else None
    if data is None or age > get_settings().oauth_state_ttl_seconds:
        raise GmailAuthError("Invalid or expired OAuth state. Please start the connection again.")
    flow = _flow(data["redirect_uri"], state=state)
    if data.get("code_verifier"):
        flow.code_verifier = data["code_verifier"]
    try:
        flow.fetch_token(code=code)  # not retried: authorization codes are single-use
    except Exception as exc:
        raise GmailAuthError(f"Google rejected the authorization: {type(exc).__name__}") from exc
    return data["user_id"], flow.credentials


def email_allowed(email: str) -> bool:
    allowed = get_settings().allowed_email_list
    return not allowed or email.lower() in allowed


def complete_login(state: str, code: str) -> int:
    """Finish a web sign-in: exchange the code, enforce the allow-list, store encrypted tokens.

    Returns the MailMind user id. Used by both the API callback and the Streamlit UI.
    """
    from backend.database.connection import session_scope
    from backend.database.repository import get_or_create_user

    from backend.database.models import User

    linking_uid, creds = finish_web_flow(state, code)
    email, name = connected_email(creds)
    if not email:
        raise GmailAuthError("Google did not share the account email address.")
    email = email.lower()
    if not email_allowed(email):
        log.warning("Sign-in refused for an account that is not on the allow-list")
        raise GmailAuthError("This Google account is not allowed to use this MailMind deployment.")
    switched = False
    with session_scope() as sess:
        user = sess.get(User, linking_uid) if linking_uid else None
        if linking_uid and user is None:
            raise GmailAuthError("Your MailMind account no longer exists. Please sign in again.")
        if user is None:  # Google sign-in without an account: the Gmail address is the account
            user = get_or_create_user(sess, email, name, mode="live")
        elif user.gmail_address and user.gmail_address != email:
            # A different Gmail inbox: forget the previous inbox's mail so the two are never mixed.
            Repository(sess, user.id).delete_all_user_data(delete_account=False)
            switched = True
        user.mode = "live"
        user.gmail_address = email
        save_credentials(Repository(sess, user.id), creds)
        uid = user.id
    if switched:
        try:
            from backend.rag.vector_store import get_vector_store
            get_vector_store(uid).reset()
        except Exception as exc:  # the index is rebuilt from the database on the next search anyway
            log.warning("Vector store reset after switching Gmail failed: %s", type(exc).__name__)
    log.info("User %s connected Gmail", uid)
    return uid


def uses_desktop_client() -> bool:
    """True when the OAuth client JSON is a 'Desktop app' client (local, single-machine use)."""
    return oauth_configured() and _client_type() == "installed"


def run_local_flow() -> Any:
    """Desktop OAuth client: opens the browser on this machine and listens on a local port."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    if not oauth_configured():
        raise GmailAuthError("Google OAuth client file not found. See README > Gmail setup.")
    flow = InstalledAppFlow.from_client_config(client_config(), required_scopes())
    return flow.run_local_server(port=0, prompt="consent", authorization_prompt_message="")


def save_credentials(repo: Repository, creds: Any) -> None:
    expiry = creds.expiry.replace(tzinfo=timezone.utc) if getattr(creds, "expiry", None) else None
    repo.save_token(crypto.encrypt(creds.to_json()), list(creds.scopes or []), expiry)


def load_credentials(repo: Repository) -> Any:
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    tok = repo.get_token()
    if tok is None:
        raise GmailAuthError("Gmail is not connected.")
    try:
        info = json.loads(crypto.decrypt(tok.encrypted_token))
    except ValueError as exc:
        raise GmailAuthError(str(exc)) from exc
    try:
        creds = Credentials.from_authorized_user_info(info)
    except ValueError as exc:
        repo.delete_token()
        raise GmailAuthError("Stored Google credentials are incomplete. Please reconnect Gmail.") from exc
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                save_credentials(repo, creds)
                log.info("Refreshed Gmail access token for user %s", repo.user_id)
            except RefreshError as exc:
                repo.delete_token()
                raise GmailAuthError("Google access was revoked or expired. Please reconnect Gmail.") from exc
        else:
            raise GmailAuthError("Stored Google credentials are invalid. Please reconnect Gmail.")
    return creds


def disconnect(repo: Repository) -> bool:
    """Revoke the token at Google (best effort) and delete it locally."""
    tok = repo.get_token()
    if tok is None:
        return False
    try:
        import httpx
        info = json.loads(crypto.decrypt(tok.encrypted_token))
        token = info.get("refresh_token") or info.get("token")
        if token:
            httpx.post("https://oauth2.googleapis.com/revoke", params={"token": token}, timeout=10)
    except Exception as exc:  # revocation is best effort; local deletion always happens
        log.warning("Token revocation request failed: %s", type(exc).__name__)
    repo.delete_token()
    return True


def connected_email(creds: Any) -> tuple[str, str]:
    from googleapiclient.discovery import build

    svc = build("oauth2", "v2", credentials=creds, cache_discovery=False)
    info = svc.userinfo().get().execute()
    return info.get("email", ""), info.get("name", "")


# -------------------------------------------------------------------- fetching

def with_retries(fn: Callable[[], Any], what: str, max_attempts: int = 5) -> Any:
    from googleapiclient.errors import HttpError

    delay = 1.0
    for attempt in range(1, max_attempts + 1):
        try:
            return fn()
        except HttpError as exc:
            status = getattr(exc.resp, "status", 0)
            if status in (429, 500, 502, 503, 504) and attempt < max_attempts:
                log.warning("Gmail %s returned %s; retrying in %.0fs", what, status, delay)
                time.sleep(delay + random.uniform(0, delay / 2))  # jitter avoids synchronised retries
                delay = min(delay * 2, 32)
                continue
            if status in (401, 403):
                raise GmailAuthError(f"Gmail denied access ({status}). Please reconnect.") from exc
            raise GmailAPIError(f"Gmail {what} failed with HTTP {status}") from exc
        except (ConnectionError, TimeoutError, OSError) as exc:
            if attempt < max_attempts:
                log.warning("Network error during Gmail %s; retrying in %.0fs", what, delay)
                time.sleep(delay + random.uniform(0, delay / 2))
                delay = min(delay * 2, 32)
                continue
            raise GmailAPIError(f"Network error during Gmail {what}") from exc
    raise GmailAPIError(f"Gmail {what} failed after retries")


def _b64(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")


def parse_message(msg: dict, replied_threads: set[str]) -> RawEmail:
    payload = msg.get("payload", {})
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
    text_parts, html_parts, attachments = [], [], []

    def walk(part: dict) -> None:
        mime = part.get("mimeType", "")
        body = part.get("body", {})
        if part.get("filename"):
            attachments.append(Attachment(filename=part["filename"], mime_type=mime, size=body.get("size", 0),
                                          attachment_id=body.get("attachmentId")))
        elif mime == "text/plain" and body.get("data"):
            text_parts.append(_b64(body["data"]))
        elif mime == "text/html" and body.get("data"):
            html_parts.append(_b64(body["data"]))
        for p in part.get("parts", []) or []:
            walk(p)

    walk(payload)
    try:
        received = datetime.fromtimestamp(int(msg["internalDate"]) / 1000, tz=timezone.utc)
    except (KeyError, ValueError):
        received = parsedate_to_datetime(headers.get("date")) if headers.get("date") else datetime.now(timezone.utc)
    labels = msg.get("labelIds", [])
    return RawEmail(
        message_id=msg["id"], thread_id=msg.get("threadId", ""), subject=headers.get("subject", "(no subject)"),
        sender=headers.get("from", ""), to=headers.get("to", ""), received_at=received,
        body_text="\n".join(text_parts), body_html="\n".join(html_parts), attachments=attachments,
        is_read="UNREAD" not in labels, is_replied=msg.get("threadId") in replied_threads, is_demo=False)


def fetch_new_messages(repo: Repository, creds: Any) -> list[RawEmail]:
    """Incremental fetch. Updates the stored history id only after a successful fetch."""
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError

    s = get_settings()
    svc = build("gmail", "v1", credentials=creds, cache_discovery=False)
    users = svc.users()
    state = repo.sync_state()
    ids: list[str] = []
    used_history = False
    if state.last_history_id:
        try:
            page = None
            while True:
                resp = with_retries(lambda page=page: users.history().list(userId="me", startHistoryId=state.last_history_id,
                                                                 historyTypes=["messageAdded"], pageToken=page).execute(),
                                    "history.list")
                for h in resp.get("history", []):
                    for m in h.get("messagesAdded", []):
                        ids.append(m["message"]["id"])
                page = resp.get("nextPageToken")
                if not page:
                    break
            used_history = True
        except GmailAPIError as exc:
            if isinstance(exc.__cause__, HttpError) and getattr(exc.__cause__.resp, "status", 0) == 404:
                log.info("History id expired; falling back to time-window sync")
            else:
                raise
    if not used_history:
        page = None
        q = f"newer_than:{s.gmail_initial_sync_days}d -in:chats"
        while len(ids) < s.gmail_max_results:
            resp = with_retries(lambda page=page: users.messages().list(userId="me", q=q, maxResults=min(100, s.gmail_max_results),
                                                              pageToken=page).execute(), "messages.list")
            ids += [m["id"] for m in resp.get("messages", [])]
            page = resp.get("nextPageToken")
            if not page:
                break
    ids = list(dict.fromkeys(ids))[: s.gmail_max_results]
    new_ids = [i for i in ids if repo.get_email_by_message_id(i) is None]

    replied_threads: set[str] = set()
    try:
        resp = with_retries(lambda page=page: users.messages().list(userId="me", q=f"in:sent newer_than:{s.gmail_initial_sync_days}d",
                                                          maxResults=200).execute(), "sent.list")
        replied_threads = {m.get("threadId") for m in resp.get("messages", [])}
    except GmailAPIError:
        log.warning("Could not read sent folder; reply detection may be incomplete")

    out = []
    for mid in new_ids:
        msg = with_retries(lambda mid=mid: users.messages().get(userId="me", id=mid, format="full").execute(), "messages.get")
        if "SENT" in msg.get("labelIds", []) and "INBOX" not in msg.get("labelIds", []):
            continue
        out.append(parse_message(msg, replied_threads))
    profile = with_retries(lambda: users.getProfile(userId="me").execute(), "getProfile")
    state.last_history_id = str(profile.get("historyId"))
    return out
