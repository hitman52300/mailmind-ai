"""MailMind agent: intent detection -> planning -> tool execution -> validation ->
additional retrieval if needed -> grounded final answer with evidence and actions.

Answers are composed from tool results (structured data and retrieved email
text), never from canned responses. Every factual line carries a citation to
the source email.
"""
from __future__ import annotations

import re
import uuid
from typing import Optional

from backend.agent.executor import execute_plan
from backend.agent.memory import ConversationMemory
from backend.agent.planner import infer_categories, make_plan
from backend.agent.tools import QuestionArgs, ToolContext, retrieve_email_context
from backend.database.repository import Repository
from backend.rag.answer_generator import NO_ANSWER
from backend.rag.hybrid_retriever import HybridRetriever, norm_tokens
from backend.schemas.agent_schema import AgentResponse, Citation, SuggestedAction, ToolResult
from backend.utils import clock
from backend.utils.text import truncate

HELP = ("I can answer questions about your emails with citations, list important and suspicious emails, show upcoming "
        "deadlines and what to do next, summarise your inbox, draft replies (never sent automatically) and prepare "
        "calendar events for your confirmation. Try: \"What should I do first?\" or \"When is the DBMS assignment due?\"")
GENERIC_Q = {"when", "what", "is", "my", "next", "due", "deadline", "date", "the", "examination", "submission",
             "assignment", "registration", "interview", "payment", "event", "meeting", "upcoming", "do", "have", "any",
             "i", "a", "for", "of", "there", "time", "schedule", "last", "changed", "follow", "up", "to"}


class _Cites:
    def __init__(self, repo: Repository):
        self.repo = repo
        self.items: list[Citation] = []
        self.index: dict[int, int] = {}

    def add(self, email_id: int, snippet: str = "") -> int:
        if email_id in self.index:
            return self.index[email_id]
        e = self.repo.get_email(email_id)
        if e is None:
            return 0
        self.items.append(Citation(email_id=e.id, subject=e.subject, sender=e.sender,
                                   received_at=clock.fmt(e.received_at), snippet=truncate(snippet or e.summary, 240)))
        self.index[email_id] = len(self.items)
        return self.index[email_id]

    def merge(self, cites: list[dict], answer: str) -> str:
        """Renumber [n] markers of a RAG answer into this citation list."""
        mapping = {}
        for i, c in enumerate(cites, 1):
            mapping[i] = self.add(c["email_id"], c.get("snippet", ""))
        return re.sub(r"\[(\d+)\]", lambda m: f"[{mapping.get(int(m.group(1)), m.group(1))}]", answer)


class MailMindAgent:
    def __init__(self, repo: Repository, session_id: Optional[str] = None):
        self.repo = repo
        self.session_id = session_id or uuid.uuid4().hex[:12]
        self.memory = ConversationMemory(repo, self.session_id)

    def run(self, question: str) -> AgentResponse:
        question = (question or "").strip()[:1000]
        if not question:
            return AgentResponse(question="", intent="empty", answer="Please type a question about your emails.")
        effective = self.memory.contextualize(question)
        ctx = ToolContext(repo=self.repo, retriever=HybridRetriever(self.repo), history=self.memory.history())
        plan = make_plan(effective)
        results = execute_plan(plan, ctx, effective, self.session_id)
        cites = _Cites(self.repo)
        composer = getattr(self, f"_compose_{plan.intent}", self._compose_question)
        answer, actions, evidence = composer(effective, results, cites, ctx)
        # validation / additional retrieval: if structured tools produced nothing useful, fall back to RAG
        if not answer or answer == NO_ANSWER and plan.intent != "question":
            rag = self._rag(ctx, effective)
            if rag.ok:
                answer = cites.merge(rag.data["citations"], rag.data["answer"])
                evidence = rag.data["evidence"]
                results.append(rag)
        failed = [r for r in results if not r.ok]
        if failed and not answer:
            answer = "I could not complete that request: " + "; ".join(r.error or "error" for r in failed)
        elif failed and plan.intent in ("draft_reply", "calendar", "update_task"):
            answer += "\n\nNote: " + "; ".join(r.error or "error" for r in failed)
        generator = next((r.data.get("generator") for r in results if r.ok and isinstance(r.data, dict)
                          and r.data.get("generator")), "structured")
        resp = AgentResponse(question=question, intent=plan.intent, answer=answer, citations=cites.items, evidence=evidence[:8],
                             tool_trace=results, actions=actions, grounded=True, generator=generator)
        self.memory.save(question, answer, {"intent": plan.intent, "tools": [r.tool for r in results],
                                             "citations": [c.email_id for c in cites.items]})
        return resp

    # ----------------------------------------------------------- helpers
    def _rag(self, ctx: ToolContext, q: str) -> ToolResult:
        cats = infer_categories(q)
        try:
            data = retrieve_email_context(ctx, QuestionArgs(question=q, filters={"categories": cats}))
            return ToolResult(tool="retrieve_email_context", arguments={"question": q}, ok=True, data=data)
        except Exception as exc:
            return ToolResult(tool="retrieve_email_context", ok=False, error=str(exc))

    @staticmethod
    def _data(results: list[ToolResult], tool: str) -> Optional[dict]:
        return next((r.data for r in results if r.tool == tool and r.ok), None)

    def _line_for_deadline(self, d: dict, cites: _Cites) -> str:
        n = cites.add(d["email_id"], d["evidence"])
        verb = "due" if d["kind"] == "deadline" else "on"
        txt = f"- {d['title']}: {verb} {d['date']} ({d['when']}) [{n}]"
        if d.get("needs_verification"):
            txt += f" - needs verification: {d['verification_reason']}"
        if d.get("change_type") and d["change_type"] != "conflict":
            dl = self.repo.get_deadline(d["id"])
            if dl and dl.supersedes_id:
                old = self.repo.get_deadline(dl.supersedes_id)
                if old:
                    m = cites.add(old.email_id, old.evidence)
                    txt += f" - {d['change_type']}; previously {clock.fmt(old.deadline)} [{m}]"
        return txt

    # ----------------------------------------------------------- composers
    def _compose_help(self, q, results, cites, ctx):
        return HELP, [], []

    def _compose_question(self, q, results, cites, ctx):
        rag = self._data(results, "retrieve_email_context")
        if not rag:
            return "", [], []
        return cites.merge(rag["citations"], rag["answer"]), [], rag["evidence"]

    def _compose_find_email(self, q, results, cites, ctx):
        found = (self._data(results, "search_emails") or {}).get("results", [])
        if not found:
            return NO_ANSWER, [], []
        lines = ["These emails match best:"]
        for r in found[:4]:
            n = cites.add(r["id"], r["matched_text"])
            lines.append(f"- \"{r['subject']}\" from {r['sender']} ({r['received_at']}) [{n}]")
        top = found[0]
        lines.append(f"\nBest match: \"{top['subject']}\" - {truncate(top['matched_text'], 220)} [{cites.add(top['id'])}]")
        return "\n".join(lines), [SuggestedAction(type="open_email", label="Open email", payload={"email_id": top["id"]})], \
            [top["matched_text"]]

    def _compose_deadline_query(self, q, results, cites, ctx):
        data = self._data(results, "get_upcoming_deadlines") or {}
        items = data.get("deadlines", [])
        generic = set(norm_tokens(" ".join(GENERIC_Q)))
        qtok = set(norm_tokens(ConversationMemory.focus(q))) - generic or set(norm_tokens(q)) - generic
        if qtok:
            scored = []
            for d in items:
                ttok = set(norm_tokens(f"{d['title']} {d['source_subject']} {d['evidence']}"))
                scored.append((len(qtok & ttok), d))
            best = max((s for s, _ in scored), default=0)
            if best > 0:
                items = [d for s, d in scored if s == best]
        if re.search(r"\bnext deadline\b", q, re.I) and not data.get("types"):
            items = [d for d in items if d["kind"] == "deadline" and not d["needs_verification"]] or items
        if not items:
            rag = self._data(results, "retrieve_email_context")
            return (cites.merge(rag["citations"], rag["answer"]) if rag else NO_ANSWER), [], rag["evidence"] if rag else []
        first = items[0]
        lines = [f"Next: {first['title']} - {'due' if first['kind'] == 'deadline' else 'on'} {first['date']} ({first['when']})."]
        lines += [self._line_for_deadline(d, cites) for d in items[:4]]
        actions = [SuggestedAction(type="add_to_calendar", label=f"Add '{truncate(first['title'], 40)}' to Google Calendar",
                                   payload={"deadline_id": first["id"]})]
        return "\n".join(lines), actions, [d["evidence"] for d in items[:4]]

    def _compose_weekly_tasks(self, q, results, cites, ctx):
        dls = (self._data(results, "get_upcoming_deadlines") or {}).get("deadlines", [])
        ranked = (self._data(results, "rank_tasks_by_priority") or {}).get("ranked", [])
        days = (self._data(results, "get_upcoming_deadlines") or {}).get("days", 7)
        horizon = clock.now().timestamp() + days * 86400
        seen_titles, lines = set(), []
        chosen = [r for r in ranked if r["deadline"] and _ts(r["deadline"]) <= horizon]
        chosen.sort(key=lambda r: r["deadline"])
        for r in chosen:
            key = re.sub(r"\W+", " ", r["title"].lower()).strip()
            if key in seen_titles:
                continue
            seen_titles.add(key)
            n = cites.add(r["email_id"])
            lines.append(f"- {r['title']} - {r['deadline_human']} [{r['bucket']}] [{n}]")
        events = [d for d in dls if d["kind"] == "event"]
        ev_lines = [self._line_for_deadline(d, cites) for d in events[:6]]
        unclear = [r for r in ranked if r["bucket"] == "Needs clarification"][:4]
        out = [f"You have {len(lines)} dated tasks in the next {days} days, sorted by deadline:"] + (lines or ["- None found."])
        if ev_lines:
            out += ["", "Events to attend or prepare for:"] + ev_lines
        if unclear:
            out += ["", "Also requiring action (no exact date - needs clarification):"]
            out += [f"- {r['title']} [{cites.add(r['email_id'])}]" for r in unclear]
        return "\n".join(out), [], []

    def _compose_next_actions(self, q, results, cites, ctx):
        data = self._data(results, "get_next_best_actions") or {}
        groups = data.get("groups", {})
        out = [data.get("recommendation", ""), ""]
        for bucket in ("Do now", "Complete today", "Complete this week", "Can wait", "Needs clarification"):
            items = groups.get(bucket, [])
            if not items:
                continue
            out.append(f"{bucket.upper()} ({len(items)})")
            limit = 6 if bucket != "Can wait" else 4
            for r in items[:limit]:
                n = cites.add(r["email_id"])
                extra = f" - {r['needs_clarification_reason']}" if bucket == "Needs clarification" else ""
                out.append(f"- {r['title']} - {r['deadline_human']}; urgency {r['urgency_label']}; score {r['score']} [{n}]\n"
                           f"  Why: {r['why']}. Next step: {r['suggested_next_step']}{extra}")
            if len(items) > limit:
                out.append(f"  ...and {len(items) - limit} more")
            out.append("")
        out.append("These rankings are recommendations from a weighted score (urgency 30%, importance 25%, deadline "
                   "proximity 20%, consequence 15%, action requirement 10%), not decisions.")
        actions = []
        top = next((i for b in ("Do now", "Complete today") for i in groups.get(b, [])), None)
        if top and top.get("task_id"):
            actions.append(SuggestedAction(type="complete_task", label=f"Mark '{truncate(top['title'], 40)}' done",
                                           payload={"task_id": top["task_id"]}))
        return "\n".join(out).strip(), actions, []

    def _compose_unanswered(self, q, results, cites, ctx):
        emails = (self._data(results, "detect_unanswered_emails") or {}).get("emails", [])
        if not emails:
            return "No important emails are waiting for your reply.", [], []
        lines = [f"{len(emails)} emails are waiting for your response:"]
        for e in emails:
            lines.append(f"- \"{e['subject']}\" from {e['sender']} ({e['received_at']}, {e['priority']}) [{cites.add(e['id'])}]")
        actions = [SuggestedAction(type="draft_reply", label=f"Draft reply: {truncate(e['subject'], 40)}",
                                   payload={"email_id": e["id"]}) for e in emails[:3]]
        return "\n".join(lines), actions, []

    def _compose_security(self, q, results, cites, ctx):
        ph = (self._data(results, "detect_phishing") or {}).get("phishing", [])
        sp = (self._data(results, "detect_spam") or {}).get("spam", [])
        lines = []
        if ph:
            lines.append(f"{len(ph)} phishing/suspicious emails detected:")
            for e in ph:
                lines.append(f"- \"{e['subject']}\" from {e['sender']} - {e['risk_level']} risk "
                             f"(probability {e['spam_probability']:.2f}) [{cites.add(e['id'])}]")
                lines += [f"    - {r}" for r in e["reasons"][:3]]
            lines.append(f"Recommended: {ph[0]['recommended_action']}")
        if sp:
            lines.append(f"\n{len(sp)} spam emails: " + "; ".join(f"\"{e['subject']}\" [{cites.add(e['id'])}]" for e in sp))
        if not lines:
            lines.append("No phishing or spam indicators were detected.")
        lines.append("\nAutomated checks can miss threats; this is not a guarantee that other emails are safe. "
                     "MailMind never deletes emails or opens links/attachments.")
        return "\n".join(lines), [], []

    _compose_spam = _compose_security

    def _compose_important(self, q, results, cites, ctx):
        emails = (self._data(results, "get_important_emails") or {}).get("emails", [])
        if not emails:
            return "No important emails found for that filter.", [], []
        lines = [f"{len(emails)} important emails (read the Critical ones first):"]
        for e in emails[:10]:
            why = "; ".join(r for r in e["reasons"][1:3])
            lines.append(f"- [{e['priority']}] \"{e['subject']}\" - {e['sender']} ({e['received_at']}) [{cites.add(e['id'])}]"
                         + (f"\n  Why: {why}" if why else ""))
        return "\n".join(lines), [], []

    def _compose_opportunities(self, q, results, cites, ctx):
        emails = (self._data(results, "get_important_emails") or {}).get("emails", [])
        if not emails:
            return self._compose_question(q, results, cites, ctx)
        lines = ["Placement and internship emails in your inbox:"]
        for e in emails:
            dls = [d for d in self.repo.deadlines_for_email(e["id"]) if d.status == "Pending" and d.deadline]
            due = f"; next date: {dls[0].title} - {clock.fmt(dls[0].deadline)}" if dls else ""
            lines.append(f"- {e['sender'].split('<')[0].strip()}: \"{e['subject']}\" [{e['priority']}]{due} [{cites.add(e['id'])}]")
        rag = self._data(results, "retrieve_email_context")
        ev = rag["evidence"] if rag else []
        if rag and re.search(r"eligib|requirement|criteria|document", q, re.I):
            lines += ["", cites.merge(rag["citations"], rag["answer"])]
        return "\n".join(lines), [], ev

    def _compose_summary(self, q, results, cites, ctx):
        d = self._data(results, "summarize_emails")
        if not d:
            return "", [], []
        if not d["emails"]:
            return f"No emails were received in that period ({d['title']}).", [], []
        lines = [f"{d['title']}: {d['total']} emails."]
        pr = d["by_priority"]
        lines.append("By priority: " + ", ".join(f"{k}: {v}" for k, v in pr.items() if k))
        sec = d["by_security"]
        if sec.get("Spam") or sec.get("Phishing") or sec.get("Promotional"):
            lines.append(f"Promotional: {sec.get('Promotional', 0)}, spam: {sec.get('Spam', 0)}, phishing: {sec.get('Phishing', 0)}")
        for e in sorted(d["emails"], key=lambda e: {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}.get(e["priority"], 4)):
            if e["security"] in ("Spam", "Phishing"):
                continue
            lines.append(f"- [{e['priority']}] {e['subject']}: {e['summary']} [{cites.add(e['id'])}]")
        return "\n".join(lines), [], []

    def _compose_briefing(self, q, results, cites, ctx):
        d = self._data(results, "generate_daily_briefing") or self._data(results, "generate_weekly_summary")
        if not d:
            return "", [], []
        for item in d.get("top_priorities", []):
            cites.add(item["email_id"])
        return d["text"], [], []

    _compose_weekly_summary = _compose_briefing

    def _compose_deadline_changes(self, q, results, cites, ctx):
        changes = (self._data(results, "detect_deadline_changes") or {}).get("changes", [])
        if not changes:
            return self._compose_question(q, results, cites, ctx)
        lines = ["Yes. These deadlines/events changed (the latest notice is treated as the verified one):"]
        for c in changes:
            old, new = c["old"], c["new"]
            a = cites.add(old["email_id"], old["evidence"]) if old else 0
            b = cites.add(new["email_id"], new["evidence"]) if new else 0
            if c["change_type"] == "conflict":
                lines.append(f"- Conflict: {old['title']} says {c['old_value']} [{a}] but a later email says {c['new_value']} [{b}]."
                             " Please verify with the sender.")
            elif c["change_type"] == "cancelled":
                lines.append(f"- {old['title']} ({c['old_value']}) was CANCELLED [{a}] -> [{b}]")
            else:
                lines.append(f"- {old['title']}: {c['old_value']} [{a}] -> {c['change_type']} to {c['new_value']} [{b}]")
        return "\n".join(lines), [], []

    def _compose_draft_reply(self, q, results, cites, ctx):
        d = self._data(results, "draft_email_reply")
        if not d:
            return "", [], []
        n = cites.add(d["email_id"])
        if d.get("warning"):
            return f"{d['warning']} [{n}]", [], []
        text = (f"Here is a draft reply to \"{self.repo.get_email(d['email_id']).subject}\" [{n}]. It has NOT been sent - "
                f"review and edit it in the Email Assistant before sending it yourself.\n\nTo: {d['to']}\nSubject: {d['subject']}\n\n{d['draft']}")
        return text, [SuggestedAction(type="draft_reply", label="Open draft editor", payload={"email_id": d["email_id"],
                                                                                              "draft": d["draft"]})], []

    def _compose_calendar(self, q, results, cites, ctx):
        prev = self._data(results, "create_calendar_event")
        if not prev:
            return "", [], []
        if prev.get("duplicate"):
            return prev["message"], [], []
        n = cites.add(prev["source_email"]["id"])
        warn = ("\nWarnings: " + "; ".join(prev["warnings"])) if prev["warnings"] else ""
        text = (f"I prepared this calendar event. Nothing has been created yet - please confirm:\n"
                f"- Title: {prev['title']}\n- Starts: {prev['start']} ({prev['timezone']})\n- Ends: {prev['end']}\n"
                f"- Source email: \"{prev['source_email']['subject']}\" ({prev['source_email']['received_at']}) [{n}]{warn}")
        if not prev["calendar_available"]:
            text += "\nGoogle Calendar is not connected, so confirming will keep it in your MailMind task dashboard and offer an .ics file."
        return text, [SuggestedAction(type="add_to_calendar", label="Review and confirm event",
                                      payload={"deadline_id": prev["deadline_id"]})], []

    def _compose_update_task(self, q, results, cites, ctx):
        d = self._data(results, "update_task_status")
        if not d:
            return ("I couldn't tell which task you mean, so nothing was changed. Please use the task's title, "
                    "or update it from the Tasks page."), [], []
        if d["current_status"] == d["proposed_status"]:
            return f"Task \"{d['title']}\" is already {d['current_status']}.", [], []
        return (f"Do you want to mark \"{d['title']}\" as {d['proposed_status']}? Nothing has been changed yet; "
                "confirm below."), [SuggestedAction(type="update_task", label=f"Mark as {d['proposed_status']}",
                                                     payload={"task_id": d["task_id"], "status": d["proposed_status"]})], []

    def _compose_sync(self, q, results, cites, ctx):
        d = self._data(results, "synchronize_inbox")
        if not d:
            return "", [], []
        return (f"Inbox synchronised: {d['fetched']} fetched, {d['stored']} new, {d['skipped_existing']} already processed, "
                f"{d['duplicates']} duplicates, {d['failed']} failed."), [], []


def _ts(iso: str) -> float:
    from datetime import datetime
    return datetime.fromisoformat(iso).timestamp()
