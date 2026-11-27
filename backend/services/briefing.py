"""Modules I and O: daily / evening / weekly / custom briefings built from stored, verified data."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from backend.database.repository import Repository
from backend.services import task_ranking
from backend.utils import clock


def _period(kind: str, now: datetime, start: Optional[datetime], end: Optional[datetime]) -> tuple[datetime, datetime, str]:
    if kind == "custom" and start and end:
        return start, end, f"{clock.fmt(start, False)} to {clock.fmt(end, False)}"
    if kind == "weekly":
        return now - timedelta(days=7), now, "the last 7 days"
    if kind == "evening":
        local = clock.to_local(now)
        return local.replace(hour=0, minute=0, second=0, microsecond=0), now, "today"
    return now - timedelta(hours=24), now, "the last 24 hours"


def generate_briefing(repo: Repository, kind: str = "morning", start: Optional[datetime] = None,
                      end: Optional[datetime] = None, save: bool = True) -> dict:
    now = clock.now()
    p_start, p_end, label = _period(kind, now, start, end)
    emails = repo.list_emails(date_from=p_start, date_to=p_end, only_processed=True)
    sec = lambda e: e.effective_security  # noqa: E731
    important = [e for e in emails if e.priority in ("Critical", "High") and sec(e) not in ("Spam", "Phishing")]
    promo = [e for e in emails if sec(e) == "Promotional"]
    suspicious = [e for e in emails if sec(e) in ("Spam", "Phishing")]
    unanswered = task_ranking.detect_unanswered(repo)
    ranked = task_ranking.rank_tasks(repo, now)
    top = [r for r in ranked if r.bucket in ("Do now", "Complete today", "Complete this week")][:5]
    horizon = now + timedelta(days=7 if kind != "weekly" else 14)
    upcoming = [d for d in repo.list_deadlines(statuses=["Pending"], date_from=now, date_to=horizon, include_undated=False)]
    changes = [c for c in repo.list_changes() if c.created_at >= p_start - timedelta(days=3)]
    all_recent = repo.list_emails(date_from=now - timedelta(days=7), only_processed=True)
    unread_important = [e for e in all_recent if not e.is_read and e.priority in ("Critical", "High")
                        and sec(e) not in ("Spam", "Phishing")]
    updates = []
    for c in changes:
        src = repo.get_email(c.source_email_id)
        if c.change_type == "conflict":
            updates.append(f"Conflicting dates detected: {c.note}")
        else:
            old = clock.fmt(c.old_value) if c.old_value else "?"
            new = clock.fmt(c.new_value) if c.new_value else "cancelled"
            updates.append(f"{c.note.split(' by email')[0]}: {old} -> {new} (source: {src.subject if src else 'email'})")
    for e in important:
        if e.effective_category == "Placement and Internship" and not any(e.subject in u for u in updates):
            updates.append(f"New placement/internship email: {e.subject}")

    local_hour = clock.to_local(now).hour
    greeting = {"evening": "GOOD EVENING! HERE IS YOUR EVENING WRAP-UP.",
                "weekly": "HERE IS YOUR WEEKLY SUMMARY.",
                "custom": f"HERE IS YOUR SUMMARY FOR {label.upper()}."}.get(
        kind, "GOOD MORNING! HERE IS YOUR DAILY BRIEFING." if local_hour < 12 else "HERE IS YOUR DAILY BRIEFING.")
    content = {
        "kind": kind, "generated_at": now.isoformat(), "period": label,
        "inbox_summary": {"new_emails": len(emails), "important": len(important), "promotional": len(promo),
                          "suspicious": len(suspicious), "needs_reply": len(unanswered)},
        "top_priorities": [r.as_dict() for r in top],
        "upcoming_deadlines": [{"id": d.id, "title": d.title, "when": clock.humanize_delta(d.deadline, now),
                                "date": clock.fmt(d.deadline), "priority": d.priority, "kind": d.kind,
                                "needs_verification": d.needs_verification} for d in upcoming[:10]],
        "important_updates": updates[:8],
        "security_alerts": [{"id": e.id, "subject": e.subject, "label": sec(e), "risk": e.risk_level,
                             "reasons": (e.security_reasons or [])[:2]} for e in suspicious],
        "new_important_emails": [{"id": e.id, "subject": e.subject, "priority": e.priority} for e in important[:8]],
        "unread_important": [{"id": e.id, "subject": e.subject} for e in unread_important[:8]],
        "needs_reply": [{"id": e.id, "subject": e.subject, "sender": e.sender} for e in unanswered[:8]],
        "recommendation": task_ranking.recommendation_text(top or ranked),
    }
    content["text"] = render_text(greeting, content)
    if save:
        repo.save_briefing(kind, content["text"], content)
    return content


def render_text(greeting: str, c: dict) -> str:
    s = c["inbox_summary"]
    lines = [greeting, "", f"INBOX SUMMARY ({c['period']})",
             f"- {s['new_emails']} new emails", f"- {s['important']} important emails", f"- {s['promotional']} promotional emails",
             f"- {s['suspicious']} suspicious emails", f"- {s['needs_reply']} emails requiring a reply", "", "YOUR TOP PRIORITIES"]
    if c["top_priorities"]:
        for i, r in enumerate(c["top_priorities"], 1):
            lines.append(f"{i}. {r['title']} - {r['deadline_human']} [{r['bucket']}]")
    else:
        lines.append("- Nothing urgent found in your emails.")
    lines += ["", "UPCOMING DEADLINES"]
    lines += [f"- {d['title']}: {d['when']} ({d['date']})" + (" - verify date" if d["needs_verification"] else "")
              for d in c["upcoming_deadlines"]] or ["- None in this period."]
    lines += ["", "IMPORTANT UPDATES"] + ([f"- {u}" for u in c["important_updates"]] or ["- No changes detected."])
    lines += ["", "SECURITY ALERTS"]
    lines += [f"- {a['label']} ({a['risk']} risk): {a['subject']}" for a in c["security_alerts"]] or ["- No suspicious emails detected."]
    lines += ["", "WHAT SHOULD YOU DO NEXT?", c["recommendation"]]
    return "\n".join(lines)
