"""Public pages needed for Google OAuth verification: reachable without sign-in, plain HTML,
and carrying the Limited Use disclosure Google checks for."""
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from config import get_settings

LIMITED_USE = "will adhere to the <a href=\"https://developers.google.com/terms/api-services-user-data-policy\">" \
              "Google API Services User Data Policy</a>, including the Limited Use requirements"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.mark.parametrize("path", ["/about", "/privacy", "/terms"])
def test_public_pages_need_no_login_and_link_to_each_other(client, path):
    r = client.get(path)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    for link in ('href="/about"', 'href="/privacy"', 'href="/terms"'):
        assert link in r.text
    assert "<script" not in r.text  # readable by Google's crawler without JavaScript


@pytest.mark.parametrize("path", ["/about", "/privacy"])
def test_limited_use_disclosure(client, path):
    assert LIMITED_USE in " ".join(client.get(path).text.split())


def test_privacy_lists_scopes_and_promises(client):
    t = client.get("/privacy").text
    assert "https://www.googleapis.com/auth/gmail.readonly" in t
    assert "train generalised or non-personalised" in t
    assert "Delete my account" in t
    assert "myaccount.google.com/connections" in t


def test_privacy_reflects_ai_provider_and_contact(client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "llm_provider", "openai")
    monkeypatch.setattr(s, "support_email", "help@example.org")
    t = client.get("/privacy").text
    assert "OpenAI API" in t and "api.openai.com" in t
    assert 'mailto:help@example.org' in t
    monkeypatch.setattr(s, "llm_provider", "none")
    assert "not sent to any third-party AI service" in client.get("/privacy").text


def test_calendar_scope_listed_only_when_enabled(client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "enable_calendar_write", False)
    assert "calendar.events" not in client.get("/privacy").text.split("<table>")[1].split("</table>")[0]
    monkeypatch.setattr(s, "enable_calendar_write", True)
    assert "https://www.googleapis.com/auth/calendar.events" in client.get("/privacy").text
