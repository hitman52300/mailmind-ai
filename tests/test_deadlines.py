from datetime import datetime
from zoneinfo import ZoneInfo

from backend.services.date_parser import attach_time, find_dates
from backend.services.deadline_extraction import EmailContext, extract_deadlines, extract_llm
from tests.conftest import by_mid

TZ = ZoneInfo("Asia/Kolkata")
WED = datetime(2026, 11, 25, 9, 0, tzinfo=TZ)


def _one(text, ref=WED):
    ds = find_dates(text, ref, TZ)
    for d in ds:
        attach_time(text, d, TZ, taken_dates=ds)
    return ds


def test_absolute_date_with_time():
    d = _one("on or before 30 November 2026, 5:00 PM")[0]
    assert d.value.isoformat() == "2026-11-30T17:00:00+05:30"


def test_relative_dates():
    assert _one("register by next Monday")[0].value.date().isoformat() == "2026-11-30"
    assert _one("return within three days")[0].value.date().isoformat() == "2026-11-28"
    assert _one("meeting tomorrow at 3:00 PM")[0].value.isoformat() == "2026-11-26T15:00:00+05:30"


def test_ambiguous_and_vague_dates_flagged():
    assert _one("submit on 04/12")[0].ambiguous
    v = _one("will be held next week")[0]
    assert v.vague and v.value is None


def test_no_false_dates_from_numbers():
    assert _one("CGPA of 6.5 and 60% in 10th and 12th mark sheets") == []


def test_multiple_deadlines_in_one_email(repo):
    e = by_mid(repo, "demo-021")
    assert len([d for d in repo.deadlines_for_email(e.id) if d.kind == "event"]) == 4


def test_event_vs_deadline_distinguished(repo):
    kinds = {d.deadline_type: d.kind for d in repo.deadlines_for_email(by_mid(repo, "demo-007").id)}
    assert kinds["confirmation"] == "deadline" and kinds["workshop"] == "event"


def test_extension_supersedes_without_overwriting(repo):
    old = repo.deadlines_for_email(by_mid(repo, "demo-002").id)[0]
    new = repo.deadlines_for_email(by_mid(repo, "demo-003").id)[0]
    assert old.status == "Superseded" and old.deadline.astimezone(TZ).day == 2  # original date preserved
    assert new.supersedes_id == old.id and new.change_type == "extended" and new.deadline.astimezone(TZ).day == 5
    assert any(c.change_type == "extended" for c in repo.changes_for_deadline(old.id))


def test_cancellation_detected(repo):
    old = repo.deadlines_for_email(by_mid(repo, "demo-028").id)[0]
    assert old.status == "Cancelled"


def test_conflicting_deadlines_flagged(repo):
    a = repo.deadlines_for_email(by_mid(repo, "demo-030").id)[0]
    b = repo.deadlines_for_email(by_mid(repo, "demo-047").id)[0]
    assert a.needs_verification and b.needs_verification and "Conflicting" in b.verification_reason


def test_no_deadlines_from_spam_or_promotions(repo):
    for mid in ("demo-011", "demo-013", "demo-014", "demo-045"):
        assert repo.deadlines_for_email(by_mid(repo, mid).id) == []


def test_never_invents_deadline():
    ctx = EmailContext("x", "Hello", "Thanks for the update. See you around.", "a@b.com", WED)
    assert extract_deadlines(ctx, use_llm=False) == []


def test_evidence_is_from_email(repo):
    for d in repo.list_deadlines():
        assert d.evidence and d.evidence[:40] in d.email.body.replace("\n", " ") or d.evidence[:40] in d.email.body


def test_llm_hallucination_rejected(monkeypatch):
    from backend.schemas.deadline_schema import LLMDeadlineItem, LLMDeadlineOutput
    from backend.services import deadline_extraction as de

    class FakeLLM:
        name = "fake"
        def available(self): return True
        def structured(self, *a, **k):
            return LLMDeadlineOutput(items=[
                LLMDeadlineItem(title="Invented", deadline="2026-12-24T10:00:00+05:30", confidence=0.99,
                                evidence="Submit the thesis by 24 December."),  # not in the email
                LLMDeadlineItem(title="Wrong date", deadline="2026-12-09T10:00:00+05:30", confidence=0.9,
                                evidence="Submit the report by 8 December 2026."),
            ])
    monkeypatch.setattr(de, "get_llm", lambda: FakeLLM())
    ctx = EmailContext("x", "Report", "Please submit the report by 8 December 2026.", "a@b.com", WED)
    items = extract_llm(ctx)
    assert all(i.title != "Invented" for i in items)
    wrong = [i for i in items if i.title == "Wrong date"]
    assert wrong and wrong[0].needs_verification  # date not confirmed by the evidence


def test_tasks_without_deadline_detected(repo):
    titles = [t.title.lower() for t in repo.tasks_for_email(by_mid(repo, "demo-009").id)]
    assert any("revise" in t for t in titles)


def test_completion_evidence_closes_task(repo):
    fee = [t for t in repo.tasks_for_email(by_mid(repo, "demo-001").id) if t.action_type == "Payment"][0]
    assert fee.status == "Completed" and "received" in fee.completed_evidence.lower()


def test_duplicate_tasks_merged(repo):
    t = [t for t in repo.tasks_for_email(by_mid(repo, "demo-003").id) if t.action_type == "Submission"][0]
    assert len(t.source_email_ids) == 2 and t.deadline.astimezone(TZ).day == 5


def test_suggestions_are_optional(repo):
    t = repo.tasks_for_email(by_mid(repo, "demo-034").id)
    assert t and not t[0].mandatory
