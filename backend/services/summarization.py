"""Module J: summaries (single email, daily, weekly, category-wise).

Extractive by default: picks the sentences that carry actions, dates and key
facts, so a summary can only contain text that is in the email. When an LLM is
available, single-email summaries can be rewritten more fluently, with the
email passed as untrusted data.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime
from typing import Iterable

from backend.database.models import Email
from backend.llm.client import LLMUnavailable, get_llm, wrap_untrusted
from backend.utils import clock
from backend.utils.text import split_sentences, tokenize, truncate

KEY = re.compile(r"\b(must|please|submit|register|deadline|last date|due|scheduled|will be held|interview|exam|"
                 r"selected|shortlisted|postponed|extended|cancelled|revised|required|eligibility|fee|confirm|"
                 r"apply|bring|report|attend|on or before|by \d)", re.I)
DATEISH = re.compile(r"\b(\d{1,2}\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*|tomorrow|today|next \w+day|\d{1,2}:\d{2})", re.I)
BOILER = re.compile(r"^(dear|hi|hello|hey|regards|best|thanks|love|sincerely|warm regards)\b|^[A-Z][\w .,]+$", re.I)


def summarize_text(subject: str, body: str, max_sentences: int = 2) -> str:
    sents = [s for s in split_sentences(body) if len(s) > 25 and not BOILER.match(s.strip())]
    if not sents:
        return truncate(subject, 160)
    subj = set(tokenize(subject))
    scored = []
    for i, s in enumerate(sents):
        sc = 2.0 * bool(KEY.search(s)) + 1.5 * bool(DATEISH.search(s)) + 0.5 * len(subj & set(tokenize(s))) - 0.05 * i
        scored.append((sc, i, s))
    top = sorted(sorted(scored, reverse=True)[:max_sentences], key=lambda x: x[1])
    return truncate(" ".join(s for _, _, s in top), 320)


def summarize_email(email: Email, use_llm: bool = False) -> str:
    if use_llm:
        llm = get_llm()
        if llm.available():
            try:
                return llm.chat("Summarise the email in at most 2 sentences. Keep every date exactly as written. "
                                "Do not add information.", wrap_untrusted(f"Subject: {email.subject}\n\n{email.body[:3000]}"),
                                max_tokens=150).strip()
            except LLMUnavailable:
                pass
    return summarize_text(email.subject, email.body)


def digest(emails: Iterable[Email], title: str, start: datetime | None = None, end: datetime | None = None) -> dict:
    """Structured multi-email summary used for daily/weekly/category summaries."""
    emails = [e for e in emails if (start is None or e.received_at >= start) and (end is None or e.received_at <= end)]
    by_cat: dict[str, list[Email]] = defaultdict(list)
    for e in emails:
        by_cat[e.effective_category or "Uncategorised"].append(e)
    pr = Counter(e.priority for e in emails if e.effective_security not in ("Spam", "Phishing"))
    sec = Counter(e.effective_security for e in emails)
    lines = [f"{title}: {len(emails)} emails"]
    important = sorted([e for e in emails if e.priority in ("Critical", "High") and e.effective_security not in ("Spam", "Phishing")],
                       key=lambda e: (0 if e.priority == "Critical" else 1, e.received_at))
    for e in important[:8]:
        lines.append(f"- [{e.priority}] {e.subject} ({clock.fmt(e.received_at, False)}): {e.summary}")
    return {
        "title": title,
        "total": len(emails),
        "by_priority": dict(pr),
        "by_security": dict(sec),
        "by_category": {k: [{"id": e.id, "subject": e.subject, "priority": e.priority, "summary": e.summary}
                            for e in v] for k, v in by_cat.items()},
        "important": [{"id": e.id, "subject": e.subject, "priority": e.priority, "summary": e.summary,
                       "sender": e.sender, "received_at": clock.fmt(e.received_at)} for e in important],
        "text": "\n".join(lines),
    }
