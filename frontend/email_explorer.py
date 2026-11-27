"""Page: Email Explorer - searchable history with filters and hybrid semantic search."""
from __future__ import annotations

from datetime import datetime, time

import streamlit as st

from backend.schemas.email_schema import CATEGORIES
from backend.utils import clock
from frontend.components import email_card, email_detail, esc


def render(svc, status) -> None:
    st.title("Email Explorer")
    q = st.text_input("Search (keyword match on subject, sender and body)", max_chars=200)
    c1, c2, c3, c4 = st.columns(4)
    cats = c1.multiselect("Category", CATEGORIES)
    prios = c2.multiselect("Priority", ["Critical", "High", "Medium", "Low"])
    sender = c3.selectbox("Sender", ["Any"] + svc.senders())
    dates = c4.date_input("Received between", value=())
    df = dt = None
    if isinstance(dates, tuple) and len(dates) == 2:
        df = datetime.combine(dates[0], time.min, clock.tz())
        dt = datetime.combine(dates[1], time.max, clock.tz())
    rows = svc.emails(categories=cats or None, priorities=prios or None, sender=None if sender == "Any" else sender,
                      search=q or None, date_from=df, date_to=dt)
    if q:
        with st.expander("Semantic + BM25 hybrid search results"):
            for r in svc.search(q):
                st.markdown(f"- **{esc(r['subject'])}** (score {r['score']}, via {', '.join(r['sources'])}): {esc(r['text'][:160])}")
    st.caption(f"{len(rows)} emails")
    for e in rows:
        email_card(e, show_reason=False)
        with st.expander("Open"):
            email_detail(svc, e["id"], "exp")
