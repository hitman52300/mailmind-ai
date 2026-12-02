"""Production-readiness tests: config validation, API hardening, sessions, OAuth state, logging, migrations."""
import json
import logging
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from config import Settings


@pytest.fixture(scope="module")
def client():
    from backend.main import app
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def token(client, demo_user):
    return client.post("/api/auth/demo").json()["session_token"]


# ------------------------------------------------------------------ config
GOOD_KEY = "Wj_4wfv8PjrRaJ5NruaXQw9KJ3c5FTtBpqLfDr7mprs="


def _prod(**kw):
    base = dict(environment="production", token_encryption_key=GOOD_KEY, secret_key="x" * 40,
                database_url="postgresql://u:p@db/mailmind", mode="live",
                google_redirect_uri="https://api.example.com/api/auth/google/callback",
                ui_base_url="https://app.example.com", cors_origins="https://app.example.com")
    base.update(kw)
    return Settings(_env_file=None, **base)


def test_production_config_ok():
    assert _prod().production_problems() == []
    _prod().validate_for_production()


@pytest.mark.parametrize("override, fragment", [
    ({"token_encryption_key": None}, "TOKEN_ENCRYPTION_KEY"),
    ({"token_encryption_key": "not-a-key"}, "not a valid Fernet"),
    ({"secret_key": "short"}, "SECRET_KEY"),
    ({"google_redirect_uri": "http://api.example.com/cb"}, "https://"),
    ({"frontend_url": "http://app.example.com"}, "FRONTEND_URL"),
    ({"database_url": "sqlite:///x.db"}, "SQLite"),
    ({"cors_origins": "*"}, "explicit origins"),
])
def test_production_config_rejects_unsafe(override, fragment):
    problems = _prod(**override).production_problems()
    assert any(fragment in p for p in problems), problems
    with pytest.raises(RuntimeError):
        _prod(**override).validate_for_production()


def test_development_config_never_raises():
    Settings(_env_file=None, environment="development").validate_for_production()


def test_cors_includes_frontend_and_dev_origin():
    s = Settings(_env_file=None, frontend_url="https://ui.example.com/")
    assert "https://ui.example.com" in s.cors_origin_list
    assert "http://localhost:5173" in s.cors_origin_list


# ------------------------------------------------------------------ API hardening
def test_health_ready_and_headers(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Cache-Control"] == "no-store"
    assert len(r.headers["X-Request-ID"]) >= 8
    assert client.get("/api/ready").json() == {"status": "ready", "database": "ok"}


def test_request_id_is_echoed_and_sanitised(client):
    assert client.get("/api/health", headers={"X-Request-ID": "abc-123"}).headers["X-Request-ID"] == "abc-123"
    assert client.get("/api/health", headers={"X-Request-ID": "a\"b<c>"}).headers["X-Request-ID"] == "abc"


def test_public_config(client):
    body = client.get("/api/auth/config").json()
    assert body["demo_enabled"] is True and "google_configured" in body


@pytest.mark.parametrize("bad", ["garbage", "abc.def", "bm90anNvbg==.0000", ""])
def test_malformed_tokens_are_401_not_500(client, bad):
    assert client.get("/api/auth/status", headers={"X-Session-Token": bad}).status_code == 401


def test_logout_revokes_all_tokens_of_that_user_only(client):
    from backend.api.deps import issue_token
    from backend.database.connection import session_scope
    from backend.database.repository import get_or_create_user
    with session_scope() as s:
        uid = get_or_create_user(s, "logout-test@example.com", "L", mode="live").id
    t1, t2 = issue_token(uid), issue_token(uid)
    other = client.post("/api/auth/demo").json()["session_token"]
    assert client.get("/api/auth/status", headers={"X-Session-Token": t1}).status_code == 200
    assert client.post("/api/auth/logout", headers={"X-Session-Token": t1}).json() == {"logged_out": True}
    for t in (t1, t2):
        r = client.get("/api/auth/status", headers={"X-Session-Token": t})
        assert r.status_code == 401 and "revoked" in r.json()["detail"]
    assert client.get("/api/auth/status", headers={"X-Session-Token": other}).status_code == 200
    assert client.get("/api/auth/status", headers={"X-Session-Token": issue_token(uid)}).status_code == 200


def test_each_demo_login_is_a_private_account(client):
    a = client.post("/api/auth/demo").json()
    b = client.post("/api/auth/demo").json()
    assert a["user_id"] != b["user_id"]
    ha, hb = {"X-Session-Token": a["session_token"]}, {"X-Session-Token": b["session_token"]}
    assert client.delete("/api/auth/account?confirm=true", headers=ha).status_code == 200
    assert client.get("/api/auth/status", headers=ha).status_code == 401
    assert client.get("/api/emails/dashboard", headers=hb).json()["stats"]["total_processed"] == 47


def test_expired_demo_accounts_are_cleaned_up(client):
    from datetime import timedelta
    from backend.services.app_service import MailMindService
    from backend.database.connection import session_scope
    from backend.database.models import User
    uid = client.post("/api/auth/demo").json()["user_id"]
    with session_scope() as s:  # pretend this visitor came by two days ago
        s.get(User, uid).created_at = datetime.now(timezone.utc) - timedelta(days=2)
    assert MailMindService.cleanup_demo_users() >= 1
    with session_scope() as s:
        assert s.get(User, uid) is None


def test_ics_escapes_cr_and_folds_long_lines():
    from types import SimpleNamespace
    from backend.services.calendar_service import to_ics
    d = SimpleNamespace(id=1, deadline=datetime(2026, 12, 1, 10, tzinfo=timezone.utc),
                        title="Notice\rX-INJECT:1 " + "Very long examination notice title " * 5, description="d")
    ics = to_ics(d, SimpleNamespace(subject="s"))
    assert "\r\nX-INJECT" not in ics
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))
    unfolded = ics.replace("\r\n ", "")
    assert "Very long examination notice title " * 5 in unfolded.replace("\\n", "")


def test_assistant_asks_before_changing_a_task(client):
    h = {"X-Session-Token": client.post("/api/auth/demo").json()["session_token"]}
    task = next(t for t in client.get("/api/tasks?status=Pending", headers=h).json() if len(t["title"].split()) >= 3)
    r = client.post("/api/assistant/ask", headers=h, json={"question": f"mark {task['title']} as done"}).json()
    assert client.get("/api/tasks", headers=h).json()  # nothing crashed
    still = next(t for t in client.get("/api/tasks", headers=h).json() if t["id"] == task["id"])
    assert still["status"] == "Pending"
    acts = [a for a in r.get("actions", []) if a["type"] == "update_task"]
    if acts:  # confident match: a confirm button is offered, not an automatic change
        assert acts[0]["payload"] == {"task_id": task["id"], "status": "Completed"}


def test_new_endpoints(client):
    h = {"X-Session-Token": client.post("/api/auth/demo").json()["session_token"]}
    page1 = client.get("/api/emails?limit=5", headers=h).json()
    page2 = client.get("/api/emails?limit=5&offset=5", headers=h).json()
    assert len(page1) == 5 and len(page2) == 5 and not {e["id"] for e in page1} & {e["id"] for e in page2}
    eid = page1[0]["id"]
    assert client.patch(f"/api/emails/{eid}", json={"is_read": True}, headers=h).json()["is_read"] is True
    assert client.patch(f"/api/emails/{eid}", json={"is_read": False}, headers=h).json()["is_read"] is False
    assert client.patch("/api/emails/999999", json={"is_read": True}, headers=h).status_code == 404
    assert isinstance(client.get("/api/emails/senders", headers=h).json(), list)
    assert all(d["deadline"] for d in client.get("/api/calendar", headers=h).json())
    assert "preferences" in client.get("/api/settings", headers=h).json()
    r = client.patch("/api/settings", json={"briefing_frequency": "weekly"}, headers=h)
    assert r.json()["preferences"]["briefing_frequency"] == "weekly"
    assert client.patch("/api/settings", json={"timezone": "Mars/Base"}, headers=h).status_code == 400
    client.patch("/api/settings", json={"briefing_frequency": "daily"}, headers=h)
    client.post("/api/assistant/ask", json={"question": "Any exams?", "session_id": "t-hist"}, headers=h)
    assert client.get("/api/assistant/history?session_id=t-hist", headers=h).json()[0]["role"] == "user"


def test_rate_limiter():
    from backend.utils.rate_limit import RateLimiter
    rl = RateLimiter(3)
    assert [rl.allow("a") for _ in range(4)] == [True, True, True, False]
    assert rl.allow("b")
    assert all(RateLimiter(0).allow("x") for _ in range(100))


def test_spa_is_served_with_fallback(tmp_path, monkeypatch):
    from config import get_settings
    from backend import main
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>spa</html>")
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    monkeypatch.setattr(get_settings(), "web_dist_dir", tmp_path)
    app = main.create_app()
    with TestClient(app) as c:
        assert c.get("/").text == "<html>spa</html>"
        assert "script-src 'self'" in c.get("/").headers["Content-Security-Policy"]
        assert c.get("/dashboard/deep/link").text == "<html>spa</html>"
        for page in ("/about", "/privacy", "/terms"):  # legal pages win over the SPA fallback
            assert c.get(page).text != "<html>spa</html>"
        asset = c.get("/assets/app.js")
        assert asset.text == "console.log(1)" and "immutable" in asset.headers["Cache-Control"]
        assert c.get("/api/does-not-exist").status_code == 404
        assert "spa" in c.get("/../../etc/passwd").text  # traversal falls back to index, never leaks files


# ------------------------------------------------------------------ OAuth state
def test_oauth_state_is_single_use_and_expires(monkeypatch):
    from backend.database.connection import session_scope
    from backend.database.models import OAuthState
    from backend.services import gmail_service

    with session_scope() as s:
        s.add(OAuthState(state="old", redirect_uri="https://x/", created_at=datetime.now(timezone.utc) - timedelta(hours=2)))
        s.add(OAuthState(state="fresh", redirect_uri="https://x/"))
    with pytest.raises(gmail_service.GmailAuthError, match="expired"):
        gmail_service.finish_web_flow("old", "code")
    with pytest.raises(gmail_service.GmailAuthError, match="expired"):
        gmail_service.finish_web_flow("unknown", "code")

    class FakeFlow:
        code_verifier = None
        credentials = "creds"

        def fetch_token(self, code):
            assert code == "the-code"

    monkeypatch.setattr(gmail_service, "_flow", lambda redirect_uri, state=None: FakeFlow())
    assert gmail_service.finish_web_flow("fresh", "the-code") == (None, "creds")
    with pytest.raises(gmail_service.GmailAuthError):  # replay is refused
        gmail_service.finish_web_flow("fresh", "the-code")


def test_allow_list(monkeypatch):
    from config import get_settings
    from backend.services import gmail_service
    monkeypatch.setattr(get_settings(), "allowed_emails", "me@uni.edu")
    assert gmail_service.email_allowed("ME@uni.edu")
    assert not gmail_service.email_allowed("someone@else.com")
    monkeypatch.setattr(get_settings(), "allowed_emails", "")
    assert gmail_service.email_allowed("anyone@x.com")


def test_callback_redirects_to_frontend(client, monkeypatch):
    from config import get_settings
    from backend.services import gmail_service
    monkeypatch.setattr(get_settings(), "frontend_url", "https://ui.example.com")
    from backend.api.auth import STATE_COOKIE, _state_hash
    monkeypatch.setattr(gmail_service, "complete_login", lambda state, code: 1)
    client.cookies.set(STATE_COOKIE, _state_hash("s"), path="/api/auth/google")
    r = client.get("/api/auth/google/callback?state=s&code=c", follow_redirects=False)
    client.cookies.clear()
    assert r.status_code == 303 and r.headers["location"].startswith("https://ui.example.com/#/auth/callback?token=")
    r = client.get("/api/auth/google/callback?state=s&error=access_denied", follow_redirects=False)
    assert "#/auth/callback?error=" in r.headers["location"]


def test_callback_rejects_state_from_another_browser(client, monkeypatch):
    """Login CSRF: a callback link started in the attacker's browser must not work in the victim's."""
    from config import get_settings
    from backend.api.auth import STATE_COOKIE, _state_hash
    from backend.services import gmail_service
    called = []
    monkeypatch.setattr(get_settings(), "frontend_url", "https://ui.example.com")
    monkeypatch.setattr(gmail_service, "complete_login", lambda state, code: called.append(1) or 1)
    client.cookies.clear()
    r = client.get("/api/auth/google/callback?state=attacker&code=c", follow_redirects=False)
    assert "error=" in r.headers["location"] and not called
    client.cookies.set(STATE_COOKIE, _state_hash("other"), path="/api/auth/google")
    r = client.get("/api/auth/google/callback?state=attacker&code=c", follow_redirects=False)
    client.cookies.clear()
    assert "error=" in r.headers["location"] and not called


def test_start_sets_httponly_state_cookie(client, monkeypatch):
    from backend.services import gmail_service
    monkeypatch.setattr(gmail_service, "start_web_flow",
                        lambda uid, redirect_uri=None: "https://accounts.google.com/o/oauth2/auth?state=abc&x=1")
    r = client.get("/api/auth/google/start", follow_redirects=False)
    assert r.status_code == 303
    cookie = r.headers["set-cookie"]
    assert "mm_oauth_state=" in cookie and "HttpOnly" in cookie and "samesite=lax" in cookie.lower()
    client.cookies.clear()


def test_rate_limit_is_per_user_not_per_proxy_ip(monkeypatch):
    from config import get_settings
    from backend import main
    monkeypatch.setattr(get_settings(), "rate_limit_per_minute", 3)
    app = main.create_app()
    with TestClient(app) as c:
        a = c.post("/api/auth/demo").json()["session_token"]
        b = c.post("/api/auth/demo").json()["session_token"]
        codes_a = [c.get("/api/auth/status", headers={"X-Session-Token": a}).status_code for _ in range(4)]
        assert codes_a[-1] == 429
        assert c.get("/api/auth/status", headers={"X-Session-Token": b}).status_code == 200


# ------------------------------------------------------------------ logging
def test_json_log_format_redacts_secrets():
    from backend.utils.logging_config import JsonFormatter, RedactingFilter, request_id_var
    rec = logging.LogRecord("mailmind.t", logging.INFO, __file__, 1, "token ya29.abcdefgh123 used", (), None)
    RedactingFilter().filter(rec)
    tok = request_id_var.set("rid-1")
    try:
        rec.request_id = request_id_var.get()
        data = json.loads(JsonFormatter().format(rec))
    finally:
        request_id_var.reset(tok)
    assert data["request_id"] == "rid-1" and "ya29" not in data["msg"] and data["level"] == "INFO"


# ------------------------------------------------------------------ migrations
def test_migrations_match_models(tmp_path):
    """The Alembic history must produce exactly the schema the ORM models describe."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from sqlalchemy import create_engine
    from backend.database.connection import migrate
    from backend.database.models import Base

    engine = create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    migrate(engine)
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": False}), Base.metadata)
    assert diff == []


def test_secret_key_derivation_without_explicit_secret(monkeypatch):
    from config import get_settings
    from backend.utils import crypto
    monkeypatch.setattr(get_settings(), "secret_key", None)
    k = crypto.secret_key()
    assert isinstance(k, bytes) and len(k) == 32 and k == crypto.secret_key()


def test_correct_returns_full_email_detail(client):
    h = {"X-Session-Token": client.post("/api/auth/demo").json()["session_token"]}
    eid = client.get("/api/emails?limit=1", headers=h).json()[0]["id"]
    body = client.post(f"/api/emails/{eid}/correct", json={"category": "Academic"}, headers=h).json()
    assert body["category"] == "Academic" or body["user_category_override"] == "Academic"
    assert {"deadlines", "tasks", "changes", "body"} <= set(body)


def test_demo_logins_are_rate_limited_per_ip_and_globally(client, monkeypatch):
    from backend.api import auth
    from backend.utils.rate_limit import RateLimiter
    monkeypatch.setattr(auth, "_demo_limits", {"ip": RateLimiter(2), "all": RateLimiter(100)})
    codes = [client.post("/api/auth/demo").status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    monkeypatch.setattr(auth, "_demo_limits", {"ip": RateLimiter(100), "all": RateLimiter(0 + 1)})
    assert [client.post("/api/auth/demo").status_code for _ in range(2)] == [200, 429]


def test_spoofed_forwarded_for_is_not_trusted_by_default():
    text = open("docker/entrypoint.sh").read()
    assert 'FORWARDED_ALLOW_IPS:-127.0.0.1' in text


def test_web_ui_gets_csp_but_api_does_not(client):
    from backend.main import CSP
    assert "script-src 'self'" in CSP and "frame-ancestors 'none'" in CSP
    assert "Content-Security-Policy" not in client.get("/api/health").headers


def test_personal_request_gets_personal_next_step(client):
    h = {"X-Session-Token": client.post("/api/auth/demo").json()["session_token"]}
    items = client.get("/api/tasks/ranked", headers=h).json()["items"]
    notes = [i for i in items if "notes" in i["title"].lower() and "Rahul" in (i["source_sender"] or "")]
    assert notes, [i["title"] for i in items]
    assert all("portal" not in i["suggested_next_step"].lower() for i in notes)
    assert all("Rahul" in i["suggested_next_step"] for i in notes)
