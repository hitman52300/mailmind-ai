"""Pages: Urgent tasks ("What should I do next?") and All tasks (Module M/N)."""
from __future__ import annotations

import streamlit as st

from frontend.components import badge, esc


def render_urgent(svc, status) -> None:
    st.title("Urgent tasks - what should I do next?")
    r = svc.ranked_tasks()
    st.markdown(f'<div class="mm-card">{esc(r["recommendation"])}</div>', unsafe_allow_html=True)
    w = r["weights"]
    st.caption("Priority score = " + " + ".join(f"{v:.2f} × {k.replace('_', ' ')}" for k, v in w.items())
               + ". It is a recommendation, not a decision.")
    for bucket, items in r["groups"].items():
        if not items:
            continue
        st.subheader(f"{bucket} ({len(items)})")
        for it in items:
            clar = f'<p class="mm-reason">⚠ {esc(it["needs_clarification_reason"])}</p>' if it["needs_clarification_reason"] else ""
            st.markdown(
                f'<div class="mm-card"><h4>{esc(it["title"])}</h4>'
                f'<div class="mm-meta">{esc(it["deadline_human"])} · urgency {esc(it["urgency_label"])} · score {it["score"]}'
                f'{"" if it["mandatory"] else " · optional"}</div>'
                f'<p class="mm-reason"><b>Why it matters:</b> {esc(it["why"])}</p>'
                f'<p class="mm-reason"><b>Next step:</b> {esc(it["suggested_next_step"])}</p>{clar}'
                f'<div class="mm-meta">Source: "{esc(it["source_subject"])}" - {esc(it["source_sender"])}</div></div>',
                unsafe_allow_html=True)
            if it["task_id"]:
                c1, c2, _ = st.columns([1, 1, 4])
                if c1.button("Done", key=f"u-done-{it['task_id']}"):
                    svc.update_task(it["task_id"], status="Completed")
                    st.rerun()
                if c2.button("Dismiss", key=f"u-dis-{it['task_id']}"):
                    svc.update_task(it["task_id"], status="Dismissed")
                    st.rerun()


def render_all(svc, status) -> None:
    st.title("All tasks")
    flt = st.radio("Show", ["Pending", "Completed", "Dismissed", "All"], horizontal=True)
    rows = svc.tasks(None if flt == "All" else [flt])
    st.caption(f"{len(rows)} tasks extracted from your emails. Edit, complete or dismiss them; edits are kept.")
    for t in rows:
        with st.container(border=True):
            st.markdown(f"**{esc(t['title'])}** {badge(t['priority'])} {badge(t['action_type'], 'cat')}"
                        f"{'' if t['mandatory'] else badge('optional', 'Low')}", unsafe_allow_html=True)
            st.caption(f"{t['deadline_human']} {('(' + t['relative'] + ')') if t['relative'] else ''} · status {t['status']} · "
                       f"confidence {t['confidence']:.2f} · source: {t['source_subject']}"
                       + (f" (+{len(t['source_email_ids']) - 1} related email)" if len(t["source_email_ids"]) > 1 else ""))
            st.caption(f"Evidence: \"{t['evidence'][:220]}\"")
            if t["completed_evidence"]:
                st.caption(f"Closed because: {t['completed_evidence']}")
            c1, c2, c3, c4 = st.columns([1, 1, 1, 3])
            if t["status"] != "Completed" and c1.button("Complete", key=f"c-{t['id']}"):
                svc.update_task(t["id"], status="Completed"); st.rerun()
            if t["status"] != "Dismissed" and c2.button("Dismiss", key=f"d-{t['id']}"):
                svc.update_task(t["id"], status="Dismissed"); st.rerun()
            if t["status"] != "Pending" and c3.button("Reopen", key=f"r-{t['id']}"):
                svc.update_task(t["id"], status="Pending"); st.rerun()
            new_title = c4.text_input("Edit title", t["title"], key=f"title-{t['id']}", label_visibility="collapsed")
            if new_title != t["title"]:
                svc.update_task(t["id"], title=new_title); st.rerun()
