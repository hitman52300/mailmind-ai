"""Page: Spam & Security (Module K)."""
from __future__ import annotations

import streamlit as st

from frontend.components import badge, email_detail, esc, metric


def render(svc, status) -> None:
    st.title("Spam & Security")
    o = svc.security_overview()
    c = st.columns(4)
    metric("Spam", o["total_spam"], c[0])
    metric("Phishing alerts", o["phishing"], c[1])
    metric("Low-risk flags", o["suspicious"], c[2])
    metric("Promotional", o["promotional"], c[3])
    st.caption("MailMind never deletes emails, clicks links or opens attachments. Phishing needs at least two independent "
               "signal groups (deception + request); a single keyword never flags an email. Automated checks are not a "
               "guarantee of safety.")
    st.subheader("Recently detected threats")
    if not o["threats"]:
        st.success("No spam or phishing detected.")
    for e in o["threats"]:
        st.markdown(f'<div class="mm-card"><h4>{esc(e["subject"])}</h4><div class="mm-meta">{esc(e["sender"])} · '
                    f'{esc(e["received_human"])}</div>{badge(e["security"])} {badge("Risk: " + e["risk_level"], "Low")} '
                    f'<span class="mm-meta">spam probability {e["spam_probability"]:.2f} · confidence {e["security_confidence"]:.2f}</span>'
                    + "".join(f'<p class="mm-reason">• {esc(r)}</p>' for r in e["security_reasons"][:5])
                    + f'<p class="mm-reason"><b>Recommended:</b> {esc(e["security_recommendation"])}</p></div>',
                    unsafe_allow_html=True)
        with st.expander("Details / mark as not spam"):
            email_detail(svc, e["id"], "sec")
    if o["low_risk_flags"]:
        st.subheader("Single suspicious indicators (not enough for a phishing verdict)")
        for e in o["low_risk_flags"]:
            st.markdown(f"- {esc(e['subject'])} - {esc('; '.join(e['security_reasons'][1:3]))}")
    st.subheader("Promotional emails (not spam)")
    for e in o["promotions"]:
        st.markdown(f"- {esc(e['subject'])} · {esc(e['sender'])}")
