"""Page: Important emails with filters and explanations."""
from __future__ import annotations

from datetime import datetime, time, timedelta

import streamlit as st

from backend.schemas.email_schema import CATEGORIES
from backend.utils import clock
from frontend.components import email_card, email_detail


def render(svc, status) -> None:
    st.title("Important emails")
    c1, c2, c3 = st.columns(3)
    prios = c1.multiselect("Priority", ["Critical", "High", "Medium", "Low"], default=["Critical", "High"])
    cats = c2.multiselect("Category", CATEGORIES)
    days = c3.selectbox("Received", ["Any time", "Last 24 hours", "Last 7 days", "Last 30 days"])
    date_from = None
    if days != "Any time":
        date_from = clock.now() - {"Last 24 hours": timedelta(days=1), "Last 7 days": timedelta(days=7),
                                   "Last 30 days": timedelta(days=30)}[days]
    rows = svc.important_emails(priorities=prios or None, categories=cats or None, date_from=date_from)
    st.caption(f"{len(rows)} emails. Spam and phishing are excluded (see Spam & Security). Sorted by priority and score.")
    for e in rows:
        email_card(e)
        with st.expander("Open email and explanation"):
            email_detail(svc, e["id"], "imp")
