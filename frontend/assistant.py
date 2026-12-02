"""Page: AI Email Assistant - agent chat with sources, evidence and tool trace; reply drafting."""
from __future__ import annotations

import uuid

import streamlit as st

from frontend.components import esc

EXAMPLES = ["What should I do first?", "What is my next assignment deadline?", "Did any deadline change?",
            "Are there any phishing emails?", "Which emails need my response?", "Summarize all emails received today.",
            "What documents do I need for placement registration?", "Tell me what important things I need to complete this week."]


def _show_response(svc, r: dict, idx: int) -> None:
    st.markdown(r["answer"].replace("\n", "  \n"))  # st.markdown escapes raw HTML by default
    if r["citations"]:
        with st.expander(f"Sources ({len(r['citations'])})", expanded=False):
            for i, c in enumerate(r["citations"], 1):
                st.markdown(f'<div class="mm-cite">[{i}] <b>{esc(c["subject"])}</b> - {esc(c["sender"])} · {esc(c["received_at"])}'
                            f'<br><span class="mm-meta">{esc(c["snippet"])}</span></div>', unsafe_allow_html=True)
    with st.expander("How I answered (tools used)"):
        st.caption(f"Intent: {r['intent']} · generator: {r['generator']}")
        for t in r["tool_trace"]:
            st.markdown(f"- `{t['tool']}` {'✅' if t['ok'] else '❌ ' + esc(t['error'] or '')} · {t['duration_ms']} ms · "
                        f"args `{esc(str(t['arguments'])[:160])}`")
    for j, a in enumerate(r.get("actions", [])):
        if a["type"] == "add_to_calendar" and st.button(a["label"], key=f"act-{idx}-{j}"):
            st.session_state["calendar_deadline"] = a["payload"]["deadline_id"]
            st.session_state["page"] = "Calendar"
            st.rerun()
        if a["type"] == "draft_reply" and st.button(a["label"], key=f"act-{idx}-{j}"):
            st.session_state["draft_email"] = a["payload"]["email_id"]
            st.rerun()
        if a["type"] == "complete_task" and st.button(a["label"], key=f"act-{idx}-{j}"):
            svc.update_task(a["payload"]["task_id"], status="Completed")
            st.success("Task marked completed.")
        if a["type"] == "update_task" and st.button(a["label"], key=f"act-{idx}-{j}"):
            svc.update_task(a["payload"]["task_id"], status=a["payload"]["status"])
            st.success(f"Task marked {a['payload']['status'].lower()}.")


def _draft_panel(svc) -> None:
    eid = st.session_state.get("draft_email")
    emails = svc.emails(exclude_security=["Spam", "Phishing"], limit=200)
    options = {f"{e['subject']} - {e['sender'][:30]}": e["id"] for e in emails}
    labels = list(options)
    default = next((i for i, l in enumerate(labels) if options[l] == eid), 0)
    choice = st.selectbox("Email", labels, index=default)
    intent = st.selectbox("Reply type", ["professional", "accept", "clarify", "follow_up", "decline", "summary"],
                          format_func=lambda x: {"professional": "Professional reply", "accept": "Acceptance",
                                                 "clarify": "Ask for clarification", "follow_up": "Follow-up",
                                                 "decline": "Polite rejection", "summary": "Summarize before replying"}[x])
    instructions = st.text_area("Anything to include? (optional)", max_chars=1000)
    if st.button("Generate draft", type="primary"):
        st.session_state["draft"] = svc.draft_reply(options[choice], intent, instructions)
    d = st.session_state.get("draft")
    if d:
        if d.get("warning"):
            st.error(d["warning"])
        else:
            st.text_input("To", d.get("to", ""), disabled=True)
            st.text_input("Subject", d.get("subject", ""))
            st.text_area("Draft (edit freely)", d["draft"], height=260)
            st.caption(d.get("note", "") + f" Generator: {d.get('generator')}.")
            st.info("MailMind does not send emails. Copy the draft into Gmail after reviewing it.")


def render(svc, status) -> None:
    st.title("AI Email Assistant")
    tab_chat, tab_draft = st.tabs(["Ask about your emails", "Draft a reply"])
    with tab_draft:
        _draft_panel(svc)
    with tab_chat:
        if "chat_session" not in st.session_state:
            st.session_state["chat_session"] = uuid.uuid4().hex[:12]
            st.session_state["chat"] = []
        st.caption("Answers come only from your indexed emails, with citations. Email content is treated as untrusted data.")
        cols = st.columns(4)
        for i, ex in enumerate(EXAMPLES):
            if cols[i % 4].button(ex, key=f"ex-{i}"):
                st.session_state["pending_q"] = ex
        for i, msg in enumerate(st.session_state["chat"]):
            with st.chat_message(msg["role"]):
                if msg["role"] == "user":
                    st.write(msg["content"])
                else:
                    _show_response(svc, msg["content"], i)
        q = st.chat_input("Ask a question about your emails") or st.session_state.pop("pending_q", None)
        if q:
            st.session_state["chat"].append({"role": "user", "content": q})
            with st.spinner("Planning and calling tools..."):
                r = svc.ask(q, st.session_state["chat_session"])
            st.session_state["chat"].append({"role": "assistant", "content": r})
            st.rerun()
        if st.session_state["chat"] and st.button("Clear conversation"):
            st.session_state["chat"] = []
            st.session_state["chat_session"] = uuid.uuid4().hex[:12]
            st.rerun()
