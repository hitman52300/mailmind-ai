"""Module M: action item / urgent work detection.

Finds work the user must do even when no date is given:
* imperative sentences ("Submit the ...", "Please confirm ...")
* obligations addressed to the reader ("students must register ...",
  "you should prepare ...", "are requested to keep ...")
* passive obligations ("the fee must be paid ...")
* revision requests ("your synopsis requires revision")
* direct requests from people ("Can you send me ...", "Let me know ...")
* document checklists ("Documents required: ...")
* implied work (an interview implies preparing for it; a dated deadline with no
  explicit instruction becomes a task)

Suggestions ("may register", "encouraged to attend") are kept but marked
non-mandatory. Completion evidence ("we have received your payment") closes
matching tasks. Duplicate tasks across emails are merged, never repeated.
"""
from __future__ import annotations

import re
from datetime import datetime, time, timedelta
from typing import Optional

from backend.database.models import Deadline, Email, Task
from backend.database.repository import Repository
from backend.schemas.deadline_schema import ExtractedDeadline, ExtractedTask
from backend.services.date_parser import attach_time, find_dates
from backend.services.deadline_extraction import GENERIC, EmailContext, clean_subject, deadline_priority, topic_tokens
from backend.utils import clock
from backend.utils.logging_config import get_logger
from backend.utils.text import parse_sender, split_sentences, tokenize

log = get_logger("actions")

VERB_TYPES = {
    "submit": "Submission", "upload": "Submission", "send": "Submission", "share": "Submission", "attach": "Document",
    "register": "Registration", "enrol": "Registration", "enroll": "Registration", "apply": "Registration",
    "complete": "Registration", "fill": "Submission",
    "pay": "Payment",
    "attend": "Attendance", "report": "Attendance", "join": "Attendance", "meet": "Attendance", "visit": "Attendance",
    "prepare": "Preparation", "bring": "Preparation", "carry": "Preparation", "keep": "Preparation", "update": "Preparation",
    "practice": "Preparation", "present": "Preparation", "install": "Preparation",
    "reply": "Reply", "confirm": "Reply", "respond": "Reply", "rsvp": "Reply",
    "revise": "Review", "review": "Review", "verify": "Review", "check": "Review", "correct": "Review", "sign": "Document",
    "return": "Submission", "change": "Other", "collect": "Document",
}
VERBS = "|".join(sorted(VERB_TYPES, key=len, reverse=True))
PERSON = r"(you|students?|all students|participants|candidates|teams?|each team|residents|members|volunteers|interns?|everyone|applicants)"
MODAL = re.compile(rf"\b(must|should|need to|needs to|have to|has to|are required to|is required to|are requested to|"
                   rf"are expected to|kindly|please|are encouraged to|may|can)\s+(?:also\s+)?({VERBS})\b", re.I)
IMPERATIVE = re.compile(rf"^(?:please\s+|kindly\s+)?(?:also\s+)?({VERBS})\b", re.I)
PASSIVE = re.compile(r"\b(?:the\s+)?([a-z][\w\s\-]{2,60}?)\s+(?:must|should|has to|needs to)\s+be\s+(paid|submitted|returned|completed|filled|signed|uploaded)\b", re.I)
REVISION = re.compile(r"\b(?:your\s+)?([\w\s]{3,40}?)\s+requires?\s+(revision|corrections?|changes|resubmission)\b", re.I)
REQUEST = re.compile(rf"\b(?:can|could|would)\s+you\s+(?:please\s+)?({VERBS}|tell|let)\b", re.I)
LET_ME_KNOW = re.compile(r"\blet (me|us) know\b|\bare you (coming|free|available|able)\b", re.I)
SUGGESTION = re.compile(r"\b(may|can|encouraged|optional|interested|if you wish|recommended|feel free)\b", re.I)
CUT = re.compile(r"\s+(?:by|before|on or before|within|to avoid|so that|so|during|while|after|from|for verification|which|"
                 r"along with|to discuss|in order to|if|and be|this week|next week|today|tomorrow|tonight)\b|"
                 r"\s+(?:at|on|through)\s+(?:the\s+)?(?:official\s+)?(?:portal\s+at\s+)?(?:https?://|www\.)|\s+on\s+(?=\d)|"
                 r"https?://\S+|[,;:!?]|\.(?:\s|$)", re.I)
TRAILING = {"of", "the", "a", "an", "on", "for", "to", "and", "with", "at", "in", "or", "by", "from"}
FEE_ALONG = re.compile(r"along with the ([\w\s]{0,30}?fee)(\s+of\s+rs\.?\s?[\d,]+)?", re.I)
DOC_HEADER = re.compile(r"\bdocuments? (?:required|needed)\b|\brequired documents\b", re.I)
COMPLETION = re.compile(r"\b(we have received your|has been received|payment received|thank you for (submitting|registering|your payment)|"
                        r"successfully (submitted|registered|paid))\b", re.I)
EXCLUDED_START = re.compile(r"^(if|ignore|students who do not|failure|late|records without|incomplete|no )", re.I)
IMPLIED_EVENT_PREP = {"interview": "Prepare for {t}", "viva": "Prepare for {t}", "examination": "Prepare for {t}"}
DEADLINE_TO_ACTION = {"examination_form": "Submission", "assignment_submission": "Submission", "submission": "Submission",
                      "form_submission": "Submission", "fee_payment": "Payment", "registration": "Registration",
                      "application": "Registration", "confirmation": "Reply", "return": "Submission", "account_update": "Other",
                      "other": "Other"}
ACTION_TO_DEADLINE = {"Submission": {"assignment_submission", "submission", "form_submission", "examination_form", "return", "application"},
                      "Registration": {"registration", "application"}, "Payment": {"fee_payment"},
                      "Reply": {"confirmation"}, "Document": {"application", "submission", "registration"},
                      "Other": {"account_update"}, "Attendance": {"interview", "meeting", "examination", "viva", "workshop", "event"},
                      "Preparation": {"interview", "viva", "examination", "meeting", "workshop"}}


def _clean_phrase(verb: str, rest: str, sender_name: str) -> str:
    rest = CUT.split(rest, maxsplit=1)[0]
    rest = re.sub(r"\b(your|their|his|her|our)\s+", "", rest, flags=re.I)
    rest = re.sub(r"\bme\b", sender_name or "the sender", rest)
    words = rest.split()[:12]
    while words and words[-1].lower() in TRAILING:
        words.pop()
    phrase = f"{verb.capitalize()} {' '.join(words)}".strip()
    return re.sub(r"\s+", " ", phrase).rstrip(" .")


def _split_coordinated(rest: str) -> list[tuple[str, str]]:
    """'prepare X and report to Y' -> [('prepare','X'), ('report','to Y')]"""
    parts = re.split(rf"\s+and\s+(?:be ready to\s+)?(?=(?:{VERBS})\b)", rest, flags=re.I)
    out = []
    for p in parts:
        m = re.match(rf"({VERBS})\b\s*(.*)", p.strip(), re.I)
        if m:
            out.append((m.group(1).lower(), m.group(2)))
    return out


def _sentence_deadline(sentence: str, ref: datetime) -> tuple[Optional[datetime], str]:
    tzinfo = clock.tz()
    if re.search(r"\btonight\b", sentence, re.I):
        return datetime.combine(ref.astimezone(tzinfo).date(), time(23, 0), tzinfo), "'tonight' resolved from email date"
    mentions = [m for m in find_dates(sentence, ref, tzinfo)]
    for m in mentions:
        attach_time(sentence, m, tzinfo, taken_dates=mentions)
        if m.value is not None:
            v = m.value if m.has_time else datetime.combine(m.value.date(), time(23, 59), tzinfo)
            return v, ""
        if m.vague and re.search(r"this week|end of the week", m.text, re.I):
            local = ref.astimezone(tzinfo)
            sunday = local.date() + timedelta(days=6 - local.weekday())
            return datetime.combine(sunday, time(23, 59), tzinfo), "approximate: 'this week' taken as end of the week"
    return None, ""


def extract_tasks(ctx: EmailContext, deadlines: list[ExtractedDeadline]) -> list[ExtractedTask]:
    if ctx.security_label in ("Spam", "Phishing", "Promotional"):
        return []
    sender_name, _, _ = parse_sender(ctx.sender)
    topic = clean_subject(ctx.subject)
    tasks: list[ExtractedTask] = []
    sentences = split_sentences(ctx.body)

    def add(title: str, action_type: str, sentence: str, mandatory: bool, conf: float, reason: str,
            deadline: Optional[datetime] = None, note: str = "") -> None:
        if len(title.split()) < 2:
            title = f"{title} - {topic}"
        if deadline is None:
            deadline, note2 = _sentence_deadline(sentence, ctx.received_at)
            note = note or note2
        title = title[:1].upper() + title[1:]
        tasks.append(ExtractedTask(title=title[:200], description=sentence[:400], source_email_id=ctx.ref,
                                   deadline=deadline, action_type=action_type, mandatory=mandatory,
                                   reason=reason + (f" ({note})" if note else ""), confidence=conf, evidence=sentence))

    for i, sentence in enumerate(sentences):
        s = sentence.strip().lstrip("-•* ").strip()
        if EXCLUDED_START.match(s):
            continue
        suggestion = bool(SUGGESTION.search(s.split(",")[0])) and not re.search(r"\b(must|please|kindly)\b", s, re.I)
        found = False
        m = IMPERATIVE.match(s)
        if m:
            for verb, rest in _split_coordinated(s[m.start(1):]):
                add(_clean_phrase(verb, rest, sender_name), VERB_TYPES[verb], sentence, True, 0.85,
                    "Direct instruction in the email")
            found = True
        if not found:
            for mm in MODAL.finditer(s):
                prefix = s[:mm.start()].strip()
                modal = mm.group(1).lower()
                if prefix and not re.search(rf"\b{PERSON}\b", prefix, re.I) and modal not in ("please", "kindly"):
                    continue  # obligation is about a thing ("each answer must ..."), not the reader
                optional = modal in ("may", "can", "are encouraged to") or suggestion
                for verb, rest in _split_coordinated(s[mm.start(2):]):
                    add(_clean_phrase(verb, rest, sender_name), VERB_TYPES[verb], sentence, not optional,
                        0.7 if optional else 0.9, "Optional suggestion" if optional else "Required action addressed to you")
                found = True
                break
        if not found:
            pm = PASSIVE.search(s)
            if pm:
                verb = {"paid": "pay", "submitted": "submit", "returned": "return", "completed": "complete",
                        "filled": "fill", "signed": "sign", "uploaded": "upload"}[pm.group(2).lower()]
                obj = re.split(r"\bthat\b", pm.group(1).strip(), flags=re.I)[-1].strip()
                obj = re.sub(r"^(the\s+)", "", obj, flags=re.I)
                add(_clean_phrase(verb, obj, sender_name), VERB_TYPES[verb], sentence, True, 0.85, "Required by the email")
                found = True
        rm = REVISION.search(s)
        if rm and not found:
            add(f"Revise {rm.group(1).strip()}", "Review", sentence, True, 0.88, "Revision requested by the sender")
            found = True
        qm = REQUEST.search(s)
        if qm and not found:
            verb = qm.group(1).lower()
            rest = s[qm.end():]
            title = _clean_phrase(verb, rest, sender_name) if verb in VERB_TYPES else f"Reply to {sender_name or 'sender'}"
            add(title, VERB_TYPES.get(verb, "Reply"), sentence, True, 0.8, "Direct request from the sender")
            found = True
        if LET_ME_KNOW.search(s) and not found and not any(t.action_type == "Reply" for t in tasks):
            add(f"Reply to {sender_name or 'sender'}: {topic}", "Reply", sentence, True, 0.8, "The sender asked for your answer")
            found = True
        fm = FEE_ALONG.search(s)
        if fm:
            add(f"Pay {fm.group(1).strip()}{(fm.group(2) or '').rstrip('.')}", "Payment", sentence, True, 0.85,
                "Fee payment required with the submission")
        if re.search(r"\battendance is (mandatory|compulsory)\b", s, re.I):
            add(f"Attend {topic}", "Attendance", sentence, True, 0.85, "Attendance is mandatory",
                deadline=next((d.deadline for d in deadlines if d.kind == "event" and d.deadline), None))
        if DOC_HEADER.search(s):
            docs = []
            for nxt in sentences[i + 1:i + 10]:
                if re.match(r"^\s*(?:[-•*]|\d+[.)])\s*", nxt):
                    docs.append(re.sub(r"^\s*(?:[-•*]|\d+[.)])\s*", "", nxt).strip())
                elif docs:
                    break
            if docs:
                dl = next((d.deadline for d in deadlines if d.kind == "deadline" and d.deadline), None)
                add(f"Collect documents: {', '.join(docs[:6])}"[:200], "Document", sentence + " " + "; ".join(docs),
                    True, 0.85, "Documents listed as required", deadline=dl)

    # implied work from events and deadlines
    for d in deadlines:
        if d.change_type == "cancelled":
            continue
        tmpl = IMPLIED_EVENT_PREP.get(d.deadline_type)
        if d.kind == "event" and tmpl and d.deadline is not None:
            base = d.title if d.deadline_type != "interview" else _interview_title(topic or d.title)
            base = re.sub(r"^(Interview|Viva|Examination):\s*|\b(postponed|extended|revised|rescheduled|cancelled)\b", "", base).strip()
            add(tmpl.format(t=base), "Preparation", d.evidence, True, 0.65,
                f"Implied by an upcoming {d.deadline_type}", deadline=d.deadline)
        if d.kind == "deadline" and d.deadline is not None:
            atype = DEADLINE_TO_ACTION.get(d.deadline_type, "Other")
            if not any(t.action_type == atype or d.evidence in t.evidence or
                       (t.deadline and t.deadline.date() == d.deadline.date()) for t in tasks):
                add(d.title, atype, d.evidence, True, 0.7, "Deadline in the email requires action", deadline=d.deadline)

    # attach deadlines from extracted items when the task sentence had none
    for t in tasks:
        if t.deadline is None:
            match = [d for d in deadlines if d.deadline and d.deadline_type in ACTION_TO_DEADLINE.get(t.action_type, set())]
            if match:
                t.deadline = min(m.deadline for m in match)
    return _dedupe_local(tasks)


def _content(title: str) -> set[str]:
    return set(tokenize(title)) - {"submit", "prepare", "complete", "the", "for", "date", "dates"}


def _interview_title(topic: str) -> str:
    parts = [p.strip() for p in re.split(r"\s+[-–]\s+", topic) if p.strip()]
    with_iv = [p for p in parts if re.search(r"interview", p, re.I) and not re.fullmatch(r"interview schedule", p, re.I)]
    if with_iv:
        return with_iv[-1]
    others = [p for p in parts if not re.search(r"interview|schedule|shortlisted", p, re.I)]
    return f"{others[-1]} interview" if others else topic


def _dedupe_local(tasks: list[ExtractedTask]) -> list[ExtractedTask]:
    out: list[ExtractedTask] = []
    for t in tasks:
        dup = next((o for o in out if o.action_type == t.action_type and
                    len(_content(o.title) & _content(t.title)) / max(1, min(len(_content(o.title)), len(_content(t.title)))) >= 0.6), None)
        if dup is None:
            out.append(t)
        elif t.confidence > dup.confidence and len(t.title) <= len(dup.title):
            out[out.index(dup)] = t
    return out


# ---------------------------------------------------------------- storage

def store_tasks(repo: Repository, email: Email, tasks: list[ExtractedTask], stored_deadlines: list[Deadline],
                email_priority: str) -> list[Task]:
    now = clock.now()
    topic = topic_tokens(clean_subject(email.subject))
    stored: list[Task] = []
    pending = repo.list_tasks(statuses=["Pending"])
    for t in tasks:
        tokens = _content(t.title) | topic
        key_tokens = sorted(_content(t.title))[:8]
        key = f"{t.action_type}:{'-'.join(key_tokens)}:{'-'.join(sorted(topic)[:5])}"
        dl = _match_deadline(t, stored_deadlines)
        deadline = dl.deadline if dl and dl.deadline else t.deadline
        existing = repo.get_task_by_key(key) or _linked_by_deadline(repo, pending, t, dl, email) \
            or _find_duplicate(pending, t, tokens, email)
        if existing:
            if email.id not in (existing.source_email_ids or []):
                existing.source_email_ids = list(existing.source_email_ids or []) + [email.id]
                if deadline and (existing.deadline is None or email.received_at >= repo.get_email(existing.email_id).received_at):
                    conflict = bool(dl and dl.needs_verification and "Conflicting" in (dl.verification_reason or ""))
                    if existing.deadline and existing.deadline != deadline:
                        if conflict:
                            deadline = min(existing.deadline, deadline)
                            existing.reason = (existing.reason + " | emails give conflicting dates; showing the earlier one - please verify")[:1000]
                        else:
                            existing.reason = (existing.reason + f" | deadline updated to {clock.fmt(deadline)} by '{email.subject}'")[:1000]
                    existing.deadline = deadline
                    existing.deadline_id = dl.id if dl else existing.deadline_id
                    existing.priority = deadline_priority(deadline, "deadline", email_priority, now)
            stored.append(existing)
            continue
        prio = deadline_priority(deadline, "deadline", email_priority, now) if deadline else \
            ("High" if email_priority == "Critical" else email_priority or "Medium")
        if (not t.mandatory or email_priority in ("Medium", "Low")) and prio == "Critical":
            prio = "High"
        if email_priority == "Low":
            prio = "Low"
        task = Task(email_id=email.id, deadline_id=dl.id if dl else None, title=t.title, description=t.description,
                    action_type=t.action_type, mandatory=t.mandatory, deadline=deadline, priority=prio, reason=t.reason,
                    confidence=t.confidence, evidence=t.evidence, source_email_ids=[email.id], dedupe_key=key)
        repo.add_task(task)
        pending.append(task)
        stored.append(task)
    _apply_completion_and_cancellation(repo, email, stored_deadlines)
    return stored


def _match_deadline(t: ExtractedTask, deadlines: list[Deadline]) -> Optional[Deadline]:
    types = ACTION_TO_DEADLINE.get(t.action_type, set())
    cands = [d for d in deadlines if d.deadline_type in types and d.status not in ("Cancelled",)]
    if t.deadline:
        same = [d for d in cands if d.deadline and d.deadline.date() == t.deadline.date()]
        if same:
            return same[0]
        return None
    return cands[0] if len(cands) == 1 else None


def _linked_by_deadline(repo: Repository, pending: list[Task], t: ExtractedTask, dl: Optional[Deadline],
                        email: Email) -> Optional[Task]:
    """Same work if its deadline was revised by (or conflicts with) this email's deadline."""
    if dl is None:
        return None
    related = {dl.supersedes_id} if dl.supersedes_id else set()
    for ch in repo.changes_for_deadline(dl.id):
        related |= {ch.old_deadline_id, ch.new_deadline_id}
    related.discard(dl.id)
    related.discard(None)
    for p in pending:
        if p.deadline_id in related and p.action_type == t.action_type and p.email_id != email.id:
            return p
    return None


def _find_duplicate(pending: list[Task], t: ExtractedTask, tokens: set[str], email: Email) -> Optional[Task]:
    """Best-matching pending task of the same type from another email (the same work announced twice)."""
    best, best_score = None, 0.0
    for p in pending:
        if p.action_type != t.action_type or p.email_id == email.id:
            continue
        p_tokens = _content(p.title) | (set(p.dedupe_key.split(":")[-1].split("-")) - {""})
        inter = tokens & p_tokens
        score = len(inter) / max(1, len(tokens | p_tokens))  # Jaccard similarity
        if score > best_score and len(inter) >= 2:
            best, best_score = p, score
    return best if best_score >= 0.5 else None


def _apply_completion_and_cancellation(repo: Repository, email: Email, stored_deadlines: list[Deadline]) -> None:
    # completion evidence closes matching pending tasks (e.g. "We have received your examination fee payment")
    for sentence in split_sentences(email.body):
        if not COMPLETION.search(sentence):
            continue
        generic = {"received", "payment", "we", "have", "fee", "fees", "pay", "paid", "rs", "semester", "form"}
        tokens = set(tokenize(sentence)) - generic
        for task in repo.list_tasks(statuses=["Pending"]):
            if task.email_id == email.id:
                continue
            ttoks = set(tokenize(task.title)) - generic - {"submit", "register"}
            is_payment = task.action_type == "Payment" and re.search(r"\bpaid|payment\b", sentence, re.I)
            if (is_payment or task.action_type in ("Submission", "Registration")) and len(ttoks & tokens) >= 2 \
                    and len(ttoks & tokens) / max(1, len(ttoks)) >= 0.5:
                task.status = "Completed"
                task.completed_evidence = f"'{sentence}' (email: {email.subject})"
                log.info("Task %s marked completed from evidence in email %s", task.id, email.id)
    # cancelled events dismiss their tasks
    for d in stored_deadlines:
        if d.change_type == "cancelled" and d.supersedes_id:
            for task in repo.list_tasks(statuses=["Pending"]):
                old = repo.get_deadline(d.supersedes_id)
                if task.deadline_id == d.supersedes_id or (old and task.email_id == old.email_id):
                    task.status = "Dismissed"
                    task.completed_evidence = f"Event cancelled per email '{email.subject}'"
