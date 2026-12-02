"""Agent tools (Modules G and R).

Every tool has a Pydantic argument model (validated before execution), a short
description used by the planner, and returns JSON-serialisable data. Tools only
read data or prepare actions; external side effects (calendar events, sending
email) always require a separate user confirmation outside the agent.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from backend.database.repository import PRIORITY_ORDER, Repository
from backend.rag.answer_generator import generate_answer
from backend.rag.hybrid_retriever import HybridRetriever, RetrievalFilters
from backend.schemas.email_schema import CATEGORIES
from backend.services import (
    briefing as briefing_mod, calendar_service, classification, email_ingestion, reply_assistant,
    security, summarization, task_ranking,
)
from backend.utils import clock


@dataclass
class ToolContext:
    repo: Repository
    retriever: HybridRetriever
    history: list[tuple[str, str]]


# ------------------------------------------------------------------ arg models
class NoArgs(BaseModel):
    pass


class EmailIdArgs(BaseModel):
    email_id: int = Field(gt=0)


class SearchFilters(BaseModel):
    categories: Optional[list[str]] = None
    priorities: Optional[list[str]] = None
    sender: Optional[str] = Field(default=None, max_length=200)
    days: Optional[int] = Field(default=None, ge=1, le=365)

    @field_validator("categories")
    @classmethod
    def _cats(cls, v):
        if v and any(c not in CATEGORIES for c in v):
            raise ValueError("unknown category")
        return v

    @field_validator("priorities")
    @classmethod
    def _prios(cls, v):
        if v and any(p not in PRIORITY_ORDER for p in v):
            raise ValueError("unknown priority")
        return v


class SearchArgs(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    filters: SearchFilters = Field(default_factory=SearchFilters)
    k: int = Field(default=5, ge=1, le=20)


class QuestionArgs(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    filters: SearchFilters = Field(default_factory=SearchFilters)


class DateRangeArgs(BaseModel):
    date_range: Literal["today", "yesterday", "this_week", "last_7_days", "last_30_days", "all"] = "today"
    category: Optional[str] = None


class DaysArgs(BaseModel):
    days: int = Field(default=7, ge=1, le=120)
    types: Optional[list[str]] = None
    categories: Optional[list[str]] = None


class PriorityArgs(BaseModel):
    priority: Literal["Critical", "High", "Medium", "Low"] = "High"


class ImportantFilters(BaseModel):
    filters: SearchFilters = Field(default_factory=SearchFilters)


class OptionalEmailArgs(BaseModel):
    email_id: Optional[int] = Field(default=None, gt=0)


class DeadlineIdArgs(BaseModel):
    deadline_id: int = Field(gt=0)


class BriefingArgs(BaseModel):
    kind: Literal["morning", "evening"] = "morning"


class DraftArgs(BaseModel):
    email_id: int = Field(gt=0)
    instructions: str = Field(default="", max_length=1000)
    intent: Literal["professional", "accept", "clarify", "follow_up", "decline", "summary"] = "professional"


class TaskStatusArgs(BaseModel):
    task_id: int = Field(gt=0)
    status: Literal["Pending", "Completed", "Dismissed"]


# --------------------------------------------------------------- helpers
def _email_brief(e) -> dict:
    return {"id": e.id, "subject": e.subject, "sender": e.sender, "received_at": clock.fmt(e.received_at),
            "category": e.effective_category, "priority": e.priority, "importance_score": e.importance_score,
            "summary": e.summary, "security": e.effective_security, "reasons": (e.importance_reasons or [])[:4]}


def _deadline_brief(d) -> dict:
    return {"id": d.id, "title": d.title, "date": clock.fmt(d.deadline) if d.deadline else None,
            "when": clock.humanize_delta(d.deadline) if d.deadline else "date not specified", "kind": d.kind,
            "type": d.deadline_type, "priority": d.priority, "status": d.status, "confidence": d.confidence,
            "evidence": d.evidence, "needs_verification": d.needs_verification,
            "verification_reason": d.verification_reason, "email_id": d.email_id,
            "source_subject": d.email.subject, "source_received": clock.fmt(d.email.received_at),
            "change_type": d.change_type}


def _range(name: str) -> tuple[Optional[datetime], Optional[datetime]]:
    now = clock.now()
    sod = clock.to_local(now).replace(hour=0, minute=0, second=0, microsecond=0)
    return {
        "today": (sod, now + timedelta(seconds=1)), "yesterday": (sod - timedelta(days=1), sod),
        "this_week": (sod - timedelta(days=sod.weekday()), now + timedelta(seconds=1)),
        "last_7_days": (now - timedelta(days=7), now), "last_30_days": (now - timedelta(days=30), now),
        "all": (None, None),
    }[name]


def _filters(f: SearchFilters) -> RetrievalFilters:
    rf = RetrievalFilters(categories=f.categories, sender=f.sender)
    if f.days:
        rf.date_from = clock.now() - timedelta(days=f.days)
    return rf


# ------------------------------------------------------------------- tools
def search_emails(ctx: ToolContext, a: SearchArgs) -> dict:
    res = ctx.retriever.retrieve(a.query, _filters(a.filters), k=a.k)
    if not res and a.filters.categories:
        res = ctx.retriever.retrieve(a.query, RetrievalFilters(), k=a.k)
    out, seen = [], set()
    for r in res:
        if r.email_id in seen:
            continue
        seen.add(r.email_id)
        e = ctx.repo.get_email(r.email_id)
        if e and (not a.filters.priorities or e.priority in a.filters.priorities):
            out.append({**_email_brief(e), "score": round(r.score, 3), "matched_text": r.body[:300], "retrieval": r.sources})
    return {"results": out}


def get_email_details(ctx: ToolContext, a: EmailIdArgs) -> dict:
    e = ctx.repo.get_email(a.email_id)
    if e is None:
        raise ValueError(f"Email {a.email_id} not found")
    return {**_email_brief(e), "body": e.body[:4000], "attachments": e.attachments,
            "deadlines": [_deadline_brief(d) for d in ctx.repo.deadlines_for_email(e.id)],
            "tasks": [{"id": t.id, "title": t.title, "status": t.status} for t in ctx.repo.tasks_for_email(e.id)]}


def classify_email(ctx: ToolContext, a: EmailIdArgs) -> dict:
    e = ctx.repo.get_email(a.email_id)
    if e is None:
        raise ValueError("Email not found")
    sec = security.detect(str(e.id), e.sender, e.subject, e.body, e.links, e.attachments)
    c = classification.classify(e.sender, e.subject, e.body, sec)
    return {"email_id": e.id, "category": c.category, "confidence": c.confidence, "explanation": c.explanation,
            "priority": e.priority, "importance_score": e.importance_score, "priority_reasons": e.importance_reasons,
            "required_action": e.required_action}


def extract_deadlines(ctx: ToolContext, a: EmailIdArgs) -> dict:
    e = ctx.repo.get_email(a.email_id)
    if e is None:
        raise ValueError("Email not found")
    return {"email_id": e.id, "deadlines": [_deadline_brief(d) for d in ctx.repo.deadlines_for_email(e.id)]}


def retrieve_email_context(ctx: ToolContext, a: QuestionArgs) -> dict:
    res = ctx.retriever.retrieve(a.question, _filters(a.filters))
    used_filter = bool(a.filters.categories or a.filters.days)
    if not res and used_filter:
        res = ctx.retriever.retrieve(a.question, RetrievalFilters())
        used_filter = False
    ans = generate_answer(a.question, res, ctx.history)
    return {"answer": ans.answer, "citations": [c.model_dump() for c in ans.citations], "evidence": ans.evidence,
            "generator": ans.generator, "chunks": [{"email_id": r.email_id, "score": round(r.score, 3),
                                                     "sources": r.sources} for r in res], "filtered": used_filter}


def summarize_emails(ctx: ToolContext, a: DateRangeArgs) -> dict:
    start, end = _range(a.date_range)
    emails = ctx.repo.list_emails(date_from=start, date_to=end, categories=[a.category] if a.category else None,
                                  only_processed=True)
    d = summarization.digest(emails, f"Summary ({a.date_range.replace('_', ' ')})", start, end)
    d["emails"] = [_email_brief(e) for e in emails]
    return d


def get_upcoming_deadlines(ctx: ToolContext, a: DaysArgs) -> dict:
    now = clock.now()
    rows = ctx.repo.list_deadlines(statuses=["Pending"], date_from=now, date_to=now + timedelta(days=a.days),
                                   include_undated=False)
    if a.types:
        rows = [d for d in rows if d.deadline_type in a.types]
    if a.categories:
        rows = [d for d in rows if (d.email.effective_category in a.categories)]
    undated = [d for d in ctx.repo.list_deadlines(statuses=["Pending"]) if d.deadline is None]
    return {"days": a.days, "deadlines": [_deadline_brief(d) for d in rows],
            "needs_verification": [_deadline_brief(d) for d in undated]}


def search_important_emails(ctx: ToolContext, a: PriorityArgs) -> dict:
    allowed = [p for p in PRIORITY_ORDER if PRIORITY_ORDER[p] <= PRIORITY_ORDER[a.priority]]
    rows = ctx.repo.list_emails(priorities=allowed, exclude_security=["Spam", "Phishing"], only_processed=True)
    rows.sort(key=lambda e: (PRIORITY_ORDER.get(e.priority, 9), -e.importance_score))
    return {"priority_at_least": a.priority, "emails": [_email_brief(e) for e in rows]}


def get_important_emails(ctx: ToolContext, a: ImportantFilters) -> dict:
    f = a.filters
    start = clock.now() - timedelta(days=f.days) if f.days else None
    rows = ctx.repo.list_emails(priorities=f.priorities or ["Critical", "High"], categories=f.categories, sender=f.sender,
                                date_from=start, exclude_security=["Spam", "Phishing"], only_processed=True)
    rows.sort(key=lambda e: (PRIORITY_ORDER.get(e.priority, 9), -e.importance_score))
    return {"emails": [_email_brief(e) for e in rows]}


def detect_deadline_changes(ctx: ToolContext, a: OptionalEmailArgs) -> dict:
    out = []
    for c in ctx.repo.list_changes():
        if a.email_id and c.source_email_id != a.email_id:
            old_d = ctx.repo.get_deadline(c.old_deadline_id)
            if not old_d or old_d.email_id != a.email_id:
                continue
        old = ctx.repo.get_deadline(c.old_deadline_id)
        new = ctx.repo.get_deadline(c.new_deadline_id) if c.new_deadline_id else None
        out.append({"change_type": c.change_type, "note": c.note,
                    "old": _deadline_brief(old) if old else None, "new": _deadline_brief(new) if new else None,
                    "old_value": clock.fmt(c.old_value) if c.old_value else None,
                    "new_value": clock.fmt(c.new_value) if c.new_value else None})
    return {"changes": out}


def create_calendar_event(ctx: ToolContext, a: DeadlineIdArgs) -> dict:
    """Prepares the event and returns a preview. The user must confirm in the UI; the agent never confirms."""
    preview = calendar_service.prepare_event(ctx.repo, a.deadline_id)
    preview.pop("confirmation_token", None)  # the token is only released to the UI confirmation dialog
    preview["requires_user_confirmation"] = True
    return preview


def generate_daily_briefing(ctx: ToolContext, a: BriefingArgs) -> dict:
    return briefing_mod.generate_briefing(ctx.repo, a.kind, save=False)


def generate_weekly_summary(ctx: ToolContext, a: NoArgs) -> dict:
    return briefing_mod.generate_briefing(ctx.repo, "weekly", save=False)


def synchronize_inbox(ctx: ToolContext, a: NoArgs) -> dict:
    from backend.services import gmail_service
    if ctx.repo.user().mode == "demo":
        stats = email_ingestion.ingest(ctx.repo, email_ingestion.demo_raw_emails())
    else:
        creds = gmail_service.load_credentials(ctx.repo)
        stats = email_ingestion.ingest(ctx.repo, gmail_service.fetch_new_messages(ctx.repo, creds))
    st = ctx.repo.sync_state()
    st.status, st.last_sync_at = "ok", clock.now()
    return stats.as_dict()


def detect_spam(ctx: ToolContext, a: OptionalEmailArgs) -> dict:
    if a.email_id:
        e = ctx.repo.get_email(a.email_id)
        if e is None:
            raise ValueError("Email not found")
        r = security.detect(str(e.id), e.sender, e.subject, e.body, e.links, e.attachments)
        return {"results": [r.model_dump()]}
    rows = ctx.repo.list_emails(security=["Spam"], only_processed=True)
    promos = ctx.repo.list_emails(security=["Promotional"], only_processed=True)
    return {"spam": [{**_email_brief(e), "spam_probability": e.spam_probability, "risk_level": e.risk_level,
                      "reasons": e.security_reasons, "recommended_action": e.security_recommendation} for e in rows],
            "promotional_count": len(promos)}


def detect_phishing(ctx: ToolContext, a: OptionalEmailArgs) -> dict:
    if a.email_id:
        e = ctx.repo.get_email(a.email_id)
        if e is None:
            raise ValueError("Email not found")
        r = security.detect(str(e.id), e.sender, e.subject, e.body, e.links, e.attachments)
        return {"results": [r.model_dump()]}
    rows = ctx.repo.list_emails(security=["Phishing"], only_processed=True)
    return {"phishing": [{**_email_brief(e), "spam_probability": e.spam_probability, "risk_level": e.risk_level,
                          "reasons": e.security_reasons, "recommended_action": e.security_recommendation} for e in rows]}


def _ranked(ctx: ToolContext) -> list[dict]:
    return [r.as_dict() for r in task_ranking.rank_tasks(ctx.repo)]


def get_urgent_tasks(ctx: ToolContext, a: NoArgs) -> dict:
    return {"tasks": [r for r in _ranked(ctx) if r["bucket"] in ("Do now", "Complete today")]}


def get_pending_actions(ctx: ToolContext, a: NoArgs) -> dict:
    return {"tasks": [{"id": t.id, "title": t.title, "deadline": clock.fmt(t.deadline) if t.deadline else None,
                       "priority": t.priority, "action_type": t.action_type, "mandatory": t.mandatory,
                       "email_id": t.email_id} for t in ctx.repo.list_tasks(statuses=["Pending"])]}


def rank_tasks_by_priority(ctx: ToolContext, a: NoArgs) -> dict:
    return {"ranked": _ranked(ctx), "weights": task_ranking.WEIGHTS}


def get_next_best_actions(ctx: ToolContext, a: NoArgs) -> dict:
    items = task_ranking.rank_tasks(ctx.repo)
    groups = task_ranking.group_by_bucket(items)
    return {"groups": {k: [i.as_dict() for i in v] for k, v in groups.items()},
            "recommendation": task_ranking.recommendation_text(items)}


def detect_unanswered_emails(ctx: ToolContext, a: NoArgs) -> dict:
    return {"emails": [_email_brief(e) for e in task_ranking.detect_unanswered(ctx.repo)]}


def draft_email_reply(ctx: ToolContext, a: DraftArgs) -> dict:
    intent = a.intent
    low = a.instructions.lower()
    if a.instructions and intent == "professional":
        intent = ("accept" if re.search(r"accept|confirm|\byes\b", low) else
                  "decline" if re.search(r"decline|reject|\bno\b|can't|cannot", low)
                  else "clarify" if "clarif" in low else "follow_up" if "follow" in low else "professional")
    # only explicit content requests ("mention that ...") become part of the draft; the command itself does not
    m = re.search(r"\b(?:mention|say|saying|tell (?:them|him|her)|include|add|and ask)\s+(?:that\s+)?(.+)$", a.instructions, re.I)
    extra = m.group(1).strip().rstrip(".") + "." if m else ""
    return reply_assistant.draft_reply(ctx.repo, a.email_id, intent, extra[:1:].upper() + extra[1:] if extra else "")


def update_task_status(ctx: ToolContext, a: TaskStatusArgs) -> dict:
    """Propose a status change. Nothing is changed here: like calendar events, the user confirms the change in
    the UI (which then calls PATCH /api/tasks/{id}), so a misread request can never silently alter a task."""
    t = ctx.repo.get_task(a.task_id)
    if t is None:
        raise ValueError("Task not found")
    return {"task_id": t.id, "title": t.title, "current_status": t.status, "proposed_status": a.status,
            "confirmation_required": True}


@dataclass
class Tool:
    name: str
    description: str
    args_model: type[BaseModel]
    fn: Callable[[ToolContext, Any], dict]
    side_effect: bool = False


TOOLS: dict[str, Tool] = {t.name: t for t in [
    Tool("search_emails", "Hybrid search over emails; returns matching emails", SearchArgs, search_emails),
    Tool("get_email_details", "Full details of one email incl. deadlines and tasks", EmailIdArgs, get_email_details),
    Tool("classify_email", "Category, priority and explanation for one email", EmailIdArgs, classify_email),
    Tool("extract_deadlines", "Deadlines/events extracted from one email", EmailIdArgs, extract_deadlines),
    Tool("retrieve_email_context", "RAG: grounded answer with citations to a question", QuestionArgs, retrieve_email_context),
    Tool("summarize_emails", "Summary of emails in a date range", DateRangeArgs, summarize_emails),
    Tool("get_upcoming_deadlines", "Pending deadlines/events in the next N days", DaysArgs, get_upcoming_deadlines),
    Tool("search_important_emails", "Emails at or above a priority", PriorityArgs, search_important_emails),
    Tool("get_important_emails", "Important emails with filters", ImportantFilters, get_important_emails),
    Tool("detect_deadline_changes", "Postponed/extended/cancelled/conflicting deadlines", OptionalEmailArgs, detect_deadline_changes),
    Tool("create_calendar_event", "Prepare a calendar event preview for a deadline (user must confirm)", DeadlineIdArgs,
         create_calendar_event, side_effect=True),
    Tool("generate_daily_briefing", "Daily briefing", BriefingArgs, generate_daily_briefing),
    Tool("generate_weekly_summary", "Weekly summary", NoArgs, generate_weekly_summary),
    Tool("synchronize_inbox", "Fetch and process new emails", NoArgs, synchronize_inbox),
    Tool("detect_spam", "Spam analysis (one email or all)", OptionalEmailArgs, detect_spam),
    Tool("detect_phishing", "Phishing analysis (one email or all)", OptionalEmailArgs, detect_phishing),
    Tool("get_urgent_tasks", "Tasks to do now or today", NoArgs, get_urgent_tasks),
    Tool("get_pending_actions", "All pending action items", NoArgs, get_pending_actions),
    Tool("rank_tasks_by_priority", "All pending tasks ranked by priority score", NoArgs, rank_tasks_by_priority),
    Tool("get_next_best_actions", "Do now / today / this week / can wait / needs clarification", NoArgs, get_next_best_actions),
    Tool("detect_unanswered_emails", "Important emails waiting for your reply", NoArgs, detect_unanswered_emails),
    Tool("draft_email_reply", "Draft (never send) a reply to an email", DraftArgs, draft_email_reply),
    Tool("update_task_status", "Propose marking a task Pending/Completed/Dismissed (user confirms)", TaskStatusArgs,
         update_task_status),
]}
