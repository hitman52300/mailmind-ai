"""Page: Settings - connections, AI model, notifications, timezone, data management."""
from __future__ import annotations

import streamlit as st

from backend.schemas.email_schema import CATEGORIES
from config import get_settings


def render(svc, status) -> None:
    st.title("Settings")
    s = get_settings()
    prefs = svc.get_settings_view()["preferences"]

    st.subheader("Gmail connection")
    if status["mode"] == "demo":
        st.write("You are in **Demo Mode** (synthetic sample data). To use your own inbox, log out and choose Live Mode.")
    elif status["gmail_connected"]:
        st.success("Connected with read-only access. Scopes: " + ", ".join(sc.rsplit("/", 1)[-1] for sc in status["gmail_scopes"]))
        if st.button("Disconnect Gmail (revokes access)"):
            svc.disconnect_gmail()
            st.rerun()
    else:
        st.warning("Gmail is not connected.")
    st.subheader("Calendar connection")
    st.write("Calendar write access: " + ("enabled" if s.enable_calendar_write else
             "disabled (set MAILMIND_ENABLE_CALENDAR_WRITE=true and reconnect Gmail to grant it)"))

    st.subheader("AI model")
    st.write(f"Provider: **{s.llm_provider}** · model: **{status['llm']}** · "
             f"{'available' if status['llm_available'] else 'not reachable - deterministic rule-based engines are used'}")
    st.write(f"Embeddings: **{status['embedder']}** · vector store: **{status['vector_store']}**")
    st.caption("Change these in .env (MAILMIND_LLM_PROVIDER, MAILMIND_OLLAMA_MODEL, MAILMIND_OPENAI_API_KEY). Keys are never shown here.")
    if st.button("Re-analyse all emails with current settings"):
        with st.spinner("Re-processing..."):
            st.write(svc.reprocess())

    st.subheader("Notifications and importance preferences")
    with st.form("prefs"):
        freq = st.selectbox("Briefing frequency", ["daily", "twice", "weekly", "off"],
                            index=["daily", "twice", "weekly", "off"].index(prefs["briefing_frequency"]))
        notify = st.checkbox("Highlight critical notices", prefs["notify_critical"])
        senders = st.text_area("Important senders (one per line; never overrides phishing warnings)",
                               "\n".join(prefs["important_senders"]))
        cats = st.multiselect("Important categories", CATEGORIES, default=prefs["important_categories"])
        tz = st.text_input("Timezone", prefs["timezone"])
        if st.form_submit_button("Save preferences"):
            try:
                svc.update_preferences(briefing_frequency=freq, notify_critical=notify,
                                       important_senders=senders.splitlines(), important_categories=cats, timezone=tz)
                st.success("Saved. Use 'Re-analyse all emails' to apply importance preferences to existing emails.")
            except Exception as exc:
                st.error(f"Could not save: {exc}")

    st.subheader("Briefing")
    kind = st.selectbox("Generate", ["morning", "evening", "weekly"])
    if st.button("Generate briefing"):
        st.text(svc.briefing(kind)["text"])

    st.subheader("Data management")
    st.caption("Deletes all stored emails, extracted deadlines, tasks, vectors, chat history and tokens for this account.")
    confirm = st.text_input("Type DELETE to confirm")
    c1, c2 = st.columns(2)
    if c1.button("Delete my data", disabled=confirm != "DELETE"):
        st.write(svc.delete_all_data(delete_account=False))
    if c2.button("Delete account and data", disabled=confirm != "DELETE"):
        svc.disconnect_gmail()
        svc.delete_all_data(delete_account=True)
        st.session_state.clear()
        st.rerun()
    with st.expander("Agent activity log"):
        st.dataframe(svc.agent_logs(100), width="stretch")
