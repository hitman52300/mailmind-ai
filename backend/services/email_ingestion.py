"""Module B: email ingestion and processing pipeline.

raw email -> normalise (HTML to text, signature removal) -> de-duplicate -> store
-> security analysis -> classification -> deadline + action extraction
-> importance/priority -> summary -> RAG indexing -> processing status.

Each step is isolated: a failure marks the email ``failed`` with the error
message and never stops the rest of the batch.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

from config import get_settings
from backend.database.models import Email
from sqlalchemy.exc import IntegrityError

from backend.database.repository import Repository
from backend.rag.hybrid_retriever import HybridRetriever
from backend.schemas.email_schema import Attachment, RawEmail
from backend.services import action_extraction, classification, deadline_extraction, importance, security, summarization
from backend.utils import clock
from backend.utils.logging_config import get_logger
from backend.utils.text import content_hash, html_to_text, normalize_text, parse_sender, strip_signature, truncate

log = get_logger("ingestion")


@dataclass
class IngestStats:
    fetched: int = 0
    stored: int = 0
    duplicates: int = 0
    skipped_existing: int = 0
    processed: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def normalize_raw(raw: RawEmail) -> tuple[str, list[dict]]:
    links: list[dict] = []
    text = raw.body_text or ""
    if raw.body_html:
        html_text, html_links = html_to_text(raw.body_html)
        links = [{"url": ln.url, "text": ln.text} for ln in html_links]
        if not text.strip():
            text = html_text
    text = strip_signature(normalize_text(text))
    if not text.strip():
        text = "(This email has no readable text content.)"
    return text, links


def store_raw(repo: Repository, raw: RawEmail) -> tuple[Optional[Email], str]:
    """Returns (email, status) where status is stored|existing|duplicate."""
    existing = repo.get_email_by_message_id(raw.message_id)
    if existing:
        return existing, "existing"
    body, links = normalize_raw(raw)
    h = content_hash(raw.subject, parse_sender(raw.sender)[1], body)
    dup = repo.find_by_hash(h)
    _, _, domain = parse_sender(raw.sender)
    email = Email(
        gmail_message_id=raw.message_id, thread_id=raw.thread_id or raw.message_id, subject=raw.subject[:998],
        sender=raw.sender[:400], sender_domain=domain, recipient=raw.to[:1000], body=body, snippet=truncate(body, 200),
        received_at=raw.received_at, attachments=[a.model_dump() for a in raw.attachments], links=links, content_hash=h,
        is_read=raw.is_read, is_replied=raw.is_replied, is_demo=raw.is_demo,
        is_duplicate_of=dup.id if dup else None,
        processing_status="duplicate" if dup else "pending",
    )
    repo.add_email(email)
    return email, "duplicate" if dup else "stored"


def process_email(repo: Repository, email: Email, retriever: Optional[HybridRetriever] = None, use_llm: bool = True) -> Email:
    try:
        prefs = repo.preferences()
        sec = security.detect(str(email.id), email.sender, email.subject, email.body, email.links, email.attachments)
        email.security_label = sec.label
        email.spam_probability = sec.spam_probability
        email.risk_level = sec.risk_level
        email.security_reasons = sec.reasons
        email.security_recommendation = sec.recommended_action
        email.security_confidence = sec.confidence
        if email.user_security_override:
            sec = sec.model_copy(update={"label": email.user_security_override})

        cls = classification.classify(email.sender, email.subject, email.body, sec, use_llm=use_llm)
        email.category = cls.category
        email.category_confidence = cls.confidence
        email.classification_reason = cls.explanation
        category = email.effective_category or cls.category

        ctx = deadline_extraction.EmailContext(ref=str(email.id), subject=email.subject, body=email.body,
                                               sender=email.sender, received_at=email.received_at, category=category,
                                               security_label=sec.label)
        items = deadline_extraction.extract_deadlines(ctx, use_llm=use_llm)
        tasks = action_extraction.extract_tasks(ctx, items)
        imp = importance.score_email(
            sender=email.sender, subject=email.subject, body=email.body, category=category, security=sec,
            deadlines=items, tasks=tasks, now=clock.now(), important_senders=prefs.important_senders,
            important_categories=prefs.important_categories,
            is_cancellation=any(i.change_type == "cancelled" for i in items))
        email.priority = imp.priority
        email.importance_score = imp.score
        email.importance_reasons = imp.reasons
        email.importance_factors = imp.factors
        email.required_action = imp.required_action
        email.needs_reply = imp.needs_reply

        stored_deadlines = deadline_extraction.store_deadlines(repo, email, items, imp.priority)
        action_extraction.store_tasks(repo, email, tasks, stored_deadlines, imp.priority)
        email.summary = summarization.summarize_email(email, use_llm=False)
        (retriever or HybridRetriever(repo)).index_email(email)
        email.processing_status = "processed"
        email.processing_error = ""
        email.processed_at = clock.now()
    except Exception as exc:  # isolate failures per email
        log.exception("Processing failed for email %s", email.id)
        email.processing_status = "failed"
        email.processing_error = f"{type(exc).__name__}: {exc}"[:1000]
    repo.s.flush()
    return email


def ingest(repo: Repository, raws: Iterable[RawEmail], use_llm: bool = True) -> IngestStats:
    stats = IngestStats()
    retriever = HybridRetriever(repo)
    raws = sorted(raws, key=lambda r: r.received_at)  # chronological so updates link to earlier notices
    for raw in raws:
        stats.fetched += 1
        try:
            # A savepoint per email: if one insert fails (e.g. a duplicate written by a concurrent sync),
            # only that email is rolled back and the rest of the batch continues on a healthy session.
            with repo.s.begin_nested():
                email, status = store_raw(repo, raw)
        except IntegrityError:
            stats.skipped_existing += 1
            continue
        except Exception as exc:
            stats.failed += 1
            stats.errors.append(f"{raw.message_id}: {type(exc).__name__}")
            log.error("Could not store %s: %s", raw.message_id, type(exc).__name__)
            continue
        if status == "existing":
            stats.skipped_existing += 1
            continue
        if status == "duplicate":
            stats.duplicates += 1
            continue
        stats.stored += 1
        try:
            with repo.s.begin_nested():
                process_email(repo, email, retriever, use_llm=use_llm)
        except Exception as exc:  # database-level failure while saving the results for this email
            log.error("Could not save analysis for %s: %s", raw.message_id, type(exc).__name__)
            email = repo.get_email_by_message_id(raw.message_id) or email
            if email.id is not None:
                email.processing_status, email.processing_error = "failed", type(exc).__name__
        if email.processing_status == "processed":
            stats.processed += 1
        else:
            stats.failed += 1
            stats.errors.append(f"{raw.message_id}: {email.processing_error}")
    return stats


# ---------------------------------------------------------------- demo data

def load_demo_dataset(path: Optional[Path] = None) -> dict:
    path = path or get_settings().demo_dataset
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def demo_raw_emails(path: Optional[Path] = None) -> list[RawEmail]:
    """Synthetic sample emails. Ground-truth ``labels`` are stripped before the pipeline sees them."""
    data = load_demo_dataset(path)
    out = []
    for e in data["emails"]:
        out.append(RawEmail(
            message_id=e["id"], thread_id=e.get("thread_id", ""), subject=e["subject"], sender=e["sender"],
            to=e.get("to", ""), received_at=datetime.fromisoformat(e["received_at"]), body_text=e.get("body_text", ""),
            body_html=e.get("body_html", ""), attachments=[Attachment(**a) for a in e.get("attachments", [])],
            is_read=e.get("is_read", False), is_replied=e.get("is_replied", False), is_demo=True))
    return out


def reprocess_all(repo: Repository, use_llm: bool = True) -> IngestStats:
    """Re-run the AI pipeline over stored emails (e.g. after changing preferences or the model)."""
    from sqlalchemy import delete
    from backend.database.models import Deadline, DeadlineChange, Task
    for model in (DeadlineChange, Task, Deadline):
        repo.s.execute(delete(model).where(model.user_id == repo.user_id))
    stats = IngestStats()
    retriever = HybridRetriever(repo)
    for email in sorted(repo.list_emails(limit=5000), key=lambda e: e.received_at):
        process_email(repo, email, retriever, use_llm=use_llm)
        stats.processed += email.processing_status == "processed"
        stats.failed += email.processing_status == "failed"
    return stats
