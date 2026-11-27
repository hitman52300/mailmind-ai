"""Intent detection and task planning.

The rule-based planner maps the user's request to an intent and an ordered list
of tool calls with structured arguments. If the rules only recognise a generic
question and an LLM is available, the LLM may propose a plan; that plan is
validated against the tool registry (unknown tools / invalid arguments are
rejected) before anything runs.
"""
from __future__ import annotations

import json
import re
from typing import Optional

from pydantic import ValidationError

from backend.agent.tools import TOOLS
from backend.llm.client import LLMResponseError, LLMUnavailable, get_llm
from backend.schemas.agent_schema import Plan, ToolCall

CATEGORY_WORDS = [
    (r"\b(placement|internship|intern|compan(y|ies)|recruit|job|offer|interview|campus drive)\b", "Placement and Internship"),
    (r"\b(exam|examination|viva|hall ticket|timetable)\b", "Examination"),
    (r"\b(assignment|lab record|homework)\b", "Assignment"),
    (r"\b(workshop|seminar|event|hackathon|fest|lecture|talk|meeting)\b", "Meetings and Events"),
    (r"\b(fee|fees|hostel|library|scholarship|payment)\b", "Administrative"),
]
TYPE_WORDS = [
    (r"\bassignment|lab record|submission\b", ["assignment_submission", "submission"]),
    (r"\bexam(ination)? form\b", ["examination_form"]),
    (r"\bexam|examination|viva\b", ["examination", "viva"]),
    (r"\binterview\b", ["interview"]),
    (r"\bfee|payment\b", ["fee_payment"]),
    (r"\bregist", ["registration"]),
    (r"\bworkshop\b", ["workshop"]),
    (r"\bmeeting\b", ["meeting"]),
    (r"\bapplication|apply\b", ["application"]),
]


def infer_days(q: str, default: int = 30) -> int:
    ql = q.lower()
    m = re.search(r"next (\d+) days|in (\d+) days|within (\d+) days", ql)
    if m:
        return int(next(g for g in m.groups() if g))
    if "today" in ql:
        return 1
    if "tomorrow" in ql:
        return 2
    if re.search(r"this week|next 7|7 days|weekly", ql):
        return 7
    if re.search(r"next week", ql):
        return 14
    if re.search(r"this month|next month|30 days", ql):
        return 30
    return default


def infer_categories(q: str) -> Optional[list[str]]:
    cats = [c for pat, c in CATEGORY_WORDS if re.search(pat, q, re.I)]
    return cats[:1] or None


def infer_types(q: str) -> Optional[list[str]]:
    for pat, types in TYPE_WORDS:
        if re.search(pat, q, re.I):
            return types
    return None


def infer_range(q: str) -> str:
    ql = q.lower()
    if "yesterday" in ql:
        return "yesterday"
    if "today" in ql or "this morning" in ql:
        return "today"
    if "this week" in ql:
        return "this_week"
    if re.search(r"last (7 days|week)|past week", ql):
        return "last_7_days"
    if re.search(r"month|30 days", ql):
        return "last_30_days"
    return "all"


def _strip_command(q: str) -> str:
    return re.sub(r"^(please\s+)?(can you\s+)?(draft|write|prepare|compose)\s+(a\s+|an\s+)?(professional\s+|polite\s+)?"
                  r"(reply|response|email)\s+(to|for)\s+(the\s+)?|add\s+(the\s+)?|\s*to (my )?(google )?calendar|"
                  r"^(mark|set)\s+(the\s+)?|\s+as\s+(done|completed?|finished|dismissed)\b", "", q, flags=re.I).strip() or q


def plan_rules(question: str) -> Plan:
    q = question.strip()
    if " (follow-up to: " in q:
        # intent comes from the earlier request unless the new words carry their own intent
        own = plan_rules(q.split(" (follow-up to: ")[0])
        if own.intent not in ("question", "help"):
            return own
        prev = q.split(" (follow-up to: ", 1)[1].rstrip(")")
        base = plan_rules(prev)
        for step in base.steps:
            for key in ("question", "query"):
                if key in step.arguments:
                    step.arguments[key] = q
        if base.intent == "deadline_query":
            base.steps[0].arguments["types"] = infer_types(q.split(" (follow-up to: ")[0]) or infer_types(prev)
        return base
    ql = q.lower()
    cats = infer_categories(q)
    S = ToolCall

    if re.fullmatch(r"(hi|hello|hey|help|what can you do\??)[.! ]*", ql):
        return Plan(intent="help", steps=[], confidence=0.9)
    if re.search(r"\b(sync|refresh|fetch new|check (my )?(inbox|mail) for new)\b", ql):
        return Plan(intent="sync", steps=[S(tool="synchronize_inbox", reason="user asked to refresh the inbox")], confidence=0.9)
    if re.search(r"\b(draft|write|compose)\b.*\b(reply|response|email)\b|\breply to\b", ql):
        target = _strip_command(q)
        return Plan(intent="draft_reply", confidence=0.85, steps=[
            S(tool="search_emails", arguments={"query": target, "k": 3}, reason="find the email to reply to"),
            S(tool="draft_email_reply", arguments={"email_id": "$top_email", "instructions": q}, reason="draft (not send) a reply")])
    if re.search(r"\b(add|put|save)\b.*\bcalendar\b", ql):
        return Plan(intent="calendar", confidence=0.85, steps=[
            S(tool="get_upcoming_deadlines", arguments={"days": 120}, reason="find the deadline"),
            S(tool="create_calendar_event", arguments={"deadline_id": "$best_deadline"}, reason="prepare event for confirmation")])
    if re.search(r"\b(mark|set)\b.*\b(done|complete|completed|finished|dismiss)", ql):
        status = "Dismissed" if "dismiss" in ql else "Completed"
        return Plan(intent="update_task", confidence=0.85, steps=[
            S(tool="get_pending_actions", reason="find the task"),
            S(tool="update_task_status", arguments={"task_id": "$best_task", "status": status}, reason="update status as asked")])
    if re.search(r"\b(phishing|suspicious|scam|fraud|security|threat|safe)\b", ql):
        return Plan(intent="security", confidence=0.9, steps=[
            S(tool="detect_phishing", reason="list phishing/suspicious emails"),
            S(tool="detect_spam", reason="list spam")])
    if re.search(r"\bspam\b", ql):
        return Plan(intent="spam", confidence=0.9, steps=[S(tool="detect_spam"), S(tool="detect_phishing")])
    if re.search(r"\bweekly (summary|report)\b|\bsummar\w+ (of )?(my |the )?week\b", ql):
        return Plan(intent="weekly_summary", confidence=0.9, steps=[S(tool="generate_weekly_summary")])
    if re.search(r"\bbriefing\b|good morning|morning (update|summary)|\bevening (update|summary|briefing)\b", ql):
        kind = "evening" if "evening" in ql else "morning"
        return Plan(intent="briefing", confidence=0.9, steps=[S(tool="generate_daily_briefing", arguments={"kind": kind})])
    if re.search(r"\b(what should i do|do (right )?now|do first|most urgent|urgent (work|tasks?)|postpone|can wait|"
                 r"what (work|tasks?) should i|am i missing|missing any|next best|prioriti[sz]e|top priorit)", ql):
        return Plan(intent="next_actions", confidence=0.9, steps=[
            S(tool="get_next_best_actions", reason="rank pending work"),
            S(tool="detect_unanswered_emails", reason="include emails waiting for a reply")])
    if re.search(r"\b(need|needs|requir\w*|waiting for)\b.*\b(response|reply|respond)\b|\bunanswered\b|\bshould i reply\b|"
                 r"\bemails? (that )?need (my )?(response|reply)", ql):
        return Plan(intent="unanswered", confidence=0.9, steps=[S(tool="detect_unanswered_emails")])
    if re.search(r"\b(did|has|have|any)\b.*\b(deadline|date|exam|schedule)s?\b.*\b(chang|postpon|extend|revis|updat|cancel|moved)|"
                 r"\b(chang|postpon|extend|revis|updat|cancel)\w*\b.*\b(deadline|notice|exam)|recently updated", ql):
        return Plan(intent="deadline_changes", confidence=0.85, steps=[
            S(tool="detect_deadline_changes", reason="list changes with old and new values"),
            S(tool="retrieve_email_context", arguments={"question": q}, reason="ground the answer in the notices")])
    if re.search(r"\b(complete|finish|do|need to|have to)\b.*\b(this week|today|tomorrow)\b|"
                 r"\b(important things|what.*(this week|today)).*\b(complete|do|finish)\b|requir\w* action (this|next) week", ql):
        days = infer_days(q, 7)
        return Plan(intent="weekly_tasks", confidence=0.9, steps=[
            S(tool="get_upcoming_deadlines", arguments={"days": days}, reason="deadlines in the period"),
            S(tool="search_important_emails", arguments={"priority": "High"}, reason="important emails"),
            S(tool="get_pending_actions", reason="tasks without dates"),
            S(tool="rank_tasks_by_priority", reason="sort and de-duplicate")])
    if re.search(r"\b(deadlines?|due|last date|when is|when are|when do|when does|when will|next exam|next examination|next assignment|"
                 r"next interview|schedule[d]? for|by when)\b", ql):
        return Plan(intent="deadline_query", confidence=0.85, steps=[
            S(tool="get_upcoming_deadlines", arguments={"days": infer_days(q, 60), "types": infer_types(q)},
              reason="structured deadlines"),
            S(tool="retrieve_email_context", arguments={"question": q, "filters": {"categories": cats}},
              reason="evidence from the source emails")])
    if re.search(r"\b(summar\w+|what happened|overview|recap)\b", ql):
        return Plan(intent="summary", confidence=0.85, steps=[
            S(tool="summarize_emails", arguments={
                "date_range": infer_range(q),
                "category": cats[0] if cats and re.search(r"placement|internship|exam|assignment", ql) else None})])
    if re.search(r"\b(important|read first|priority|critical)\b.*\b(emails?|mails?|notices?|messages?)\b|\bwhich emails\b.*\bimportant\b", ql):
        return Plan(intent="important", confidence=0.85, steps=[
            S(tool="get_important_emails", arguments={"filters": {"categories": cats, "days": None}})])
    if re.search(r"\bwhich (companies|organi[sz]ations)\b|\b(list|which|what) .*opportunit", ql):
        return Plan(intent="opportunities", confidence=0.8, steps=[
            S(tool="get_important_emails", arguments={"filters": {"categories": ["Placement and Internship"],
                                                                  "priorities": ["Critical", "High", "Medium"]}}),
            S(tool="retrieve_email_context", arguments={"question": q, "filters": {"categories": ["Placement and Internship"]}})])
    if re.search(r"^(find|show|locate|search|open)\b.*\b(email|mail|message)\b", ql):
        return Plan(intent="find_email", confidence=0.8, steps=[
            S(tool="search_emails", arguments={"query": q, "k": 5}),
            S(tool="retrieve_email_context", arguments={"question": q})])
    return Plan(intent="question", confidence=0.6, steps=[
        S(tool="retrieve_email_context", arguments={"question": q, "filters": {"categories": cats}},
          reason="answer from retrieved emails")])


def plan_llm(question: str) -> Optional[Plan]:
    llm = get_llm()
    if not llm.available():
        return None
    catalog = "\n".join(f"- {t.name}({', '.join(t.args_model.model_fields)}): {t.description}" for t in TOOLS.values())
    try:
        raw = llm.chat("You plan tool calls for an email assistant. Choose 1-4 tools from the catalog.\n" + catalog +
                       '\nReturn JSON: {"intent": str, "steps": [{"tool": str, "arguments": object, "reason": str}]}',
                       f"User request: {question}", json_mode=True, max_tokens=400)
        data = json.loads(raw)
        plan = Plan(intent=data.get("intent", "question"), steps=[ToolCall(**s) for s in data.get("steps", [])][:4],
                    confidence=0.6, planner=f"llm:{llm.name}")
    except (LLMUnavailable, LLMResponseError, json.JSONDecodeError, ValidationError, TypeError, AttributeError):
        return None
    for step in plan.steps:
        tool = TOOLS.get(step.tool)
        if tool is None or tool.side_effect:
            return None  # unknown or side-effecting tools are never accepted from the LLM planner
        try:
            tool.args_model.model_validate(step.arguments)
        except ValidationError:
            return None
    return plan if plan.steps else None


def make_plan(question: str) -> Plan:
    plan = plan_rules(question)
    if plan.intent == "question":
        llm_plan = plan_llm(question)
        if llm_plan:
            if not any(s.tool == "retrieve_email_context" for s in llm_plan.steps):
                llm_plan.steps.append(ToolCall(tool="retrieve_email_context", arguments={"question": question}))
            return llm_plan
    return plan
