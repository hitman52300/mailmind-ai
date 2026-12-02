"""MailMind AI - Streamlit entry point.  Run:  streamlit run app.py"""
from __future__ import annotations

import time

import streamlit as st

from config import get_settings
from backend.database.connection import init_db
from backend.services.app_service import MailMindService
from frontend import assistant, calendar, dashboard, deadlines, email_explorer, important_emails, security, settings, tasks
from frontend.components import demo_banner, inject_css
from backend.utils.logging_config import get_logger

log = get_logger("ui")

st.set_page_config(page_title="MailMind AI", page_icon="✉️", layout="wide")
inject_css()


@st.cache_resource
def _init() -> bool:
    get_settings().validate_for_production()
    init_db()
    return True


_init()

PAGES = {
    "Overview": dashboard.render,
    "Important Emails": important_emails.render,
    "Spam & Security": security.render,
    "Urgent Tasks": tasks.render_urgent,
    "All Tasks": tasks.render_all,
    "Deadlines": deadlines.render,
    "AI Email Assistant": assistant.render,
    "Email Explorer": email_explorer.render,
    "Calendar": calendar.render,
    "Settings": settings.render,
}


def handle_oauth_redirect() -> None:
    """Google sends the browser back to this page with ?code=...&state=... after sign-in."""
    params = st.query_params
    if "state" not in params or ("code" not in params and "error" not in params):
        return
    from backend.services import gmail_service

    state, code, error = params.get("state", ""), params.get("code", ""), params.get("error", "")
    st.query_params.clear()  # never leave the one-time code in the address bar
    if error:
        st.session_state["login_error"] = f"Google sign-in was cancelled or failed ({error})."
        return
    try:
        with st.spinner("Finishing Google sign-in..."):
            uid = gmail_service.complete_login(state, code)
    except gmail_service.GmailAuthError as exc:
        st.session_state["login_error"] = str(exc)
        return
    except Exception:
        log.exception("Google sign-in failed")
        st.session_state["login_error"] = "Google sign-in failed. Please try again."
        return
    st.session_state["user_id"] = uid
    st.session_state["needs_initial_sync"] = True


def _demo_card() -> None:
    st.markdown("#### Demo Mode")
    if not get_settings().enable_demo:
        st.write("Demo Mode is turned off on this deployment.")
        return
    st.write("Explore with 47 labelled synthetic sample emails. No Google account or API key needed.")
    if st.button("Enter Demo Mode", type="primary"):
        with st.spinner("Loading and analysing the sample inbox..."):
            st.session_state["user_id"] = MailMindService.demo_login(load=True)
        st.rerun()


def _live_card() -> None:
    from backend.services import gmail_service

    st.markdown("#### Live Mode (Gmail)")
    st.write("Sign in with Google OAuth. MailMind requests **read-only** Gmail access and never asks for your password.")
    if not gmail_service.oauth_configured():
        st.info(f"OAuth client not configured. Place your Google OAuth client JSON at "
                f"`{get_settings().google_client_secrets_file}` or set MAILMIND_GOOGLE_CLIENT_SECRETS_JSON (see README).")
        return
    if gmail_service.uses_desktop_client():
        # Desktop OAuth client: the browser opens on this computer (local / packaged .exe use only).
        if st.button("Connect Gmail"):
            try:
                with st.spinner("Complete the Google sign-in in the browser window that opened..."):
                    uid = MailMindService.live_login_local()
                st.session_state["user_id"] = uid
                st.session_state["needs_initial_sync"] = True
                st.rerun()
            except Exception as exc:
                log.warning("Local Google sign-in failed: %s", type(exc).__name__)
                st.error(f"Google sign-in failed: {exc}")
        return
    # Web OAuth client: redirect flow that works on a hosted server.
    # Reuse one pending sign-in per browser session instead of creating a new one on every rerun.
    cached = st.session_state.get("oauth_url")
    if not cached or time.time() - cached[1] > get_settings().oauth_state_ttl_seconds / 2:
        try:
            url = gmail_service.start_web_flow(None, redirect_uri=get_settings().ui_base_url.rstrip("/") + "/")
        except gmail_service.GmailAuthError as exc:
            st.error(str(exc))
            return
        st.session_state["oauth_url"] = (url, time.time())
    url = st.session_state["oauth_url"][0]
    st.link_button("Sign in with Google", url, type="primary")


def landing() -> None:
    st.title("MailMind AI")
    st.markdown("##### Intelligent email, deadline and task management agent")
    st.write("MailMind reads your inbox, flags spam and phishing, finds important notices, extracts deadlines and action "
             "items, and answers questions about your emails with citations.")
    if err := st.session_state.pop("login_error", None):
        st.error(err)
    c1, c2 = st.columns(2)
    with c1, st.container(border=True):
        _demo_card()
    with c2, st.container(border=True):
        _live_card()


def main() -> None:
    handle_oauth_redirect()
    uid = st.session_state.get("user_id")
    if not uid:
        landing()
        return
    svc = MailMindService(uid)
    try:
        status = svc.status()
    except Exception:
        st.session_state.clear()
        st.rerun()
        return
    with st.sidebar:
        st.markdown("### ✉️ MailMind AI")
        st.caption(status["user"]["email"])
        page = st.radio("Navigate", list(PAGES), key="page", label_visibility="collapsed")
        st.divider()
        if st.button("Sync inbox", width="stretch"):
            with st.spinner("Synchronising..."):
                res = svc.synchronize_inbox()
            (st.success if res.get("ok") else st.error)(
                f"{res.get('stored', 0)} new, {res.get('skipped_existing', 0)} already processed" if res.get("ok") else res.get("error"))
        if status["sync"]["status"] == "error":
            st.error(status["sync"]["error"])
        st.caption(f"Model: {status['llm']} ({'online' if status['llm_available'] else 'offline - rules'})")
        if st.button("Log out", width="stretch"):
            st.session_state.clear()
            st.rerun()
    if st.session_state.pop("needs_initial_sync", False):
        with st.spinner("Fetching and analysing your emails..."):
            res = svc.synchronize_inbox()
        if not res.get("ok"):
            st.error(res.get("error"))
    demo_banner(status)
    PAGES[page](svc, status)


main()
