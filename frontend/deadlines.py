"""Page: Deadlines (Module D) with change history and calendar hand-off."""
from __future__ import annotations

import streamlit as st

from frontend.components import badge, esc

WINDOWS = {"Upcoming": "upcoming", "Today": "today", "Tomorrow": "tomorrow", "This week": "week", "Overdue": "overdue",
           "Completed": "completed", "Needs verification": "verify", "All (incl. superseded)": "all"}


def render(svc, status) -> None:
    st.title("Deadlines")
    label = st.radio("Filter", list(WINDOWS), horizontal=True)
    rows = svc.deadlines(WINDOWS[label], include_superseded=label.startswith("All"))
    st.caption(f"{len(rows)} items. Deadlines are never overwritten: revised notices supersede earlier ones, which stay visible "
               "under 'All'.")
    for d in rows:
        with st.container(border=True):
            flags = ""
            if d["needs_verification"]:
                flags += badge("Verify date", "High")
            if d["status"] in ("Superseded", "Cancelled"):
                flags += badge(d["status"], "Low")
            if d["change_type"]:
                flags += badge(d["change_type"], "Medium")
            st.markdown(f"**{esc(d['title'])}** {badge(d['priority'])} {badge(d['kind'], 'cat')} {flags}", unsafe_allow_html=True)
            st.caption(f"{d['deadline_human']} ({d['relative']}) · confidence {d['confidence']:.2f} · status {d['status']} · "
                       f"source: \"{d['source_subject']}\" ({d['source_received']})")
            st.caption(f"Evidence: \"{d['evidence'][:250]}\"")
            if d["needs_verification"]:
                st.warning(d["verification_reason"])
            c1, c2, _ = st.columns([1, 1, 3])
            if d["status"] == "Pending" and c1.button("Mark done", key=f"dl-done-{d['id']}"):
                svc.set_deadline_status(d["id"], "Completed"); st.rerun()
            if d["deadline"] and d["status"] == "Pending" and c2.button("Add to calendar", key=f"dl-cal-{d['id']}"):
                st.session_state["calendar_deadline"] = d["id"]
                st.session_state["page"] = "Calendar"
                st.rerun()
    st.subheader("Change history")
    for c in svc.deadline_changes():
        st.markdown(f"- **{esc(c['type'])}**: {esc(c['note'])} ({esc(c['old_value'] or '-')} → {esc(c['new_value'] or '-')})")
