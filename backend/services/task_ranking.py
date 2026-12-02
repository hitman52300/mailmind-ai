"""Module N: "What should I do next?" - dynamic task ranking.

Priority Score = 0.30 x Urgency + 0.25 x Importance + 0.20 x Deadline Proximity
               + 0.15 x Consequence of Missing + 0.10 x Action Requirement
(all factors on a 0-100 scale). The score is a recommendation, not a decision:
every item shows its factors, its source email and why it was placed in a bucket.
No deadline or duration is ever invented - items without enough information go
to "Needs clarification".
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Optional

from backend.database.models import Email, Task
from backend.database.repository import Repository
from backend.utils import clock
from backend.utils.text import parse_sender

WEIGHTS = {"urgency": 0.30, "importance": 0.25, "deadline_proximity": 0.20, "consequence": 0.15, "action_requirement": 0.10}
BUCKETS = ["Do now", "Complete today", "Complete this week", "Can wait", "Needs clarification"]
NEXT_STEP = {
    "Submission": "Open the portal/LMS mentioned in the email and submit.",
    "Registration": "Complete the registration on the portal mentioned in the email.",
    "Payment": "Pay through the official student portal (never via links in unknown emails).",
    "Reply": "Draft a reply with the Email Response Assistant and send it yourself after review.",
    "Attendance": "Add it to your calendar and plan to arrive on time.",
    "Preparation": "Block time today to prepare.",
    "Review": "Revise the work and share the updated version.",
    "Document": "Gather and scan the listed documents.",
    "Other": "Open the source email and complete the requested step.",
}


@dataclass
class RankedItem:
    task_id: Optional[int]
    email_id: int
    title: str
    why: str
    deadline: Optional[str]
    deadline_human: str
    bucket: str
    score: float
    urgency_label: str
    factors: dict
    source_subject: str
    source_sender: str
    suggested_next_step: str
    action_type: str
    mandatory: bool
    needs_clarification_reason: str = ""
    source_email_ids: list[int] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def _time_score(hours: Optional[float]) -> float:
    if hours is None:
        return 0.0
    if hours < 0:
        return 100.0
    for limit, score in ((6, 100), (24, 95), (48, 85), (96, 70), (168, 50), (336, 30)):
        if hours <= limit:
            return float(score)
    return 15.0


def rank_tasks(repo: Repository, now: Optional[datetime] = None, include_unanswered: bool = True) -> list[RankedItem]:
    now = now or clock.now()
    items: list[RankedItem] = []
    tasks = repo.list_tasks(statuses=["Pending"])
    reply_email_ids = {t.email_id for t in tasks if t.action_type == "Reply"}
    for t in tasks:
        email = repo.get_email(t.email_id)
        if email is None or email.effective_security in ("Spam", "Phishing"):
            continue
        items.append(_rank_task(t, email, repo, now))
    if include_unanswered:
        for e in detect_unanswered(repo):
            if e.id in reply_email_ids:
                continue
            items.append(_rank_reply(e, now))
    far = "9999"
    # urgent buckets are ordered by time, the others by score
    items.sort(key=lambda r: (BUCKETS.index(r.bucket), (r.deadline or far) if r.bucket in ("Do now", "Complete today") else "",
                              -r.score))
    return items


def _rank_task(t: Task, email: Email, repo: Repository, now: datetime) -> RankedItem:
    hours = (t.deadline - now).total_seconds() / 3600 if t.deadline else None
    f = email.importance_factors or {}
    text_urgency = float(f.get("urgency", 0))
    urgency = max(_time_score(hours), text_urgency * 0.6 if hours is None else 0.0)
    factors = {
        "urgency": round(urgency, 1),
        "importance": float(email.importance_score),
        "deadline_proximity": _time_score(hours),
        "consequence": float(f.get("consequence", 0)),
        "action_requirement": 100.0 if t.mandatory else 40.0,
    }
    score = round(sum(WEIGHTS[k] * v for k, v in factors.items()), 1)
    clarification = ""
    dl = repo.get_deadline(t.deadline_id) if t.deadline_id else None
    if dl and dl.needs_verification:
        clarification = dl.verification_reason or "the date in the email is ambiguous"
    if "approximate" in (t.reason or ""):
        clarification = clarification or "the email gives only an approximate timeframe"
    local_now = clock.to_local(now)
    if t.deadline is None:
        bucket = "Needs clarification" if t.mandatory else "Can wait"
        clarification = clarification or "No deadline is stated in the email; ask the sender or check the notice board."
    elif hours is not None and hours < 0:
        bucket = "Do now"
    elif clarification and not (hours is not None and hours <= 48):
        bucket = "Needs clarification"
    elif hours <= 12 or (t.mandatory and score >= 85):
        bucket = "Do now"
    elif clock.to_local(t.deadline).date() == local_now.date() or hours <= 24:
        bucket = "Complete today"
    elif hours <= 168:
        bucket = "Complete this week" if t.mandatory else "Can wait"
    else:
        bucket = "Can wait"
    urgency_label = ("Overdue" if hours is not None and hours < 0 else
                     "Very high" if urgency >= 85 else "High" if urgency >= 65 else "Moderate" if urgency >= 40 else
                     "Low" if t.deadline else "Unknown")
    why_parts = [t.reason.split(" | ")[0]] if t.reason else []
    if f.get("consequence", 0) >= 50:
        why_parts.append("missing it has consequences mentioned in the email")
    why_parts.append(f"source email priority: {email.priority}")
    return RankedItem(
        task_id=t.id, email_id=email.id, title=t.title, why="; ".join(why_parts),
        deadline=clock.to_local(t.deadline).isoformat() if t.deadline else None,
        deadline_human=f"{clock.fmt(t.deadline)} ({clock.humanize_delta(t.deadline, now)})" if t.deadline else "No deadline given",
        bucket=bucket, score=score, urgency_label=urgency_label, factors=factors, source_subject=email.subject,
        source_sender=email.sender, suggested_next_step=suggest_next_step(t, email),
        action_type=t.action_type, mandatory=t.mandatory, needs_clarification_reason=clarification,
        source_email_ids=list(t.source_email_ids or [email.id]))


_PORTAL_WORDS = re.compile(r"\b(portal|lms|moodle|classroom|website|online|form|upload|erp|link|google form|drive)\b", re.I)


def suggest_next_step(t: Task, email: Email) -> str:
    """Pick a next step that fits the email. A friend asking for notes should not be told to use the LMS."""
    if t.action_type in ("Submission", "Document"):
        text = f"{t.title} {t.description or ''} {email.subject} {email.body or ''}"
        personal = (email.effective_category or email.category) == "Personal"
        if personal or not _PORTAL_WORDS.search(text):
            name = parse_sender(email.sender)[0] or "the sender"
            return f"Send it to {name} directly (reply or share the file), then mark this task done."
    return NEXT_STEP.get(t.action_type, NEXT_STEP["Other"])


def _rank_reply(e: Email, now: datetime) -> RankedItem:
    factors = {"urgency": 30.0, "importance": float(e.importance_score), "deadline_proximity": 0.0,
               "consequence": float((e.importance_factors or {}).get("consequence", 0)), "action_requirement": 100.0}
    score = round(sum(WEIGHTS[k] * v for k, v in factors.items()), 1)
    return RankedItem(task_id=None, email_id=e.id, title=f"Reply to: {e.subject}", why="The sender is waiting for your response",
                      deadline=None, deadline_human="No deadline given", bucket="Complete this week", score=score,
                      urgency_label="Moderate", factors=factors, source_subject=e.subject, source_sender=e.sender,
                      suggested_next_step=NEXT_STEP["Reply"], action_type="Reply", mandatory=True)


def detect_unanswered(repo: Repository) -> list[Email]:
    """Important emails that ask for a reply and have not been answered."""
    out = []
    pending_reply = {t.email_id for t in repo.list_tasks(statuses=["Pending"]) if t.action_type == "Reply"}
    for e in repo.list_emails(only_processed=True, exclude_security=["Spam", "Phishing", "Promotional"]):
        if e.is_replied:
            continue
        if e.needs_reply or e.id in pending_reply:
            out.append(e)
    return out


def group_by_bucket(items: list[RankedItem]) -> dict[str, list[RankedItem]]:
    groups: dict[str, list[RankedItem]] = {b: [] for b in BUCKETS}
    for it in items:
        groups[it.bucket].append(it)
    return groups


def recommendation_text(items: list[RankedItem]) -> str:
    if not items:
        return "You have no pending tasks extracted from your emails."
    top = items[0]
    f = top.factors
    because = []
    if top.deadline:
        because.append(f"it is due {top.deadline_human.split('(')[-1].rstrip(')')}")
    if f.get("consequence", 0) >= 50:
        because.append("the email warns of consequences if missed")
    if f.get("importance", 0) >= 60:
        because.append(f"the source email is {top.why.split('source email priority: ')[-1]} priority")
    txt = f"Start with \"{top.title}\" ({top.deadline_human})" + (f" because {' and '.join(because)}." if because else ".")
    if len(items) > 1:
        txt += f" Next: \"{items[1].title}\"."
    return txt
