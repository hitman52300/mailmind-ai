from backend.services import classification, importance, security
from backend.utils import clock
from tests.conftest import by_mid


def test_category_accuracy_on_demo(repo, labels):
    emails = repo.list_emails(limit=5000)
    correct = sum(e.category == labels[e.gmail_message_id]["category"] for e in emails if e.gmail_message_id in labels)
    assert correct / len(labels) >= 0.85


def test_promotional_is_not_spam(repo):
    e = by_mid(repo, "demo-011")  # "URGENT: Black Friday" newsletter
    assert e.security_label == "Promotional" and e.category == "Promotional" and e.priority == "Low"


def test_spam_and_phishing_are_separated(repo):
    assert by_mid(repo, "demo-013").security_label == "Spam"
    for mid in ("demo-014", "demo-015", "demo-016", "demo-037"):
        assert by_mid(repo, mid).security_label == "Phishing", mid


def test_legitimate_email_with_password_wording_not_phishing(repo):
    e = by_mid(repo, "demo-017")
    assert e.security_label == "Legitimate"


def test_single_keyword_never_flags_phishing():
    r = security.detect("x", "Friend <friend@example.org>", "Hi", "I forgot my password for the library portal, lol.")
    assert r.label != "Phishing"


def test_ordinary_subject_important_email(repo):
    e = by_mid(repo, "demo-032")  # subject "Quick update" but viva moved
    assert e.priority in ("Critical", "High")


def test_every_email_has_explanations(repo):
    for e in repo.list_emails(limit=5000):
        assert e.classification_reason
        assert e.importance_reasons
        assert 0 <= e.importance_score <= 100


def test_user_preference_cannot_override_phishing(repo):
    e = by_mid(repo, "demo-037")
    sec = security.detect("1", e.sender, e.subject, e.body, e.links, e.attachments)
    imp = importance.score_email(sender=e.sender, subject=e.subject, body=e.body, category="Placement and Internship",
                                 security=sec, deadlines=[], tasks=[], now=clock.now(),
                                 important_senders=["placement.sitech.official@outlook.com"])
    assert imp.level == "Spam/Suspicious" and imp.priority == "Low"


def test_phishing_explanations_present(repo):
    e = by_mid(repo, "demo-014")
    joined = " ".join(e.security_reasons).lower()
    assert "free email" in joined and "link" in joined
