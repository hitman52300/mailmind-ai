from datetime import datetime, timezone

from backend.schemas.email_schema import RawEmail
from backend.services.email_ingestion import demo_raw_emails, ingest, normalize_raw, store_raw
from backend.utils.text import html_to_text, strip_signature


def test_demo_dataset_is_large_and_labelled():
    raws = demo_raw_emails()
    assert len(raws) >= 40
    assert all(r.is_demo for r in raws)


def test_demo_ingestion_processed_everything(repo):
    emails = repo.list_emails(limit=5000)
    assert len(emails) >= 40
    assert all(e.processing_status == "processed" for e in emails), [e.processing_error for e in emails if e.processing_error]
    assert all(e.received_at.tzinfo is not None for e in emails)


def test_labels_never_reach_the_pipeline(repo):
    for e in repo.list_emails(limit=5):
        assert "labels" not in e.body and "ground truth" not in e.body.lower()


def test_html_to_text_handles_malformed_html():
    text, links = html_to_text("<div><p>Hello <b>world<p>unclosed <a href='https://x.org/a'>link</a><script>alert(1)</script>")
    assert "Hello" in text and "world" in text and "alert" not in text
    assert links[0].url == "https://x.org/a"


def test_empty_body_gets_placeholder():
    raw = RawEmail(message_id="empty-1", subject="(no body)", sender="a@b.com", received_at=datetime.now(timezone.utc))
    body, _ = normalize_raw(raw)
    assert body


def test_signature_and_quoted_reply_removed():
    assert strip_signature("Hi\nPlease submit.\n--\nJohn\nPhone 123") == "Hi\nPlease submit."
    assert "old" not in strip_signature("New text\nOn Mon, X wrote:\n> old")


def test_duplicate_and_existing_detection(repo):
    raw = demo_raw_emails()[0]
    _, status = store_raw(repo, raw)
    assert status == "existing"  # same Gmail message id -> never processed twice
    copy = raw.model_copy(update={"message_id": "forwarded-copy-1"})
    email, status = store_raw(repo, copy)
    assert status == "duplicate" and email.is_duplicate_of is not None


def test_incremental_ingest_skips_known(repo):
    stats = ingest(repo, demo_raw_emails()[:5])
    assert stats.skipped_existing == 5 and stats.stored == 0


def test_processing_failure_is_isolated(repo, monkeypatch):
    from backend.services import email_ingestion
    def boom(*a, **k):
        raise RuntimeError("simulated classifier crash")
    monkeypatch.setattr(email_ingestion.classification, "classify", boom)
    raw = RawEmail(message_id="fail-1", subject="Test", sender="x@y.com", body_text="hello", received_at=datetime.now(timezone.utc))
    stats = ingest(repo, [raw])
    assert stats.failed == 1 and "simulated" in stats.errors[0]
    assert repo.get_email_by_message_id("fail-1").processing_status == "failed"
