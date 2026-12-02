"""QA regression tests (debug thread). Each test pins one bug from BUG_REPORT.md.

They FAIL on mailmind-ai-v2 and should pass once the matching fix lands.
Run:  pytest tests/test_qa_regressions.py -v
"""
from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client():
    from backend.main import app
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


@pytest.fixture(scope="module")
def auth(client, demo_user):
    r = client.post("/api/auth/demo")
    assert r.status_code == 200, r.text
    return {"X-Session-Token": r.json()["session_token"]}


# BUG-001 (Critical): API login crashes when MAILMIND_SECRET_KEY is unset (the .env.example default)
def test_bug001_secret_key_fallback_without_explicit_secret(monkeypatch):
    from config import reset_settings_cache
    from backend.utils import crypto
    monkeypatch.setenv("MAILMIND_SECRET_KEY", "")
    reset_settings_cache()
    try:
        key = crypto.secret_key()
        assert isinstance(key, bytes) and len(key) >= 32
        assert crypto.secret_key() == key  # stable across calls
    finally:
        monkeypatch.undo()
        reset_settings_cache()


# BUG-002 (High): a session token outlives account deletion and is honoured for whoever reuses the id
def test_bug002_token_not_valid_after_account_deletion():
    from backend.api.deps import issue_token, verify_token
    from backend.database.connection import session_scope
    from backend.database.repository import get_or_create_user
    from backend.services.app_service import MailMindService
    from fastapi import HTTPException

    with session_scope() as s:
        victim_id = get_or_create_user(s, "qa-victim@example.com", "V", mode="live").id
    old_token = issue_token(victim_id)
    MailMindService(victim_id).delete_all_data(delete_account=True)
    with session_scope() as s:
        newcomer_id = get_or_create_user(s, "qa-newcomer@example.com", "N", mode="live").id
    try:
        uid = verify_token(old_token)
    except HTTPException:
        return  # good: token rejected
    assert uid != newcomer_id, "deleted user's token grants access to a different user's account"


# BUG-003 (High): reflected XSS in the OAuth callback error page
def test_bug003_oauth_callback_escapes_error(client):
    r = client.get("/api/auth/google/callback", params={"state": "x", "error": "<script>alert(1)</script>"})
    assert "<script>alert(1)</script>" not in r.text


# BUG-004 (Medium): naive datetimes in query params give HTTP 500
@pytest.mark.parametrize("path,params", [
    ("/api/emails", {"date_from": "2026-11-20"}),
    ("/api/emails", {"date_from": "2026-11-20T00:00:00", "date_to": "2026-11-30T00:00:00"}),
    ("/api/emails/summary", {"date_from": "2026-11-20T00:00:00"}),
])
def test_bug004_naive_dates_do_not_500(client, auth, path, params):
    r = client.get(path, headers=auth, params=params)
    assert r.status_code in (200, 422), r.text


# BUG-005 (Medium): concurrent first login / sync for the same user crashes with IntegrityError
def test_bug005_concurrent_sync_is_safe(demo_user):
    from backend.services.app_service import MailMindService
    from backend.database.connection import session_scope
    from backend.database.repository import get_or_create_user
    with session_scope() as s:
        uid = get_or_create_user(s, "qa-race@example.com", "R", mode="demo").id
    results: list = []

    def run():
        try:
            results.append(MailMindService(uid).synchronize_inbox(use_llm=False))
        except Exception as exc:  # noqa: BLE001
            results.append({"ok": False, "error": repr(exc)})

    threads = [threading.Thread(target=run) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert all(r.get("ok") or "already running" in str(r.get("error", "")).lower() for r in results), results
    assert MailMindService(uid).status()["sync"]["status"] == "ok"


# BUG-006 (Medium): assistant marks an unrelated task Completed on a weak keyword match, no confirmation
def test_bug006_assistant_does_not_complete_wrong_task(auth, client):
    before = {t["id"]: t["status"] for t in client.get("/api/tasks", headers=auth).json()}
    r = client.post("/api/assistant/ask", headers=auth, json={"question": "mark the hostel fee payment as done"})
    assert r.status_code == 200
    after = {t["id"]: t["status"] for t in client.get("/api/tasks", headers=auth).json()}
    changed = [tid for tid in after if after[tid] != before.get(tid)]
    for tid in changed:  # restore so other tests are not affected
        client.patch(f"/api/tasks/{tid}", headers=auth, json={"status": before[tid]})
    assert not changed, f"assistant changed tasks {changed} without a confident match / confirmation"


# BUG-007 (Medium): email-controlled markdown (images / links) is rendered by st.markdown after html.escape
def test_bug007_esc_neutralises_markdown():
    from frontend.components import esc
    out = esc("![x](https://tracker.example/p.png) [Verify](https://phish.example)")
    assert "](" not in out, "markdown image/link syntax survives esc() and is rendered by st.markdown"


# BUG-008 (Low): LIKE wildcards in search/sender are not escaped
def test_bug008_search_wildcards_are_literal(client, auth):
    # "%" must match a literal percent sign, not everything (the demo data has a "50% off" email).
    r = client.get("/api/emails", headers=auth, params={"search": "%"})
    total = len(client.get("/api/emails", headers=auth).json())
    assert r.status_code == 200 and 0 < len(r.json()) < total
    assert client.get("/api/emails", headers=auth, params={"sender": "_"}).json() == []


# BUG-010 (Low): whitespace-only title wipes the task title
def test_bug010_blank_title_rejected(client, auth):
    tid = client.get("/api/tasks", headers=auth).json()[0]["id"]
    r = client.patch(f"/api/tasks/{tid}", headers=auth, json={"title": "   "})
    assert r.status_code == 422 or r.json()["title"].strip()


# BUG-011 (High on a public deployment): one demo visitor can log out / wipe every other demo visitor
def test_bug011_demo_visitors_are_isolated(client):
    a = {"X-Session-Token": client.post("/api/auth/demo").json()["session_token"]}
    b = {"X-Session-Token": client.post("/api/auth/demo").json()["session_token"]}
    r = client.post("/api/auth/logout", headers=a)
    if r.status_code == 404:
        pytest.skip("no /api/auth/logout in this version")
    assert client.get("/api/auth/status", headers=b).status_code == 200, "A's logout revoked B's demo session"
