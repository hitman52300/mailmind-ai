"""Shared UI pieces: styling, badges, cards and the email detail panel."""
from __future__ import annotations

import html

import streamlit as st

ACCENT = "#1f4e9c"
SERIES = "#257de0"  # single-series chart colour (validated reference palette, slot 1)

CSS = """
<style>
:root { --mm-navy:#14213d; --mm-text:#1f2937; --mm-muted:#6b7280; --mm-border:#e5e7eb; --mm-bg:#f7f8fa; --mm-accent:#1f4e9c; }
html, body, [class*="css"] { font-family: "Inter", "Segoe UI", system-ui, sans-serif; color: var(--mm-text); }
.stApp { background: var(--mm-bg); }
section[data-testid="stSidebar"] { background:#ffffff; border-right:1px solid var(--mm-border); }
h1, h2, h3 { color: var(--mm-navy); font-weight: 600; letter-spacing: -0.01em; }
.mm-card { background:#fff; border:1px solid var(--mm-border); border-radius:12px; padding:16px 18px; margin-bottom:12px; }
.mm-card h4 { margin:0 0 4px 0; font-size:1rem; color:var(--mm-navy); }
.mm-meta { color:var(--mm-muted); font-size:0.82rem; }
.mm-metric { background:#fff; border:1px solid var(--mm-border); border-radius:12px; padding:14px 16px; }
.mm-metric .v { font-size:1.7rem; font-weight:600; color:var(--mm-navy); line-height:1.1; }
.mm-metric .l { font-size:0.8rem; color:var(--mm-muted); text-transform:uppercase; letter-spacing:0.04em; }
.mm-badge { display:inline-block; padding:1px 9px; border-radius:999px; font-size:0.74rem; font-weight:600;
            border:1px solid transparent; margin-right:4px; }
.b-Critical { background:#fdecec; color:#a61b1b; border-color:#f5c2c2; }
.b-High { background:#fff4e5; color:#8a4b00; border-color:#f6d7a7; }
.b-Medium { background:#eef4ff; color:#1f4e9c; border-color:#c9d8f5; }
.b-Low { background:#f3f4f6; color:#4b5563; border-color:#e5e7eb; }
.b-Phishing { background:#fdecec; color:#a61b1b; border-color:#f5c2c2; }
.b-Spam { background:#fbeaf2; color:#8a1d4f; border-color:#f1c4d9; }
.b-Promotional { background:#f3f4f6; color:#4b5563; border-color:#e5e7eb; }
.b-Legitimate { background:#ecf8f0; color:#17663a; border-color:#c6e9d3; }
.b-cat { background:#fff; color:#374151; border-color:#d1d5db; font-weight:500; }
.mm-reason { color:#374151; font-size:0.86rem; margin:6px 0 0 0; }
.mm-banner { background:#fff8e6; border:1px solid #f3dfa6; border-radius:10px; padding:8px 12px; font-size:0.85rem; color:#6b4e00; }
.mm-cite { background:#f9fafb; border-left:3px solid var(--mm-accent); padding:6px 10px; margin:4px 0; border-radius:4px; font-size:0.85rem; }
div.stButton > button { border-radius:8px; border:1px solid var(--mm-border); }
div.stButton > button[kind="primary"] { background: var(--mm-accent); border-color: var(--mm-accent); }
</style>
"""

PRIORITY_ICON = {"Critical": "▲", "High": "●", "Medium": "◆", "Low": "○"}


def inject_css() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


def esc(s) -> str:
    """All email-derived text is escaped before rendering (emails are untrusted).

    HTML is escaped, and the characters that build Markdown links/images ([ ] ( )) plus the $ that starts
    LaTeX are turned into HTML entities. Entities display correctly both in Markdown and inside HTML cards,
    so an email can never inject a clickable link or a remote (tracking) image into the UI.
    """
    out = html.escape(str(s or ""))
    for ch, ent in (("[", "&#91;"), ("]", "&#93;"), ("(", "&#40;"), (")", "&#41;"), ("$", "&#36;")):
        out = out.replace(ch, ent)
    return out


def badge(text: str, cls: str | None = None) -> str:
    icon = PRIORITY_ICON.get(text, "")
    return f'<span class="mm-badge b-{esc(cls or text)}">{icon + " " if icon else ""}{esc(text)}</span>'


def metric(label: str, value, col=None) -> None:
    target = col or st
    target.markdown(f'<div class="mm-metric"><div class="v">{esc(value)}</div><div class="l">{esc(label)}</div></div>',
                    unsafe_allow_html=True)


def email_card(e: dict, show_reason: bool = True) -> None:
    sec = e.get("security")
    badges = badge(e["priority"] or "Low") + badge(e["category"] or "Uncategorised", "cat")
    if sec and sec != "Legitimate":
        badges += badge(sec)
    reason = ""
    if show_reason and e.get("importance_reasons"):
        reason = f'<p class="mm-reason"><b>Why:</b> {esc("; ".join(e["importance_reasons"][1:4]))}</p>'
    st.markdown(
        f'<div class="mm-card"><h4>{esc(e["subject"])}</h4>'
        f'<div class="mm-meta">{esc(e["sender"])} · {esc(e["received_human"])} · score {e["importance_score"]}</div>'
        f'<div style="margin:6px 0">{badges}</div><div>{esc(e["summary"])}</div>{reason}</div>',
        unsafe_allow_html=True)


def demo_banner(status: dict) -> None:
    if status["mode"] == "demo":
        st.markdown('<div class="mm-banner">Demo Mode: showing <b>synthetic sample emails</b> (fictional institution and '
                    f'people). The clock is fixed at {esc(status["now"])} so results are reproducible.</div>',
                    unsafe_allow_html=True)


def email_detail(svc, email_id: int, key: str) -> None:
    d = svc.email_detail(email_id)
    if not d:
        st.warning("Email not found.")
        return
    st.markdown(f"**From:** {esc(d['sender'])}  \n**Received:** {esc(d['received_human'])}  \n"
                f"**Category:** {esc(d['category'])} (confidence {d['category_confidence']:.2f}) · "
                f"**Priority:** {esc(d['priority'])} · **Security:** {esc(d['security_class'])}", unsafe_allow_html=True)
    tabs = st.tabs(["Email", "Why this priority", "Deadlines & tasks", "Security", "Correct"])
    with tabs[0]:
        st.text(d["body"])
        if d["attachments"]:
            st.caption("Attachments (not opened by MailMind): " + ", ".join(a["filename"] for a in d["attachments"]))
    with tabs[1]:
        st.write(d["classification_reason"])
        for r in d["importance_reasons"]:
            st.markdown(f"- {esc(r)}")
        if d["importance_factors"]:
            st.caption("Factors (0-100): " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in d["importance_factors"].items()))
    with tabs[2]:
        for dl in d["deadlines"]:
            st.markdown(f"- **{esc(dl['title'])}** - {esc(dl['deadline_human'])} · {esc(dl['kind'])} · {esc(dl['status'])} · "
                        f"confidence {dl['confidence']:.2f}" + (" · ⚠ verify" if dl["needs_verification"] else ""))
            st.caption(f"Evidence: \"{dl['evidence']}\"")
        for t in d["tasks"]:
            st.markdown(f"- Task: {esc(t['title'])} ({esc(t['status'])}, {esc(t['priority'])})")
        if not d["deadlines"] and not d["tasks"]:
            st.caption("No deadlines or action items found.")
    with tabs[3]:
        st.markdown(f"Label: **{esc(d['security'])}** · risk {esc(d['risk_level'])} · spam probability {d['spam_probability']:.2f}")
        for r in d["security_reasons"]:
            st.markdown(f"- {esc(r)}")
        st.info(d["security_recommendation"] or "No action needed.")
        st.caption("Automated checks are not a guarantee that an email is safe.")
    with tabs[4]:
        from backend.schemas.email_schema import CATEGORIES, SECURITY_LABELS
        c1, c2 = st.columns(2)
        cat = c1.selectbox("Category", CATEGORIES, index=CATEGORIES.index(d["category"]) if d["category"] in CATEGORIES else 0,
                           key=f"cat-{key}-{email_id}")
        sec = c2.selectbox("Security label", SECURITY_LABELS, index=SECURITY_LABELS.index(d["security"])
                           if d["security"] in SECURITY_LABELS else 3, key=f"sec-{key}-{email_id}")
        if st.button("Save correction", key=f"save-{key}-{email_id}"):
            svc.correct_email(email_id, cat if cat != d["category"] else None, sec if sec != d["security"] else None)
            st.success("Saved. The email was re-analysed with your correction.")
            st.rerun()
