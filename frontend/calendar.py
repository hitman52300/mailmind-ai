"""Page: Calendar - extracted dates and the confirm-before-create Google Calendar workflow (Module H)."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime

import streamlit as st

from backend.services.calendar_service import CalendarError
from frontend.components import badge, esc


def _confirm_panel(svc, deadline_id: int) -> None:
    try:
        prev = st.session_state.get("cal_preview")
        if not prev or prev.get("deadline_id") != deadline_id:
            prev = svc.calendar_prepare(deadline_id)
            st.session_state["cal_preview"] = prev
    except CalendarError as exc:
        st.error(str(exc))
        return
    if prev.get("duplicate"):
        st.info(prev["message"])
        return
    with st.container(border=True):
        st.markdown("#### Confirm calendar event")
        st.markdown(f"**Title:** {esc(prev['title'])}  \n**Starts:** {esc(prev['start'])}  \n**Ends:** {esc(prev['end'])}  \n"
                    f"**Time zone:** {esc(prev['timezone'])}  \n**Source email:** {esc(prev['source_email']['subject'])} "
                    f"({esc(prev['source_email']['received_at'])})")
        st.text_area("Description", prev["description"], height=140, disabled=True)
        for w in prev["warnings"]:
            st.warning(w)
        if not prev["calendar_available"]:
            st.info("Google Calendar write access is not enabled/authorised. Confirming keeps the deadline in your MailMind "
                    "dashboard and gives you an .ics file to import.")
        c1, c2 = st.columns(2)
        if c1.button("Confirm and add", type="primary"):
            res = svc.calendar_confirm(deadline_id, prev["confirmation_token"])
            st.session_state.pop("cal_preview", None)
            st.session_state.pop("calendar_deadline", None)
            st.session_state["cal_result"] = res
            st.rerun()
        if c2.button("Cancel"):
            st.session_state.pop("cal_preview", None)
            st.session_state.pop("calendar_deadline", None)
            st.rerun()


def render(svc, status) -> None:
    st.title("Calendar")
    res = st.session_state.pop("cal_result", None)
    if res:
        if res["status"] == "created":
            st.success("Event created in Google Calendar." + (" (it already existed)" if res.get("duplicate") else ""))
        else:
            st.info(res.get("message", ""))
            if res.get("ics"):
                st.download_button("Download .ics", res["ics"], file_name="mailmind-deadline.ics", mime="text/calendar")
    if st.session_state.get("calendar_deadline"):
        _confirm_panel(svc, st.session_state["calendar_deadline"])
    items = [d for d in svc.calendar_items() if d["status"] in ("Pending", "Completed")]
    by_day = defaultdict(list)
    for d in items:
        by_day[datetime.fromisoformat(d["deadline"]).date()].append(d)
    st.caption("Extracted deadlines and events by day. Nothing is added to Google Calendar without your confirmation.")
    for day in sorted(by_day):
        st.markdown(f"#### {day.strftime('%A, %d %B %Y')}")
        for d in by_day[day]:
            c1, c2 = st.columns([5, 1])
            c1.markdown(f"{datetime.fromisoformat(d['deadline']).strftime('%I:%M %p')} · **{esc(d['title'])}** "
                        f"{badge(d['priority'])} {badge(d['kind'], 'cat')}"
                        + (f" {badge('in calendar', 'Legitimate')}" if d["calendar_status"] == "created" else ""),
                        unsafe_allow_html=True)
            if d["status"] == "Pending" and c2.button("Add", key=f"cal-{d['id']}"):
                st.session_state["calendar_deadline"] = d["id"]
                st.session_state.pop("cal_preview", None)
                st.rerun()
