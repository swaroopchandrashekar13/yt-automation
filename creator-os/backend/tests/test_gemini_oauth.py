"""Gemini through Google sign-in (OAuth): no network, no real Google account."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from google.oauth2.credentials import Credentials

from creator_os import secrets_store
from creator_os.api.main import app
from creator_os.config import get_settings, reset_settings
from creator_os.providers import gemini_oauth, llm

H = {"Authorization": "Bearer test-token"}
SCOPE = "https://www.googleapis.com/auth/generative-language.retriever"


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@pytest.fixture
def client_file(tmp_path, monkeypatch):
    p = tmp_path / "client_secret.json"
    p.write_text(json.dumps({"web": {
        "client_id": "cid.apps.googleusercontent.com", "client_secret": "csecret", "project_id": "my-proj",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth", "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": ["http://localhost:8000/api/gemini/oauth/callback"]}}))
    monkeypatch.setenv("CREATOR_OS_YOUTUBE_CLIENT_SECRETS_FILE", str(p))
    reset_settings()
    return p


def _store_token(expiry=None, token="tok-1", project="my-proj"):
    secrets_store.put(gemini_oauth.TOKEN_NAME, {
        "token": token, "refresh_token": "refresh-1", "token_uri": "https://oauth2.googleapis.com/token",
        "client_id": "cid", "client_secret": "csecret", "scopes": [SCOPE],
        "expiry": (expiry or _utcnow() + timedelta(hours=1)).isoformat(), "project": project})


def _ok(text="OK"):
    req = httpx.Request("POST", "https://generativelanguage.googleapis.com/x")
    return httpx.Response(200, request=req, json={"candidates": [{"content": {"parts": [{"text": text}]}}],
                                                  "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 1}})


def _status_error(code, body=None):
    req = httpx.Request("POST", "https://generativelanguage.googleapis.com/x")
    return httpx.HTTPStatusError(str(code), request=req, response=httpx.Response(code, request=req, json=body or {}))


@pytest.fixture
def calls(monkeypatch):
    """Record the headers of every Gemini HTTP call; answer from a queue."""
    seen, queue = [], []

    def fake_post(url, json, headers, attempts=4):
        seen.append(headers)
        item = queue.pop(0) if queue else _ok()
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(llm, "_post_with_retry", fake_post)
    return SimpleNamespace(seen=seen, queue=queue)


@pytest.fixture
def fake_refresh(monkeypatch):
    count = {"n": 0}

    def refresh(self, request):
        count["n"] += 1
        self.token = f"refreshed-{count['n']}"
        self.expiry = _utcnow() + timedelta(hours=1)

    monkeypatch.setattr(Credentials, "refresh", refresh)
    return count


def test_redirect_uri_is_derived_from_youtube_and_overridable(monkeypatch):
    assert get_settings().gemini_redirect == "http://localhost:8000/api/gemini/oauth/callback"
    monkeypatch.setenv("CREATOR_OS_YOUTUBE_REDIRECT_URI", "https://me.example/api/youtube/oauth/callback")
    reset_settings()
    assert get_settings().gemini_redirect == "https://me.example/api/gemini/oauth/callback"
    monkeypatch.setenv("CREATOR_OS_GEMINI_REDIRECT_URI", "https://other.example/cb")
    reset_settings()
    assert get_settings().gemini_redirect == "https://other.example/cb"


def test_connect_without_client_file_is_a_clear_400():
    c = TestClient(app)
    st = c.get("/api/gemini/status", headers=H).json()
    assert st["connected"] is False and st["client_secrets_present"] is False and st["active_auth"] is None
    r = c.post("/api/gemini/connect", headers=H)
    assert r.status_code == 400 and "OAuth client file not found" in r.json()["detail"]
    assert c.post("/api/gemini/test", headers=H).status_code == 400
    assert c.get("/api/gemini/status").status_code == 401  # owner token still required


def test_authorization_url_asks_google_for_offline_gemini_access(client_file):
    url = gemini_oauth.authorization_url()
    u = urlparse(url)
    q = parse_qs(u.query)
    assert u.netloc == "accounts.google.com"
    assert q["scope"] == [SCOPE]
    assert q["redirect_uri"] == ["http://localhost:8000/api/gemini/oauth/callback"]
    assert q["access_type"] == ["offline"] and q["client_id"] == ["cid.apps.googleusercontent.com"]
    assert secrets_store.get(gemini_oauth.STATE_NAME)["state"] == q["state"][0]


def test_callback_without_a_started_sign_in_is_rejected(client_file):
    r = TestClient(app).get("/api/gemini/oauth/callback?state=forged&code=x", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert r.headers["location"] == "/#/settings?gemini_error=NotConnected"
    assert not gemini_oauth.is_connected()


def test_finish_authorization_stores_encrypted_token_with_project(client_file, monkeypatch):
    secrets_store.put(gemini_oauth.STATE_NAME, {"state": "s1", "code_verifier": "v1"})
    creds = SimpleNamespace(token="access", refresh_token="refresh", token_uri="https://oauth2.googleapis.com/token",
                            client_id="cid", client_secret="csecret", scopes=[SCOPE], expiry=_utcnow() + timedelta(hours=1))
    got = {}

    class FakeFlow:
        credentials = creds

        def fetch_token(self, authorization_response):
            got["url"] = authorization_response

    def fake_flow(state=None):
        got["state"] = state
        return FakeFlow()

    monkeypatch.setattr(gemini_oauth, "_flow", fake_flow)
    gemini_oauth.finish_authorization("http://localhost:8000/api/gemini/oauth/callback?state=s1&code=abc")
    assert got["state"] == "s1" and "code=abc" in got["url"]
    stored = secrets_store.get(gemini_oauth.TOKEN_NAME)
    assert stored["refresh_token"] == "refresh" and stored["project"] == "my-proj"
    assert secrets_store.get(gemini_oauth.STATE_NAME) is None
    assert gemini_oauth.status()["connected"] is True and gemini_oauth.status()["project"] == "my-proj"


def test_quota_project_setting_overrides_client_file(client_file, monkeypatch):
    monkeypatch.setenv("CREATOR_OS_GEMINI_QUOTA_PROJECT", "billing-proj")
    reset_settings()
    secrets_store.put(gemini_oauth.STATE_NAME, {"state": "s1"})
    creds = SimpleNamespace(token="a", refresh_token="r", token_uri="t", client_id="c", client_secret="s", scopes=None, expiry=None)
    monkeypatch.setattr(gemini_oauth, "_flow", lambda state=None: SimpleNamespace(credentials=creds, fetch_token=lambda **k: None))
    gemini_oauth.finish_authorization("http://localhost/cb?state=s1&code=x")
    assert secrets_store.get(gemini_oauth.TOKEN_NAME)["project"] == "billing-proj"


def test_signed_in_provider_sends_bearer_and_quota_project(calls):
    p = llm.GeminiProvider()
    assert not p.available()
    _store_token()
    assert p.available() and p.auth_mode() == "oauth"
    res = p.generate("hi")
    assert res.text == "OK" and res.provider == "gemini"
    assert calls.seen[0] == {"Authorization": "Bearer tok-1", "x-goog-user-project": "my-proj"}


def test_api_key_takes_precedence_over_sign_in(calls):
    _store_token()
    secrets_store.put("gemini_api_key", "AIza-key")
    p = llm.GeminiProvider()
    assert p.auth_mode() == "api_key"
    p.generate("hi")
    assert calls.seen[0] == {"x-goog-api-key": "AIza-key"}


def test_expired_token_is_refreshed_and_saved_before_the_call(calls, fake_refresh):
    _store_token(expiry=_utcnow() - timedelta(minutes=5))
    llm.GeminiProvider().generate("hi")
    assert fake_refresh["n"] == 1
    assert calls.seen[0]["Authorization"] == "Bearer refreshed-1"
    assert secrets_store.get(gemini_oauth.TOKEN_NAME)["token"] == "refreshed-1"


def test_401_forces_one_refresh_and_retry(calls, fake_refresh):
    _store_token()
    calls.queue.append(_status_error(401))
    res = llm.GeminiProvider().generate("hi")
    assert res.text == "OK" and fake_refresh["n"] == 1
    assert [h["Authorization"] for h in calls.seen] == ["Bearer tok-1", "Bearer refreshed-1"]


def test_google_error_message_is_surfaced(calls):
    _store_token()
    calls.queue.append(_status_error(403, {"error": {"message": "Request had insufficient authentication scopes."}}))
    with pytest.raises(RuntimeError, match="Gemini HTTP 403: Request had insufficient authentication scopes"):
        llm.GeminiProvider().generate("hi")


def test_revoked_refresh_token_asks_to_reconnect(monkeypatch):
    from google.auth.exceptions import RefreshError

    def refresh(self, request):
        raise RefreshError("invalid_grant")

    monkeypatch.setattr(Credentials, "refresh", refresh)
    _store_token(expiry=_utcnow() - timedelta(minutes=5))
    with pytest.raises(gemini_oauth.NotConnected, match="Reconnect in Settings"):
        gemini_oauth.auth_headers()


def test_disconnect_revokes_and_deletes(monkeypatch):
    revoked = []
    monkeypatch.setattr(httpx, "post", lambda url, data, timeout: revoked.append((url, data)))
    _store_token()
    r = TestClient(app).post("/api/gemini/disconnect", headers=H)
    assert r.json() == {"connected": False}
    assert revoked == [("https://oauth2.googleapis.com/revoke", {"token": "refresh-1"})]
    assert not gemini_oauth.is_connected()


def test_test_endpoint_reports_success_and_failure(calls):
    _store_token()
    c = TestClient(app)
    assert c.get("/api/gemini/status", headers=H).json()["active_auth"] == "oauth"
    r = c.post("/api/gemini/test", headers=H).json()
    assert r["ok"] is True and r["auth"] == "oauth" and r["reply"] == "OK"
    calls.queue.append(_status_error(403, {"error": {"message": "Generative Language API has not been used in project my-proj"}}))
    r = c.post("/api/gemini/test", headers=H).json()
    assert r["ok"] is False and "has not been used in project my-proj" in r["error"]
