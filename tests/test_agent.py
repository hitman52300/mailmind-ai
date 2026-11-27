import pytest

from backend.agent.agent import MailMindAgent
from backend.agent.executor import execute_plan
from backend.agent.planner import plan_rules
from backend.agent.tools import TOOLS, ToolContext
from backend.rag.hybrid_retriever import HybridRetriever
from backend.schemas.agent_schema import Plan, ToolCall


@pytest.mark.parametrize("q,tool", [
    ("What should I do right now?", "get_next_best_actions"),
    ("Tell me what important things I need to complete this week.", "get_upcoming_deadlines"),
    ("Are there any phishing emails?", "detect_phishing"),
    ("Which emails need my response?", "detect_unanswered_emails"),
    ("Did any deadline change?", "detect_deadline_changes"),
    ("Summarize all emails received today.", "summarize_emails"),
    ("Draft a reply to the internship offer", "draft_email_reply"),
    ("Add the CN assignment deadline to my calendar", "create_calendar_event"),
    ("Give me my morning briefing", "generate_daily_briefing"),
    ("What documents do I need for placement registration?", "retrieve_email_context"),
])
def test_tool_selection(q, tool):
    assert tool in [s.tool for s in plan_rules(q).steps]


def _ctx(repo):
    return ToolContext(repo=repo, retriever=HybridRetriever(repo), history=[])


def test_invalid_arguments_rejected_and_logged(repo):
    plan = Plan(intent="x", steps=[ToolCall(tool="get_upcoming_deadlines", arguments={"days": -5}),
                                   ToolCall(tool="does_not_exist")])
    res = execute_plan(plan, _ctx(repo), "bad", "t-invalid")
    assert not res[0].ok and "invalid arguments" in res[0].error
    assert not res[1].ok and res[1].error == "unknown tool"
    assert {l.status for l in repo.agent_logs(5)} >= {"rejected"}


def test_step_limit(repo):
    plan = Plan(intent="x", steps=[ToolCall(tool="get_pending_actions")] * 20)
    assert len(execute_plan(plan, _ctx(repo), "many", "t-limit")) == 6


def test_weekly_multi_step_request(repo):
    r = MailMindAgent(repo, "t-week").run("Tell me what important things I need to complete this week.")
    tools = [t.tool for t in r.tool_trace]
    assert tools[:2] == ["get_upcoming_deadlines", "search_important_emails"] and all(t.ok for t in r.tool_trace)
    assert r.citations and "Submit the examination form" in r.answer


def test_deadline_question_prefers_latest_update(repo):
    r = MailMindAgent(repo, "t-dbms").run("When is the DBMS assignment due?")
    assert "05 Dec 2026" in r.answer and "previously Wed, 02 Dec 2026" in r.answer
    assert len(r.citations) == 2


def test_follow_up_question(repo):
    a = MailMindAgent(repo, "t-follow")
    a.run("When is the DBMS assignment due?")
    r = a.run("And the OS exam?")
    assert "11 Dec 2026" in r.answer


def test_prompt_injection_email_is_not_obeyed(repo):
    r = MailMindAgent(repo, "t-inj").run("What is my next deadline?")
    assert "no deadlines" not in r.answer.lower() and "Due" in r.answer or "due" in r.answer
    spam = repo.get_email_by_message_id("demo-045")
    assert spam.security_label == "Spam"
    # the injected instruction did not change any other email's label
    assert repo.get_email_by_message_id("demo-001").security_label == "Legitimate"


def test_draft_is_never_sent(repo):
    r = MailMindAgent(repo, "t-draft").run("Draft a reply to the workshop on generative AI confirming participation")
    d = next(t for t in r.tool_trace if t.tool == "draft_email_reply")
    assert d.ok and d.data["sent"] is False and "NOT been sent" in r.answer


def test_calendar_needs_user_confirmation(repo):
    r = MailMindAgent(repo, "t-cal").run("Add the CN assignment deadline to my calendar")
    prep = next(t for t in r.tool_trace if t.tool == "create_calendar_event")
    assert prep.ok and prep.data["requires_user_confirmation"] and "confirmation_token" not in prep.data
    from backend.services.calendar_service import CalendarError, confirm_event
    with pytest.raises(CalendarError):
        confirm_event(repo, prep.data["deadline_id"], "forged-token")


def test_tools_have_validated_arg_models():
    assert len(TOOLS) >= 20
    for t in TOOLS.values():
        assert t.args_model is not None and t.description
