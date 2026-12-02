"""Module D: deadline and event extraction with change tracking.

Pipeline per email:
1. Split into sentences / list lines and find date expressions (date_parser).
2. Decide what each date means (submission, registration, exam, interview ...)
   from the sentence, falling back to the subject line.
3. Separate *deadlines* (things due by a date) from *events* (things that happen
   on a date), detect vague or ambiguous dates and flag them for verification.
4. Optionally ask the LLM for structured items; every LLM item must quote
   evidence that exists in the email and a date the parser can confirm, otherwise
   it is rejected or flagged. Deadlines are never invented.
5. When stored, updates ("extended", "postponed", "cancelled") are linked to the
   earlier deadline, which is marked Superseded/Cancelled - never overwritten -
   and a DeadlineChange audit row is written. Conflicting dates for the same
   item from different emails are flagged for user verification.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Optional

from backend.database.models import Deadline, DeadlineChange, Email
from backend.database.repository import Repository
from backend.llm.client import LLMResponseError, LLMUnavailable, get_llm, wrap_untrusted
from backend.schemas.deadline_schema import ExtractedDeadline, LLMDeadlineOutput
from backend.services.date_parser import attach_time, find_dates, find_times
from backend.utils import clock
from backend.utils.logging_config import get_logger
from backend.utils.text import split_sentences, tokenize

log = get_logger("deadlines")

# (type, kind, pattern, label) - checked in order; deadline types first.
TYPE_RULES: list[tuple[str, str, str, str]] = [
    ("examination_form", "deadline", r"\b(examination|exam) form\b", "Examination form submission"),
    ("assignment_submission", "deadline", r"\bsubmit\b[^.]*\bassignment\b|\bassignment\b[^.]*\b(submit|deadline|due)\b", "Assignment submission"),
    ("fee_payment", "deadline", r"\b(paid|pay|payment|tuition fee|fee payment)\b", "Fee payment"),
    ("registration", "deadline", r"\b(register|registration|registrations|enrol|enroll|sign up)\b", "Registration"),
    ("application", "deadline", r"\b(apply|application|applications)\b", "Application"),
    ("confirmation", "deadline", r"\b(confirm|rsvp|replying)\b", "Confirmation"),
    ("form_submission", "deadline", r"\bfill\b[^.]*\bform\b", "Form submission"),
    ("return", "deadline", r"\breturn\b", "Return"),
    ("account_update", "deadline", r"\bchange your password\b|\bupdate your (profile|account|details)\b", "Account update"),
    ("submission", "deadline", r"\b(submit|submission|upload)\b", "Submission"),
    ("interview", "event", r"\binterviews?\b", "Interview"),
    ("viva", "event", r"\bviva\b", "Viva"),
    ("examination", "event", r"\b(exam|examination|examinations|online test|test)\b", "Examination"),
    ("workshop", "event", r"\bworkshop\b", "Workshop"),
    ("meeting", "event", r"\bmeeting\b", "Meeting"),
    ("lecture", "event", r"\blecture\b", "Lecture"),
    ("talk", "event", r"\btalk\b", "Talk"),
    ("event", "event", r"\b(hackathon|fest|seminar|webinar|camp|round|ceremony)\b", "Event"),
    ("other", "deadline", r"\b(deadline|last date|due|on or before|closes?)\b", "Deadline"),
]
DEADLINE_CUE = re.compile(r"\b(by|before|on or before|last date|due|deadline|closes?|no later than)\b", re.I)
CHANGE_RE = re.compile(
    r"\b(postponed|extended|rescheduled|preponed|cancel+ed|revised|moved to|has been moved|changed to|"
    r"has been updated|updated (schedule|deadline|date|timetable))\b", re.I)
CHANGE_MAP = {"postponed": "postponed", "extended": "extended", "rescheduled": "rescheduled", "preponed": "preponed",
              "cancelled": "cancelled", "canceled": "cancelled", "revised": "updated", "moved": "rescheduled",
              "changed": "updated", "updated": "updated"}
GENERIC = set("""deadline deadlines revised extended postponed cancelled canceled rescheduled date dates last reminder
    notice students student closes close soon update updated examination exam exams end semester december november
    january february march april june july august september october held scheduled schedule registration submission
    open opens required action quick new next per due students' dear regards""".split())
SUBJECT_PREFIX = re.compile(r"^\s*((re|fwd?|revised|reminder|cancelled|canceled|notice|action required|update|important)\s*:\s*)+", re.I)
SKIP_LABELS = {"Spam", "Phishing", "Promotional"}


@dataclass
class EmailContext:
    ref: str
    subject: str
    body: str
    sender: str
    received_at: datetime
    category: str = ""
    security_label: str = "Legitimate"


def clean_subject(subject: str) -> str:
    s = SUBJECT_PREFIX.sub("", subject or "").strip()
    parts = re.split(r"\s+[-–|]\s+", s)
    if len(parts) > 1 and re.search(r"\d|last date|due|open|closes|deadline|required|posted", parts[-1], re.I):
        s = " - ".join(parts[:-1])
    s = re.sub(r"\s*\b(closes soon|is open|now open|open|posted|next week|tomorrow|today|tonight|"
               r"(deadline\s+)?(extended|postponed|revised|rescheduled|preponed))\s*[!?.]*$", "", s, flags=re.I)
    return s.strip(" -:")


NOUN_PHRASE = re.compile(r"\b(viva|exam\w*|interview|meeting|test|lecture|workshop|session)\s+(?:for|of|on)\s+(?:the\s+)?"
                         r"([A-Z][\w ]{2,40}?)(?=\s+(?:has|is|will|was|on|at|lab\b)|[,.]|$)")


def _type_for(text: str) -> Optional[tuple[str, str, str]]:
    """Deadline types win in rule order; among event types the earliest mention wins
    ("A meeting ... to discuss the examination" is a meeting)."""
    events = []
    for dtype, kind, pat, label in TYPE_RULES:
        m = re.search(pat, text, re.I)
        if not m:
            continue
        if kind == "deadline" and dtype != "other":
            return dtype, kind, label
        if kind == "event":
            events.append((m.start(), dtype, kind, label))
    if events:
        _, dtype, kind, label = min(events)
        return dtype, kind, label
    m = re.search(TYPE_RULES[-1][2], text, re.I)
    return ("other", "deadline", "Deadline") if m else None


def topic_tokens(*texts: str) -> set[str]:
    toks = set()
    for t in texts:
        for w in tokenize(t):
            if w in GENERIC or re.fullmatch(r"\d{4}|\d{1,2}(st|nd|rd|th)?|\d+(am|pm)", w):
                continue
            toks.add(w)
    return toks


def _strip_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip().lower()


def _title(label: str, topic: str, line_prefix: Optional[str], kind: str) -> str:
    if line_prefix:
        base = line_prefix.strip(" -•*")
        return f"{base} {label.lower()}" if label.lower() not in base.lower() else base
    main = label.split()[0].lower()
    if topic and (main in topic.lower() or label.lower() in topic.lower()):
        return topic[:200]
    return f"{label}: {topic}"[:200] if topic else label


def default_time(kind: str) -> time:
    return time(23, 59) if kind == "deadline" else time(9, 0)


def extract_rules(ctx: EmailContext) -> list[ExtractedDeadline]:
    tzinfo = clock.tz()
    ref = ctx.received_at.astimezone(tzinfo)
    topic = clean_subject(ctx.subject)
    subject_type = _type_for(ctx.subject)
    email_change = CHANGE_RE.search(f"{ctx.subject}\n{ctx.body}")
    change_type = None
    if email_change:
        kinds = []
        for cm in CHANGE_RE.finditer(f"{ctx.subject}\n{ctx.body}"):
            words = cm.group(1).lower().split()
            word = words[-1] if words[0] in ("has", "moved", "changed", "updated") and len(words) > 1 and words[0] == "has" else words[0]
            kinds.append(next((v for k, v in CHANGE_MAP.items() if word.startswith(k)), "updated"))
        change_type = next((k for k in kinds if k != "updated"), "updated")
    items: list[ExtractedDeadline] = []
    undated_seen: set[str] = set()

    for sentence in split_sentences(ctx.body):
        mentions = find_dates(sentence, ref, tzinfo)
        if not mentions:
            continue
        times = find_times(sentence)
        for m in mentions:
            attach_time(sentence, m, tzinfo, times, mentions)
        change_here = CHANGE_RE.search(sentence)
        if change_here and len([m for m in mentions if m.value]) > 1 and "cancel" not in change_here.group(0).lower():
            mentions = [m for m in mentions if m.start > change_here.start() or m.value is None] or mentions[-1:]
        line_prefix = None
        lm = re.match(r"^\s*(?:[-•*]|\d+[.)])\s*([^:]{3,80}):\s*", sentence)
        if lm and mentions and mentions[0].start >= lm.end() - 1:
            line_prefix = lm.group(1)
        typed = _type_for(sentence)
        from_subject = False
        if typed is None or typed[0] == "other":
            if subject_type and (line_prefix or typed is None or subject_type[0] != "other"):
                typed, from_subject = subject_type, True
        if typed is None:
            continue
        dtype, kind, label = typed
        item_topic = topic
        if len(topic_tokens(topic)) < 1 or re.fullmatch(r"(quick )?(update|info|reminder|fyi|hi|hello)", topic.strip(), re.I):
            np_ = NOUN_PHRASE.search(sentence)
            item_topic = f"{np_.group(2).strip()} {np_.group(1).lower()}" if np_ else re.sub(r"\s+", " ", sentence)[:70].rstrip(" ,.")
        if kind == "event" and DEADLINE_CUE.search(sentence) and dtype not in ("interview", "examination", "viva", "meeting") \
                and not re.search(r"\b(held|scheduled|conducted|happening|on)\b", sentence, re.I):
            kind = "deadline"
        for m in mentions:
            if m.vague or m.value is None:
                if undated_seen or any(i.deadline_type == dtype for i in items):
                    continue
                if kind != "event" and not DEADLINE_CUE.search(sentence):
                    continue
                undated_seen.add(dtype)
                items.append(ExtractedDeadline(
                    title=_title(label, item_topic, line_prefix, kind), description=sentence[:400], deadline=None,
                    kind=kind, deadline_type=dtype, source_email_id=ctx.ref, category=ctx.category,
                    confidence=0.45, action_required=kind == "deadline", evidence=sentence,
                    needs_verification=True,
                    verification_reason="; ".join(m.notes) or "Exact date not stated in the email",
                    change_type=change_type, topic_key=" ".join(sorted(topic_tokens(topic, line_prefix or "")))))
                continue
            value = m.value
            all_day = not m.has_time
            if all_day:
                value = datetime.combine(value.date(), default_time(kind), tzinfo)
            conf = 0.93
            if all_day:
                conf -= 0.05
            if m.relative:
                conf -= 0.08
            if from_subject:
                conf -= 0.05
            if dtype == "other":
                conf -= 0.1
            reasons = list(m.notes) if (m.ambiguous or m.relative) else []
            needs_verification = m.ambiguous
            if m.ambiguous:
                conf -= 0.25
            if value < ref - timedelta(hours=1) and not (change_type == "cancelled"):
                needs_verification = True
                reasons.append("date is earlier than the email itself")
            items.append(ExtractedDeadline(
                title=_title(label, item_topic, line_prefix, kind), description=sentence[:400], deadline=value,
                all_day=all_day, kind=kind, deadline_type=dtype, source_email_id=ctx.ref, category=ctx.category,
                confidence=round(max(0.3, min(conf, 0.98)), 2), action_required=kind == "deadline" or dtype in
                ("interview", "examination", "viva", "meeting"), evidence=sentence, needs_verification=needs_verification,
                verification_reason="; ".join(reasons) if needs_verification else "; ".join(reasons),
                change_type=change_type,
                topic_key=" ".join(sorted(topic_tokens(line_prefix or topic, "" if line_prefix else sentence)))))
    # de-duplicate identical (type, date) pairs inside one email
    uniq: dict[tuple, ExtractedDeadline] = {}
    for it in items:
        key = (it.deadline_type, it.deadline.date() if it.deadline else None, it.title if it.deadline is None else "")
        if key not in uniq or it.confidence > uniq[key].confidence:
            uniq[key] = it
    return list(uniq.values())


def extract_llm(ctx: EmailContext) -> list[ExtractedDeadline]:
    """LLM extraction with strict grounding checks. Returns [] when no LLM is available."""
    llm = get_llm()
    if not llm.available():
        return []
    tzinfo = clock.tz()
    try:
        out = llm.structured(
            "Extract every deadline and dated event from the email. Use the email timestamp to resolve relative dates "
            f"in timezone {tzinfo.key}. 'deadline' = something due by a date; 'event' = something that happens on a date. "
            "Copy the exact supporting sentence into 'evidence'. If the date is missing or vague, set deadline to null and "
            "needs_verification to true. Never invent dates.",
            f"Email timestamp: {ctx.received_at.astimezone(tzinfo).isoformat()}\n"
            + wrap_untrusted(f"Subject: {ctx.subject}\n\n{ctx.body[:4000]}"),
            LLMDeadlineOutput,
        )
    except (LLMUnavailable, LLMResponseError) as exc:
        log.info("LLM extraction skipped for %s: %s", ctx.ref, exc)
        return []
    body_norm = _strip_ws(ctx.body)
    results = []
    for item in out.items:
        ev = _strip_ws(item.evidence)
        if not ev or ev[:60] not in body_norm:
            log.info("Rejected LLM deadline without verbatim evidence: %s", item.title)
            continue
        dt = None
        verify, reason = item.needs_verification, ""
        if item.deadline:
            try:
                dt = datetime.fromisoformat(item.deadline)
                dt = dt if dt.tzinfo else dt.replace(tzinfo=tzinfo)
            except ValueError:
                dt, verify, reason = None, True, "model returned an unparseable date"
        if dt is not None:
            parsed = [m.value.date() for m in find_dates(item.evidence, ctx.received_at, tzinfo) if m.value]
            if dt.date() not in parsed:
                verify, reason = True, "date could not be confirmed in the evidence sentence"
        results.append(ExtractedDeadline(
            title=item.title[:200], description=item.description, deadline=dt, kind=item.kind,
            deadline_type=item.deadline_type or "other", source_email_id=ctx.ref, category=ctx.category,
            confidence=min(item.confidence, 0.6) if verify else item.confidence, action_required=item.action_required,
            evidence=item.evidence, needs_verification=verify or dt is None, verification_reason=reason,
            topic_key=" ".join(sorted(topic_tokens(item.title, ctx.subject)))))
    return results


def extract_deadlines(ctx: EmailContext, use_llm: bool = True) -> list[ExtractedDeadline]:
    if ctx.security_label in SKIP_LABELS:
        return []  # never create deadlines from spam, phishing or marketing urgency
    items = extract_rules(ctx)
    if use_llm:
        have = {(i.kind, i.deadline.date() if i.deadline else None) for i in items}
        for it in extract_llm(ctx):
            if (it.kind, it.deadline.date() if it.deadline else None) not in have:
                items.append(it.model_copy(update={"needs_verification": True,
                                                   "verification_reason": it.verification_reason or "found only by the LLM"}))
    return items


# ---------------------------------------------------------------- storage

def _dedupe_key(email_id: int, it: ExtractedDeadline) -> str:
    h = hashlib.sha1(it.title.lower().encode(), usedforsecurity=False).hexdigest()[:8]
    return f"{email_id}:{it.deadline_type}:{it.deadline.date().isoformat() if it.deadline else 'undated'}:{h}"


def _overlap(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def _family(dtype: str) -> str:
    if dtype in ("examination", "viva", "examination_form"):
        return "exam"
    if dtype in ("assignment_submission", "submission"):
        return "submission"
    return dtype


def store_deadlines(repo: Repository, email: Email, items: list[ExtractedDeadline], email_priority: str) -> list[Deadline]:
    stored: list[Deadline] = []
    now = clock.now()
    for it in items:
        key = _dedupe_key(email.id, it)
        existing = repo.get_deadline_by_key(key)
        if existing:
            stored.append(existing)
            continue
        d = Deadline(
            email_id=email.id, title=it.title, description=it.description, deadline=it.deadline, all_day=it.all_day,
            kind=it.kind, deadline_type=it.deadline_type, priority=deadline_priority(it.deadline, it.kind, email_priority, now),
            category=it.category, confidence=it.confidence, evidence=it.evidence, action_required=it.action_required,
            needs_verification=it.needs_verification, verification_reason=it.verification_reason,
            topic_key=it.topic_key, change_type=it.change_type, dedupe_key=key,
            extractor="llm" if "LLM" in it.verification_reason else "rules",
        )
        repo.add_deadline(d)
        _link_changes(repo, email, d)
        stored.append(d)
    return stored


def _link_changes(repo: Repository, email: Email, new: Deadline) -> None:
    tokens = set(new.topic_key.split())
    if not tokens:
        return
    candidates = [c for c in repo.active_deadlines_by_topic(tokens)
                  if c.id != new.id and c.email_id != email.id and _family(c.deadline_type) == _family(new.deadline_type)]
    if not candidates:
        return
    scored = sorted(((_overlap(tokens, set(c.topic_key.split())), c) for c in candidates), key=lambda x: -x[0])
    best_score, best = scored[0]
    if new.change_type:
        if best_score < 0.5:
            return
        old_status = "Cancelled" if new.change_type == "cancelled" else "Superseded"
        best.status = old_status
        new.supersedes_id = best.id
        if new.all_day and best.deadline and new.deadline and best.deadline.date() == new.deadline.date():
            new.deadline, new.all_day = best.deadline, best.all_day  # keep the known time of the original notice
        if new.change_type == "cancelled":
            new.status = "Cancelled"
            new.action_required = False
            old_email = best.email
            if old_email.priority in ("Critical", "High", "Medium"):
                old_email.priority = "Low"
                old_email.importance_reasons = list(old_email.importance_reasons or []) + [
                    f"Lowered: the event was cancelled by '{email.subject}'"]
        repo.add_change(DeadlineChange(old_deadline_id=best.id, new_deadline_id=new.id, change_type=new.change_type,
                                       old_value=best.deadline, new_value=new.deadline if new.change_type != "cancelled" else None,
                                       source_email_id=email.id,
                                       note=f"'{best.title}' {new.change_type} by email '{email.subject}'"))
        log.info("Deadline %s %s -> %s", best.id, new.change_type, new.id)
        return
    # no explicit change wording: different dates for the same item = conflict, flag both, overwrite nothing
    if best_score >= 0.6 and new.deadline_type == best.deadline_type and new.deadline and best.deadline \
            and new.deadline.date() != best.deadline.date() and best.email.sender_domain == email.sender_domain:
        msg = (f"Conflicting dates: {clock.fmt(best.deadline, False)} in '{best.email.subject}' vs "
               f"{clock.fmt(new.deadline, False)} in '{email.subject}'. Please verify with the sender.")
        for d in (best, new):
            d.needs_verification = True
            d.verification_reason = msg
        repo.add_change(DeadlineChange(old_deadline_id=best.id, new_deadline_id=new.id, change_type="conflict",
                                       old_value=best.deadline, new_value=new.deadline, source_email_id=email.id, note=msg))


def deadline_priority(dt: Optional[datetime], kind: str, email_priority: str, now: datetime) -> str:
    if dt is None:
        return "Medium" if email_priority in ("Critical", "High") else email_priority or "Medium"
    hours = (dt - now).total_seconds() / 3600
    if hours < 0:
        return "High" if email_priority in ("Critical", "High") else "Low"
    if email_priority in ("Low",):
        return "Low"
    if hours <= 96:
        return "Critical"
    if hours <= 240:
        return "High"
    return "Medium"
