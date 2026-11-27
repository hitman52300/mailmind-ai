"""Module P: email response drafting. Drafts only - MailMind never sends automatically."""
from __future__ import annotations

import re
from typing import Optional

from backend.database.models import Email
from backend.database.repository import Repository
from backend.llm.client import LLMUnavailable, get_llm, wrap_untrusted
from backend.services.summarization import summarize_text
from backend.utils import clock
from backend.utils.text import parse_sender

INTENTS = {
    "professional": "a professional reply acknowledging the email",
    "accept": "an acceptance / confirmation",
    "clarify": "a polite request for clarification",
    "follow_up": "a polite follow-up",
    "decline": "a polite rejection / decline",
    "summary": "a summary of the email before replying",
}


def _greeting(sender: str) -> str:
    name, addr, _ = parse_sender(sender)
    name = re.sub(r"\s*<.*?>", "", name or "").strip()
    if not name or re.search(r"office|cell|section|department|team|committee|unit|services|hr\b", name, re.I):
        return "Dear Sir/Madam,"
    first = name.split()[0]
    if first.lower().rstrip(".") in ("prof", "dr", "mr", "ms", "mrs"):
        return f"Dear {name},"
    return f"Hi {first},"


def _template(email: Email, intent: str, user_name: str, tasks: list[str], deadline_txt: str, instructions: str) -> str:
    subj_topic = re.sub(r"^(re|fwd|revised|reminder)\s*:\s*", "", email.subject, flags=re.I)
    g = _greeting(email.sender)
    sign = f"\n\nBest regards,\n{user_name}"
    extra = f"\n\n{instructions.strip()}" if instructions.strip() else ""
    if intent == "accept":
        body = (f"Thank you for your email regarding \"{subj_topic}\". I am writing to confirm my acceptance/participation."
                + (f" I have noted the date: {deadline_txt}." if deadline_txt else "")
                + (f" I will also take care of the following: {'; '.join(tasks[:3])}." if tasks else ""))
    elif intent == "clarify":
        body = (f"Thank you for your email regarding \"{subj_topic}\". Could you please clarify the following?\n"
                + ("- The exact date and time\n" if not deadline_txt else f"- Please confirm that the date is {deadline_txt}\n")
                + "- Any documents or preparation required\n- Where I should submit or report")
    elif intent == "follow_up":
        body = (f"I am following up on your email \"{subj_topic}\" received on {clock.fmt(email.received_at, False)}. "
                "Could you please share an update at your convenience?")
    elif intent == "decline":
        body = (f"Thank you for your email regarding \"{subj_topic}\". After careful consideration, I will not be able to "
                "take this up at this time. I appreciate the opportunity and hope to stay in touch.")
    else:
        body = (f"Thank you for your email regarding \"{subj_topic}\". I have noted the details"
                + (f", including the date {deadline_txt}" if deadline_txt else "") + " and will act accordingly.")
    return f"{g}\n\n{body}{extra}{sign}"


def draft_reply(repo: Repository, email_id: int, intent: str = "professional", instructions: str = "",
                use_llm: bool = True) -> dict:
    email = repo.get_email(email_id)
    if email is None:
        raise ValueError("Email not found")
    if email.effective_security in ("Spam", "Phishing"):
        return {"email_id": email_id, "intent": intent, "draft": "", "warning":
                "This email was flagged as spam/phishing. MailMind recommends not replying.", "sent": False}
    intent = intent if intent in INTENTS else "professional"
    user = repo.user()
    user_name = re.sub(r"\s*\(demo\)", "", user.name or "", flags=re.I) or user.email.split("@")[0]
    summary = summarize_text(email.subject, email.body, 3)
    if intent == "summary":
        return {"email_id": email_id, "intent": intent, "draft": summary, "summary": summary, "generator": "extractive", "sent": False}
    tasks = [t.title for t in repo.tasks_for_email(email_id) if t.status == "Pending"]
    dls = [d for d in repo.deadlines_for_email(email_id) if d.deadline and d.status == "Pending"]
    deadline_txt = clock.fmt(dls[0].deadline) if dls else ""
    generator = "template"
    draft = None
    llm = get_llm()
    if use_llm and llm.available():
        try:
            draft = llm.chat(
                f"Write {INTENTS[intent]} to the email below on behalf of {user_name}. Keep it under 150 words, polite and "
                "specific. Do not invent facts, dates or commitments not present in the email or the user's instructions. "
                "Output only the email body.",
                wrap_untrusted(f"From: {email.sender}\nSubject: {email.subject}\n\n{email.body[:3000]}")
                + f"\n\nUser instructions (trusted): {instructions or 'none'}", max_tokens=350).strip()
            generator = f"llm:{llm.name}"
        except LLMUnavailable:
            draft = None
    if not draft:
        draft = _template(email, intent, user_name, tasks, deadline_txt, instructions)
    return {"email_id": email_id, "intent": intent, "subject": f"Re: {email.subject}", "to": email.sender,
            "draft": draft, "summary": summary, "generator": generator, "sent": False,
            "note": "Draft only. Review and edit it; MailMind never sends emails without your explicit action."}
