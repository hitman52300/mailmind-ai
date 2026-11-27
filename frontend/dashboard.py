"""Page: Overview dashboard (Module Q)."""
from __future__ import annotations

import plotly.graph_objects as go
import streamlit as st

from frontend.components import SERIES, badge, email_card, esc, metric


def _bar(labels, values, title):
    fig = go.Figure(go.Bar(x=values, y=labels, orientation="h", marker=dict(color=SERIES, cornerradius=4),
                           hovertemplate="%{y}: %{x}<extra></extra>", text=values, textposition="outside"))
    fig.update_layout(title=dict(text=title, font=dict(size=14, color="#14213d")), height=300, margin=dict(l=10, r=30, t=40, b=10),
                      plot_bgcolor="#ffffff", paper_bgcolor="#ffffff", xaxis=dict(showgrid=True, gridcolor="#f0f0f0", zeroline=False),
                      yaxis=dict(autorange="reversed"), font=dict(color="#374151", size=12), bargap=0.35)
    return fig


def render(svc, status) -> None:
    d = svc.dashboard()
    s = d["stats"]
    name = status["user"]["name"] or status["user"]["email"]
    st.title(f"Welcome, {name.split('(')[0].strip()}")
    conn = "Demo dataset" if status["mode"] == "demo" else ("Gmail connected (read-only)" if status["gmail_connected"] else "Gmail not connected")
    st.caption(f"{conn} · last sync {status['sync']['last_sync']} · AI model: {status['llm']}"
               f"{'' if status['llm_available'] else ' (offline - rule-based engines active)'} · {d['now']}")
    cols = st.columns(5)
    for col, (label, key) in zip(cols, [("Emails processed", "total_processed"), ("Important", "important"),
                                        ("Critical notices", "critical"), ("Pending tasks", "pending_tasks"),
                                        ("Upcoming deadlines (7d)", "upcoming_deadlines")]):
        metric(label, s[key], col)
    cols = st.columns(5)
    for col, (label, key) in zip(cols, [("Overdue tasks", "overdue_tasks"), ("Unanswered", "unanswered"),
                                        ("Spam", "spam"), ("Phishing alerts", "suspicious"), ("Promotional", "promotional")]):
        metric(label, s[key], col)
    if s["failed"]:
        st.warning(f"{s['failed']} emails failed to process. See Email Explorer for details.")

    st.subheader("What should I do next?")
    st.markdown(f'<div class="mm-card">{esc(d["recommendation"])}</div>', unsafe_allow_html=True)
    for r in d["next_actions"][:5]:
        st.markdown(f'<div class="mm-card"><h4>{esc(r["title"])}</h4><div class="mm-meta">{badge(r["bucket"], "Medium")} '
                    f'{esc(r["deadline_human"])} · score {r["score"]} · from "{esc(r["source_subject"])}"</div>'
                    f'<p class="mm-reason">{esc(r["why"])}. <b>Next step:</b> {esc(r["suggested_next_step"])}</p></div>',
                    unsafe_allow_html=True)

    left, right = st.columns([3, 2])
    with left:
        st.subheader("Critical notices")
        for e in d["critical_notices"]:
            email_card(e)
    with right:
        st.subheader("Upcoming deadlines")
        for dl in d["upcoming"]:
            st.markdown(f'<div class="mm-card"><h4>{esc(dl["title"])}</h4><div class="mm-meta">{esc(dl["deadline_human"])} '
                        f'({esc(dl["relative"])})</div>{badge(dl["priority"])}</div>', unsafe_allow_html=True)
        cats = dict(sorted(d["categories"].items(), key=lambda kv: -kv[1]))
        st.plotly_chart(_bar(list(cats), list(cats.values()), "Emails by category"), width="stretch")
        with st.expander("Table view"):
            st.table({"Category": list(cats), "Emails": list(cats.values())})
    st.subheader("Recent email activity")
    for e in d["recent"][:6]:
        email_card(e, show_reason=False)
