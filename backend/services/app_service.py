"""Application facade used by the Streamlit UI, the FastAPI routes and the agent tools.

Every method opens its own DB session, works through a user-bound Repository
(per-user isolation) and returns plain JSON-serialisable data.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Optional

from config import get_settings
from backend.database.connection import session_scope
from backend.database.models import Deadline, Email, Task
from backend.database.repository import PRIORITY_ORDER, Repository, get_or_create_user
from backend.llm.client import get_llm
from backend.rag.embeddings import get_embedder
from backend.rag.hybrid_retriever import HybridRetriever
from backend.rag.vector_store import get_vector_store
from backend.services import briefing as briefing_mod
from backend.services import calendar_service, email_ingestion, reply_assistant, summarization, task_ranking
from backend.utils import clock
from backend.utils.logging_config import get_logger

log = get_logger("app")
TASK_STATUSES = ["Pending", "Completed", "Dismissed"]


# ---------------------------------------------------------------- serializers

def security_class(e: Email) -> str:
    """The six-way view from Module K."""
    label = e.effective_security
    if label in ("Spam", "Phishing", "Promotional"):
        return label
    if e.priority == "Critical":
        return "Critical or urgent"
    if e.priority == "High":
        return "Important"
    return "Legitimate but low priority"


def email_dict(e: Email, full: bool = False) -> dict:
    d = {
        "id": e.id, "message_id": e.gmail_message_id, "subject": e.subject, "sender": e.sender,
        "received_at": clock.to_local(e.received_at).isoformat(), "received_human": clock.fmt(e.received_at),
        "category": e.effective_category, "priority": e.priority, "importance_score": e.importance_score,
        "summary": e.summary, "security": e.effective_security, "security_class": security_class(e),
        "risk_level": e.risk_level, "spam_probability": e.spam_probability, "needs_reply": e.needs_reply and not e.is_replied,
        "is_read": e.is_read, "is_demo": e.is_demo, "required_action": e.required_action,
        "importance_reasons": e.importance_reasons or [], "status": e.processing_status,
    }
    if full:
        d.update({
            "body": e.body, "recipient": e.recipient, "attachments": e.attachments or [], "links": e.links or [],
            "classification_reason": e.classification_reason, "category_confidence": e.category_confidence,
            "importance_factors": e.importance_factors or {}, "security_reasons": e.security_reasons or [],
            "security_recommendation": e.security_recommendation, "security_confidence": e.security_confidence,
            "user_category_override": e.user_category_override, "user_security_override": e.user_security_override,
            "processing_error": e.processing_error, "thread_id": e.thread_id,
        })
    return d


def deadline_dict(d: Deadline, repo: Optional[Repository] = None) -> dict:
    email = d.email
    cal = repo.calendar_event_for(d.id) if repo else None
    return {
        "id": d.id, "title": d.title, "description": d.description,
        "deadline": clock.to_local(d.deadline).isoformat() if d.deadline else None,
        "deadline_human": clock.fmt(d.deadline) if d.deadline else "Date not specified",
        "relative": clock.humanize_delta(d.deadline) if d.deadline else "needs verification",
        "kind": d.kind, "type": d.deadline_type, "priority": d.priority, "category": d.category,
        "confidence": d.confidence, "evidence": d.evidence, "status": d.status, "action_required": d.action_required,
        "needs_verification": d.needs_verification, "verification_reason": d.verification_reason,
        "change_type": d.change_type, "supersedes_id": d.supersedes_id, "source_email_id": d.email_id,
        "source_subject": email.subject if email else "", "source_sender": email.sender if email else "",
        "source_received": clock.fmt(email.received_at) if email else "",
        "calendar_status": cal.status if cal else None,
    }


def task_dict(t: Task, repo: Repository) -> dict:
    email = repo.get_email(t.email_id)
    return {
        "id": t.id, "title": t.title, "description": t.description, "action_type": t.action_type, "mandatory": t.mandatory,
        "deadline": clock.to_local(t.deadline).isoformat() if t.deadline else None,
        "deadline_human": clock.fmt(t.deadline) if t.deadline else "No deadline",
        "relative": clock.humanize_delta(t.deadline) if t.deadline else "",
        "priority": t.priority, "status": t.status, "reason": t.reason, "confidence": t.confidence, "evidence": t.evidence,
        "completed_evidence": t.completed_evidence, "source_email_id": t.email_id,
        "source_subject": email.subject if email else "", "source_email_ids": t.source_email_ids or [],
        "deadline_id": t.deadline_id,
        "overdue": bool(t.deadline and t.deadline < clock.now() and t.status == "Pending"),
    }


class MailMindService:
    def __init__(self, user_id: int):
        self.user_id = user_id

    # ------------------------------------------------------------- sessions
    DEMO_EMAIL_DOMAIN = "demo.mailmind.local"
    MAX_DEMO_USERS = 200

    @staticmethod
    def demo_login(load: bool = True) -> int:
        """Create a private, throwaway demo account for this visitor.

        Every demo login gets its own user loaded from the sample dataset, so one visitor can never log out,
        modify or delete another visitor's demo. Old demo accounts are cleaned up automatically.
        """
        import secrets

        MailMindService.cleanup_demo_users()
        data = email_ingestion.load_demo_dataset()
        with session_scope() as s:
            email = f"demo-{secrets.token_hex(6)}@{MailMindService.DEMO_EMAIL_DOMAIN}"
            u = get_or_create_user(s, email, data["user"]["name"], mode="demo")
            uid = u.id
        if load:
            svc = MailMindService(uid)
            if svc.email_count() == 0:
                svc.synchronize_inbox()
        return uid

    @staticmethod
    def cleanup_demo_users(max_age: Optional[timedelta] = None) -> int:
        """Delete demo accounts older than the session lifetime (and the oldest ones beyond MAX_DEMO_USERS)."""
        from sqlalchemy import select

        from backend.database.models import User, utcnow

        max_age = max_age or timedelta(hours=get_settings().session_ttl_hours + 1)
        with session_scope() as s:
            rows = s.execute(select(User.id, User.created_at).where(User.mode == "demo")
                             .order_by(User.created_at.desc())).all()
        cutoff = utcnow() - max_age
        stale = [uid for i, (uid, created) in enumerate(rows)
                 if created < cutoff or i >= MailMindService.MAX_DEMO_USERS - 1]
        for uid in stale:
            try:
                MailMindService(uid).delete_all_data(delete_account=True)
            except Exception as exc:  # never block a login on cleanup
                log.warning("Could not remove old demo user %s: %s", uid, type(exc).__name__)
        if stale:
            log.info("Removed %d expired demo accounts", len(stale))
        return len(stale)

    @staticmethod
    def live_login_local() -> int:
        """Desktop OAuth flow (opens a browser on this computer)."""
        from backend.services import gmail_service

        creds = gmail_service.run_local_flow()
        email, name = gmail_service.connected_email(creds)
        with session_scope() as s:
            u = get_or_create_user(s, email, name, mode="live")
            gmail_service.save_credentials(Repository(s, u.id), creds)
            return u.id

    def email_count(self) -> int:
        with session_scope() as s:
            return Repository(s, self.user_id).count_emails()

    # --------------------------------------------------------------- status
    def status(self) -> dict:
        from backend.services import gmail_service

        with session_scope() as s:
            repo = Repository(s, self.user_id)
            u = repo.user()
            st = repo.sync_state()
            tok = repo.get_token()
            llm = get_llm()
            return {
                "user": {"id": u.id, "email": u.email, "name": u.name, "mode": u.mode},
                "mode": u.mode, "gmail_connected": tok is not None, "gmail_scopes": tok.scopes if tok else [],
                "gmail_address": (u.gmail_address or (u.email if tok is not None and not u.supabase_user_id else None))
                if tok is not None else None,
                "login_method": "demo" if u.mode == "demo" else ("email" if u.supabase_user_id else "google"),
                "oauth_configured": gmail_service.oauth_configured(),
                "calendar_write_enabled": get_settings().enable_calendar_write,
                "calendar_available": calendar_service.calendar_available(repo),
                "llm": llm.name, "llm_available": llm.available(), "embedder": get_embedder().name,
                "vector_store": get_vector_store(self.user_id).backend,
                "sync": {"status": st.status, "last_sync": clock.fmt(st.last_sync_at) if st.last_sync_at else "never",
                         "error": st.error, "emails_fetched": st.emails_fetched},
                "timezone": get_settings().timezone, "now": clock.fmt(clock.now()),
            }

    # ----------------------------------------------------------------- sync
    def synchronize_inbox(self, use_llm: bool = True) -> dict:
        from backend.services import gmail_service

        if not self._acquire_sync_lock():
            return {"ok": False, "error": "Sync already running. Try again in a moment."}
        with session_scope() as s:
            mode = Repository(s, self.user_id).user().mode
        try:
            with session_scope() as s:
                repo = Repository(s, self.user_id)
                if mode == "demo":
                    raws = email_ingestion.demo_raw_emails()
                else:
                    creds = gmail_service.load_credentials(repo)
                    raws = gmail_service.fetch_new_messages(repo, creds)
                stats = email_ingestion.ingest(repo, raws, use_llm=use_llm)
                st = repo.sync_state()
                st.status, st.last_sync_at = "ok", clock.now()
                st.emails_fetched += stats.stored
                st.emails_skipped += stats.skipped_existing + stats.duplicates
                st.error = "; ".join(stats.errors[:3])
                return {"ok": True, **stats.as_dict()}
        except (gmail_service.GmailAuthError, gmail_service.GmailAPIError) as exc:
            msg = str(exc)
        except Exception as exc:  # network etc.
            log.exception("Sync failed")
            msg = f"Sync failed: {type(exc).__name__}"
        with session_scope() as s:
            st = Repository(s, self.user_id).sync_state()
            st.status, st.error = "error", msg
        return {"ok": False, "error": msg}

    SYNC_LOCK_TIMEOUT = timedelta(minutes=15)  # a crashed sync releases its lock after this long

    def _acquire_sync_lock(self) -> bool:
        """Atomically mark the sync as running. Works across threads, workers and containers because it is a
        single conditional UPDATE in the database; only one caller can flip the row to 'running'."""
        from sqlalchemy import or_, update

        from backend.database.models import SyncState, utcnow

        from sqlalchemy.exc import IntegrityError, OperationalError

        now = utcnow()
        try:
            with session_scope() as s:
                Repository(s, self.user_id).sync_state()  # make sure the row exists
        except IntegrityError:
            pass  # another request created the row at the same moment; fine
        except OperationalError as exc:  # database busy: treat as "someone else is syncing"
            log.warning("Sync lock check failed: %s", type(exc).__name__)
            return False
        with session_scope() as s:
            res = s.execute(
                update(SyncState)
                .where(SyncState.user_id == self.user_id,
                       or_(SyncState.status != "running", SyncState.started_at.is_(None),
                           SyncState.started_at < now - self.SYNC_LOCK_TIMEOUT))
                .values(status="running", error="", started_at=now)
                .execution_options(synchronize_session=False))
            return (res.rowcount or 0) == 1

    def reprocess(self, use_llm: bool = True) -> dict:
        with session_scope() as s:
            return email_ingestion.reprocess_all(Repository(s, self.user_id), use_llm=use_llm).as_dict()

    # ------------------------------------------------------------ dashboard
    def dashboard(self) -> dict:
        now = clock.now()
        with session_scope() as s:
            repo = Repository(s, self.user_id)
            emails = repo.list_emails(only_processed=True, limit=5000)
            legit = [e for e in emails if e.effective_security not in ("Spam", "Phishing")]
            tasks = repo.list_tasks()
            pending = [t for t in tasks if t.status == "Pending"]
            overdue = [t for t in pending if t.deadline and t.deadline < now]
            upcoming = repo.list_deadlines(statuses=["Pending"], date_from=now, date_to=now + timedelta(days=7), include_undated=False)
            unanswered = task_ranking.detect_unanswered(repo)
            ranked = task_ranking.rank_tasks(repo, now)
            cats: dict[str, int] = {}
            for e in emails:
                cats[e.effective_category or "Uncategorised"] = cats.get(e.effective_category or "Uncategorised", 0) + 1
            return {
                "now": clock.fmt(now),
                "stats": {
                    "total_processed": len(emails),
                    "important": sum(e.priority in ("Critical", "High") for e in legit),
                    "critical": sum(e.priority == "Critical" for e in legit),
                    "spam": sum(e.effective_security == "Spam" for e in emails),
                    "suspicious": sum(e.effective_security == "Phishing" for e in emails),
                    "promotional": sum(e.effective_security == "Promotional" for e in emails),
                    "pending_tasks": len(pending), "overdue_tasks": len(overdue),
                    "upcoming_deadlines": len(upcoming), "unanswered": len(unanswered),
                    "failed": sum(e.processing_status == "failed" for e in repo.list_emails(limit=5000)),
                },
                "critical_notices": [email_dict(e) for e in sorted(legit, key=lambda e: -e.importance_score) if e.priority == "Critical"][:6],
                "upcoming": [deadline_dict(d, repo) for d in upcoming[:8]],
                "next_actions": [r.as_dict() for r in ranked[:6]],
                "recommendation": task_ranking.recommendation_text(ranked),
                "recent": [email_dict(e) for e in emails[:8]],
                "categories": cats,
                "priorities": {p: sum(e.priority == p for e in legit) for p in PRIORITY_ORDER},
            }

    # --------------------------------------------------------------- emails
    def emails(self, *, categories=None, priorities=None, sender=None, search=None, date_from=None, date_to=None,
               security=None, exclude_security=None, limit: int = 300, offset: int = 0) -> list[dict]:
        with session_scope() as s:
            repo = Repository(s, self.user_id)
            rows = repo.list_emails(categories=categories, priorities=priorities, sender=sender,
                                    search=(search or "").strip()[:200] or None, date_from=date_from, date_to=date_to,
                                    security=security, exclude_security=exclude_security, limit=limit, offset=offset)
            return [email_dict(e) for e in rows]

    def important_emails(self, priorities=None, categories=None, date_from=None, date_to=None) -> list[dict]:
        rows = self.emails(priorities=priorities or ["Critical", "High"], categories=categories, date_from=date_from,
                           date_to=date_to, exclude_security=["Spam", "Phishing"])
        return sorted(rows, key=lambda r: (PRIORITY_ORDER.get(r["priority"], 9), -r["importance_score"]))

    def email_detail(self, email_id: int) -> Optional[dict]:
        with session_scope() as s:
            repo = Repository(s, self.user_id)
            e = repo.get_email(email_id)
            if e is None:
                return None
            d = email_dict(e, full=True)
            d["deadlines"] = [deadline_dict(x, repo) for x in repo.deadlines_for_email(email_id)]
            d["tasks"] = [task_dict(t, repo) for t in repo.tasks_for_email(email_id)]
            d["changes"] = [{"type": c.change_type, "note": c.note} for c in repo.list_changes()
                            if c.source_email_id == email_id or any(c.old_deadline_id == x["id"] for x in d["deadlines"])]
            return d

    def set_read(self, email_id: int, is_read: bool) -> dict:
        with session_scope() as s:
            e = Repository(s, self.user_id).get_email(email_id)
            if e is None:
                raise ValueError("Email not found")
            e.is_read = bool(is_read)
        return self.email_detail(email_id)  # type: ignore[return-value]

    def logout_everywhere(self) -> None:
        """Invalidate every session token issued to this user so far."""
        with session_scope() as s:
            u = Repository(s, self.user_id).user()
            u.session_epoch = (u.session_epoch or 0) + 1

    def session_epoch(self) -> int:
        with session_scope() as s:
            return Repository(s, self.user_id).user().session_epoch or 0

    def senders(self) -> list[str]:
        with session_scope() as s:
            return Repository(s, self.user_id).senders()

    def security_overview(self) -> dict:
        with session_scope() as s:
            repo = Repository(s, self.user_id)
            emails = repo.list_emails(only_processed=True, limit=5000)
            flagged = [e for e in emails if e.effective_security in ("Spam", "Phishing")]
            return {
                "total_spam": sum(e.effective_security == "Spam" for e in emails),
                # Same definition as dashboard.stats.suspicious: emails flagged as phishing.
                "suspicious": sum(e.effective_security == "Phishing" for e in emails),
                # Legitimate emails that still carry some risk indicators (shown as "review with care").
                "low_risk": sum(e.risk_level in ("Low", "Medium") and e.effective_security == "Legitimate" for e in emails),
                "phishing": sum(e.effective_security == "Phishing" for e in emails),
                "promotional": sum(e.effective_security == "Promotional" for e in emails),
                "threats": [email_dict(e, full=True) for e in sorted(flagged, key=lambda e: e.received_at, reverse=True)],
                "promotions": [email_dict(e) for e in emails if e.effective_security == "Promotional"],
                "low_risk_flags": [email_dict(e, full=True) for e in emails if e.effective_security == "Legitimate" and e.risk_level == "Low"],
            }

    def correct_email(self, email_id: int, category: Optional[str] = None, security: Optional[str] = None) -> dict:
        from backend.schemas.email_schema import CATEGORIES, SECURITY_LABELS
        if category and category not in CATEGORIES:
            raise ValueError("Unknown category")
        if security and security not in SECURITY_LABELS:
            raise ValueError("Unknown security label")
        with session_scope() as s:
            repo = Repository(s, self.user_id)
            e = repo.get_email(email_id)
            if e is None:
                raise ValueError("Email not found")
            if category:
                e.user_category_override = category
            if security:
                e.user_security_override = security
            email_ingestion.process_email(repo, e, use_llm=False)
        return self.email_detail(email_id)  # full detail incl. deadlines, tasks and changes

    # ---------------------------------------------------- deadlines & tasks
    def deadlines(self, window: str = "upcoming", include_superseded: bool = False) -> list[dict]:
        now = clock.now()
        local = clock.to_local(now)
        sod = local.replace(hour=0, minute=0, second=0, microsecond=0)
        with session_scope() as s:
            repo = Repository(s, self.user_id)
            statuses = None if include_superseded else ["Pending", "Completed"]
            rows = repo.list_deadlines(statuses=statuses)
            def keep(d: Deadline) -> bool:
                dt = clock.to_local(d.deadline) if d.deadline else None
                if window == "today":
                    return dt is not None and sod <= dt < sod + timedelta(days=1) and d.status == "Pending"
                if window == "tomorrow":
                    return dt is not None and sod + timedelta(days=1) <= dt < sod + timedelta(days=2) and d.status == "Pending"
                if window == "week":
                    return dt is not None and now <= dt <= now + timedelta(days=7) and d.status == "Pending"
                if window == "overdue":
                    return dt is not None and dt < now and d.status == "Pending"
                if window == "completed":
                    return d.status == "Completed"
                if window == "verify":
                    return d.needs_verification and d.status == "Pending"
                if window == "upcoming":
                    return d.status == "Pending" and (dt is None or dt >= now)
                return True
            return [deadline_dict(d, repo) for d in rows if keep(d)]

    def deadline_changes(self) -> list[dict]:
        with session_scope() as s:
            repo = Repository(s, self.user_id)
            out = []
            for c in repo.list_changes():
                old, new = repo.get_deadline(c.old_deadline_id), repo.get_deadline(c.new_deadline_id) if c.new_deadline_id else None
                out.append({"type": c.change_type, "note": c.note, "old": deadline_dict(old, repo) if old else None,
                            "new": deadline_dict(new, repo) if new else None,
                            "old_value": clock.fmt(c.old_value) if c.old_value else None,
                            "new_value": clock.fmt(c.new_value) if c.new_value else None})
            return out

    def set_deadline_status(self, deadline_id: int, status: str) -> dict:
        if status not in ("Pending", "Completed", "Dismissed"):
            raise ValueError("Invalid status")
        with session_scope() as s:
            repo = Repository(s, self.user_id)
            d = repo.get_deadline(deadline_id)
            if d is None:
                raise ValueError("Deadline not found")
            d.status = status
            return deadline_dict(d, repo)

    def tasks(self, statuses: Optional[list[str]] = None) -> list[dict]:
        with session_scope() as s:
            repo = Repository(s, self.user_id)
            rows = repo.list_tasks(statuses=statuses)
            out = [task_dict(t, repo) for t in rows]
            far = "9999"
            return sorted(out, key=lambda t: (TASK_STATUSES.index(t["status"]), t["deadline"] or far,
                                              PRIORITY_ORDER.get(t["priority"], 9)))

    def update_task(self, task_id: int, status: Optional[str] = None, title: Optional[str] = None,
                    deadline: Optional[datetime] = None) -> dict:
        if status and status not in TASK_STATUSES:
            raise ValueError(f"status must be one of {TASK_STATUSES}")
        with session_scope() as s:
            repo = Repository(s, self.user_id)
            t = repo.get_task(task_id)
            if t is None:
                raise ValueError("Task not found")
            if status:
                t.status = status
                if status == "Completed" and not t.completed_evidence:
                    t.completed_evidence = f"Marked completed by you on {clock.fmt(clock.now())}"
            if title:
                t.title = title.strip()[:300]
                t.user_edited = True
            if deadline:
                t.deadline = deadline if deadline.tzinfo else deadline.replace(tzinfo=clock.tz())
                t.user_edited = True
            return task_dict(t, repo)

    def ranked_tasks(self) -> dict:
        with session_scope() as s:
            repo = Repository(s, self.user_id)
            items = task_ranking.rank_tasks(repo)
            groups = task_ranking.group_by_bucket(items)
            return {"items": [i.as_dict() for i in items],
                    "groups": {k: [i.as_dict() for i in v] for k, v in groups.items()},
                    "recommendation": task_ranking.recommendation_text(items),
                    "weights": task_ranking.WEIGHTS}

    def unanswered(self) -> list[dict]:
        with session_scope() as s:
            return [email_dict(e) for e in task_ranking.detect_unanswered(Repository(s, self.user_id))]

    # ------------------------------------------------- briefings / summaries
    def briefing(self, kind: str = "morning", start: Optional[datetime] = None, end: Optional[datetime] = None) -> dict:
        with session_scope() as s:
            return briefing_mod.generate_briefing(Repository(s, self.user_id), kind, start, end)

    def summarize(self, start: Optional[datetime] = None, end: Optional[datetime] = None,
                  category: Optional[str] = None, title: str = "Summary") -> dict:
        with session_scope() as s:
            repo = Repository(s, self.user_id)
            emails = repo.list_emails(categories=[category] if category else None, date_from=start, date_to=end,
                                      exclude_security=["Spam", "Phishing"], only_processed=True)
            return summarization.digest(emails, title, start, end)

    # ---------------------------------------------------------- assistant
    def ask(self, question: str, session_id: str = "default") -> dict:
        from backend.agent.agent import MailMindAgent

        with session_scope() as s:
            return MailMindAgent(Repository(s, self.user_id), session_id).run(question).model_dump()

    def chat_history(self, session_id: str = "default") -> list[dict]:
        with session_scope() as s:
            return [{"role": m.role, "content": m.content, "metadata": m.message_metadata}
                    for m in Repository(s, self.user_id).chat_history(session_id, 50)]

    def search(self, query: str, k: int = 6) -> list[dict]:
        with session_scope() as s:
            res = HybridRetriever(Repository(s, self.user_id)).retrieve(query, k=k)
            return [{"email_id": r.email_id, "subject": r.metadata.get("subject"), "score": round(r.score, 3),
                     "sources": r.sources, "text": r.body} for r in res]

    def draft_reply(self, email_id: int, intent: str = "professional", instructions: str = "") -> dict:
        with session_scope() as s:
            return reply_assistant.draft_reply(Repository(s, self.user_id), email_id, intent, instructions)

    # ------------------------------------------------------------ calendar
    def calendar_prepare(self, deadline_id: int) -> dict:
        with session_scope() as s:
            return calendar_service.prepare_event(Repository(s, self.user_id), deadline_id)

    def calendar_confirm(self, deadline_id: int, token: str) -> dict:
        with session_scope() as s:
            return calendar_service.confirm_event(Repository(s, self.user_id), deadline_id, token)

    def calendar_items(self) -> list[dict]:
        return [d for d in self.deadlines("all") if d["deadline"]]

    def ics(self, deadline_id: int) -> str:
        with session_scope() as s:
            repo = Repository(s, self.user_id)
            d = repo.get_deadline(deadline_id)
            if d is None or d.deadline is None:
                raise ValueError("Deadline not found or has no date")
            return calendar_service.to_ics(d, repo.get_email(d.email_id))

    # ------------------------------------------------------------ settings
    def get_settings_view(self) -> dict:
        with session_scope() as s:
            p = Repository(s, self.user_id).preferences()
            return {"preferences": {"important_senders": p.important_senders or [],
                                    "important_categories": p.important_categories or [], "timezone": p.timezone,
                                    "briefing_frequency": p.briefing_frequency, "notify_critical": p.notify_critical}}

    def update_preferences(self, **kw: Any) -> dict:
        allowed = {"important_senders", "important_categories", "timezone", "briefing_frequency", "notify_critical"}
        with session_scope() as s:
            p = Repository(s, self.user_id).preferences()
            for k, v in kw.items():
                if k not in allowed:
                    raise ValueError(f"Unknown preference {k}")
                if k == "briefing_frequency" and v not in ("daily", "twice", "weekly", "off"):
                    raise ValueError("Invalid briefing frequency")
                if k == "timezone":
                    from zoneinfo import ZoneInfo
                    ZoneInfo(v)  # validates
                if k == "important_senders":
                    v = [str(x).strip().lower()[:200] for x in v if str(x).strip()][:50]
                setattr(p, k, v)
        return self.get_settings_view()

    def disconnect_gmail(self) -> bool:
        from backend.services import gmail_service
        with session_scope() as s:
            return gmail_service.disconnect(Repository(s, self.user_id))

    def delete_all_data(self, delete_account: bool = False) -> dict:
        from backend.rag.vector_store import drop_vector_store

        try:
            if delete_account:
                drop_vector_store(self.user_id)
            else:
                get_vector_store(self.user_id).reset()
        except Exception as exc:
            log.error("Vector store reset failed: %s", exc)
        with session_scope() as s:
            return Repository(s, self.user_id).delete_all_user_data(delete_account=delete_account)

    def agent_logs(self, limit: int = 50) -> list[dict]:
        with session_scope() as s:
            return [{"id": l.id, "task": l.task, "tool": l.tool_name, "status": l.status,
                     "ms": round(l.execution_time, 1), "error": l.error_message, "result": l.result_summary,
                     "arguments": l.arguments, "at": clock.fmt(l.created_at)}
                    for l in Repository(s, self.user_id).agent_logs(limit)]
