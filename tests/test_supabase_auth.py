"""Supabase email/password accounts and connecting a Gmail inbox to them (Supabase and Google are mocked)."""
from __future__ import annotations

import json
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client():
    from backend.main import app
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def supabase_on(monkeypatch):
    from config import get_settings
    monkeypatch.setattr(get_settings(), "supabase_url", "https://proj.supabase.co")
    monkeypatch.setattr(get_settings(), "supabase_publishable_key", "sb_publishable_test")
    monkeypatch.setattr(get_settings(), "frontend_url", "https://ui.example.com")
    from backend.api import auth
    auth._email_limits.clear()
    monkeypatch.setattr(auth, "_first_sync", lambda uid: None)  # no real Gmail calls in tests


class FakeSupabase:
    """Just enough of Supabase Auth's REST API."""

    def __init__(self, confirm_required: bool = False):
        self.users: dict[str, dict] = {}   # email -> user
        self.passwords: dict[str, str] = {}
        self.tokens: dict[str, str] = {}   # access token -> email
        self.confirm_required = confirm_required
        self.calls: list[tuple[str, str, dict]] = []

    def _user(self, email: str, name: str = "") -> dict:
        return self.users.setdefault(email, {
            "id": str(uuid.uuid4()), "email": email, "identities": [{"id": "x"}],
            "email_confirmed_at": None if self.confirm_required else "2026-12-06T00:00:00Z",
            "user_metadata": {"name": name}})

    def _session(self, email: str) -> dict:
        tok = f"tok-{uuid.uuid4().hex}"
        self.tokens[tok] = email
        return {"access_token": tok, "user": self.users[email]}

    def __call__(self, method, url, json=None, params=None, headers=None, timeout=None):  # noqa: ANN001
        path = url.split("/auth/v1", 1)[1]
        assert headers["apikey"] == "sb_publishable_test"
        self.calls.append((method, path, params or {}))
        req = httpx.Request(method, url)
        if path == "/signup":
            if json["email"] in self.users:
                return httpx.Response(200, json={**self.users[json["email"]], "identities": []}, request=req)
            self._user(json["email"], json["data"]["name"])
            self.passwords[json["email"]] = json["password"]
            if self.confirm_required:
                return httpx.Response(200, json=self.users[json["email"]], request=req)
            return httpx.Response(200, json=self._session(json["email"]), request=req)
        if path == "/token":
            if self.passwords.get(json["email"]) != json["password"]:
                return httpx.Response(400, json={"error_description": "Invalid login credentials"}, request=req)
            return httpx.Response(200, json=self._session(json["email"]), request=req)
        bearer = (headers.get("Authorization") or "").removeprefix("Bearer ")
        if path == "/user":
            if bearer not in self.tokens:
                return httpx.Response(401, json={"msg": "invalid JWT"}, request=req)
            return httpx.Response(200, json=self.users[self.tokens[bearer]], request=req)
        if path == "/recover":
            return httpx.Response(200, json={}, request=req)
        return httpx.Response(404, request=req)


@pytest.fixture
def fake(monkeypatch):
    f = FakeSupabase()
    monkeypatch.setattr(httpx, "request", f)
    return f


def test_config_advertises_email_login(client):
    assert client.get("/api/auth/config").json()["email_login_enabled"] is True


def test_signup_then_login_gives_a_live_account_without_gmail(client, fake):
    r = client.post("/api/auth/signup", json={"email": "Asha@Uni.edu", "password": "longpassword", "name": "Asha"})
    assert r.status_code == 200, r.text
    tok = r.json()["session_token"]
    st = client.get("/api/auth/status", headers={"X-Session-Token": tok}).json()
    assert st["user"]["email"] == "asha@uni.edu" and st["mode"] == "live"
    assert st["gmail_connected"] is False and st["login_method"] == "email"
    assert ("POST", "/signup", {"redirect_to": "https://ui.example.com/"}) in fake.calls

    r = client.post("/api/auth/login", json={"email": "asha@uni.edu", "password": "longpassword"})
    assert r.status_code == 200 and r.json()["user_id"] == st["user"]["id"]  # same MailMind account
    r = client.post("/api/auth/login", json={"email": "asha@uni.edu", "password": "wrong"})
    assert r.status_code == 400 and r.json()["detail"] == "Invalid login credentials"


def test_duplicate_signup_is_refused(client, fake):
    client.post("/api/auth/signup", json={"email": "dup@uni.edu", "password": "longpassword"})
    r = client.post("/api/auth/signup", json={"email": "dup@uni.edu", "password": "longpassword"})
    assert r.status_code == 409


def test_signup_with_email_confirmation_then_link(client, monkeypatch):
    f = FakeSupabase(confirm_required=True)
    monkeypatch.setattr(httpx, "request", f)
    r = client.post("/api/auth/signup", json={"email": "conf@uni.edu", "password": "longpassword"})
    assert r.json() == {"confirmation_required": True}
    # The confirmation link lands on the web UI with an access token; before confirming it is refused.
    tok = f._session("conf@uni.edu")["access_token"]
    assert client.post("/api/auth/supabase/session", json={"access_token": tok}).status_code == 403
    f.users["conf@uni.edu"]["email_confirmed_at"] = "2026-12-06T00:00:00Z"
    r = client.post("/api/auth/supabase/session", json={"access_token": tok})
    assert r.status_code == 200 and r.json()["session_token"]
    assert client.post("/api/auth/supabase/session", json={"access_token": "tok-forged-xx"}).status_code == 401


def test_short_password_rejected_before_calling_supabase(client, fake):
    r = client.post("/api/auth/signup", json={"email": "x@uni.edu", "password": "short"})
    assert r.status_code == 422 and not fake.calls


def test_login_rate_limited(client, fake):
    codes = [client.post("/api/auth/login", json={"email": "n@uni.edu", "password": "p"}).status_code
             for _ in range(25)]
    assert codes[-1] == 429


def test_disabled_without_configuration(client, monkeypatch):
    from config import get_settings
    monkeypatch.setattr(get_settings(), "supabase_url", None)
    r = client.post("/api/auth/login", json={"email": "a@b.c", "password": "p"})
    assert r.status_code == 503
    assert client.get("/api/auth/config").json()["email_login_enabled"] is False


class _Creds:
    scopes = ["https://www.googleapis.com/auth/gmail.readonly"]
    expiry = None

    def to_json(self):
        return json.dumps({"token": "t", "refresh_token": "r", "client_id": "c", "client_secret": "s"})


def test_gmail_connects_to_the_signed_in_account(client, fake, monkeypatch):
    from backend.services import gmail_service
    tok = client.post("/api/auth/signup", json={"email": "link@uni.edu", "password": "longpassword"}).json()[
        "session_token"]
    uid = client.get("/api/auth/status", headers={"X-Session-Token": tok}).json()["user"]["id"]

    started = {}
    monkeypatch.setattr(gmail_service, "start_web_flow",
                        lambda u, redirect_uri=None: started.setdefault("uid", u) and
                        "https://accounts.google.com/o/oauth2/auth?state=st1")
    r = client.get("/api/auth/google/login", headers={"X-Session-Token": tok})
    assert r.status_code == 200 and started["uid"] == uid and "mm_oauth_state=" in r.headers["set-cookie"]

    # Google returns: the token must be stored on the Supabase account even though the Gmail address differs.
    monkeypatch.setattr(gmail_service, "finish_web_flow", lambda state, code: (uid, _Creds()))
    monkeypatch.setattr(gmail_service, "connected_email", lambda creds: ("Someone.Else@gmail.com", "S"))
    r = client.get("/api/auth/google/callback?state=st1&code=c", follow_redirects=False)
    client.cookies.clear()
    assert r.status_code == 303 and "#/auth/callback?token=" in r.headers["location"]
    st = client.get("/api/auth/status", headers={"X-Session-Token": tok}).json()
    assert st["user"]["id"] == uid and st["user"]["email"] == "link@uni.edu"
    assert st["gmail_connected"] is True and st["gmail_address"] == "someone.else@gmail.com"

    from backend.database.connection import session_scope
    from backend.database.models import User
    from sqlalchemy import select
    with session_scope() as s:  # no separate account was created for the Gmail address
        assert s.scalar(select(User).where(User.email == "someone.else@gmail.com")) is None
