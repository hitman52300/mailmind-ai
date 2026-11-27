"""MailMind AI - Streamlit entry point.  Run:  streamlit run app.py"""
from __future__ import annotations

import streamlit as st

from config import get_settings
from backend.database.connection import init_db
from backend.services.app_service import MailMindService
from frontend import assistant, calendar, dashboard, deadlines, email_explorer, important_emails, security, settings, tasks
from frontend.components import demo_banner, inject_css

st.set_page_config(page_title="MailMind AI", page_icon="✉️", layout="wide")
inject_css()


@st.cache_resource
def _init() -> bool:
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


def landing() -> None:
    st.title("MailMind AI")
    st.markdown("##### Intelligent email, deadline and task management agent")
    st.write("MailMind reads your inbox, flags spam and phishing, finds important notices, extracts deadlines and action "
             "items, and answers questions about your emails with citations.")
    c1, c2 = st.columns(2)
    with c1, st.container(border=True):
        st.markdown("#### Demo Mode")
        st.write("Explore with 47 labelled synthetic sample emails. No Google account or API key needed.")
        if st.button("Enter Demo Mode", type="primary"):
            with st.spinner("Loading and analysing the sample inbox..."):
                st.session_state["user_id"] = MailMindService.demo_login(load=True)
            st.rerun()
    with c2, st.container(border=True):
        st.markdown("#### Live Mode (Gmail)")
        st.write("Sign in with Google OAuth. MailMind requests **read-only** Gmail access and never asks for your password.")
        from backend.services import gmail_service
        if not gmail_service.oauth_configured():
            st.info(f"OAuth client not configured. Place your Google OAuth client JSON at "
                    f"`{get_settings().google_client_secrets_file}` (see README).")
        elif st.button("Connect Gmail"):
            try:
                with st.spinner("Complete the Google sign-in in the browser window that opened..."):
                    uid = MailMindService.live_login_local()
                st.session_state["user_id"] = uid
                with st.spinner("Fetching and analysing your emails..."):
                    res = MailMindService(uid).synchronize_inbox()
                if not res.get("ok"):
                    st.error(res.get("error"))
                st.rerun()
            except Exception as exc:
                st.error(f"Google sign-in failed: {exc}")


def main() -> None:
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
    demo_banner(status)
    PAGES[page](svc, status)


main()
