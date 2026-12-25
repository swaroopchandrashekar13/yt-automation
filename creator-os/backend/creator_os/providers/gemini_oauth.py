"""Gemini API access through Google sign-in (OAuth 2.0) instead of an API key.

Uses the same OAuth client file as YouTube (CREATOR_OS_YOUTUBE_CLIENT_SECRETS_FILE)
and the official Gemini API endpoint. Requests carry the user's access token plus
an x-goog-user-project header, so usage counts against that Cloud project's
Gemini quota. The refresh token is stored encrypted (secrets_store), like the
YouTube token. No browser automation and no consumer-app session is used."""
from __future__ import annotations

import json
import os
from datetime import datetime
from urllib.parse import urlparse

from .. import secrets_store
from ..config import get_settings
from ..logging_setup import get_logger

log = get_logger("gemini_oauth")

TOKEN_NAME = "gemini_oauth_token"
STATE_NAME = "gemini_oauth_state"


class NotConnected(RuntimeError):
    pass


def scopes() -> list[str]:
    return [s.strip() for s in get_settings().gemini_oauth_scopes.split(",") if s.strip()]


def _client_file_project() -> str:
    try:
        data = json.loads(get_settings().youtube_client_secrets_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return (data.get("web") or data.get("installed") or {}).get("project_id", "")


def _flow(state: str | None = None):
    from google_auth_oauthlib.flow import Flow

    st = get_settings()
    if not st.youtube_client_secrets_file.exists():
        raise NotConnected(f"OAuth client file not found at {st.youtube_client_secrets_file}. See docs/SETUP.md (Gemini sign-in).")
    if urlparse(st.gemini_redirect).hostname in ("localhost", "127.0.0.1"):
        os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"  # plain http is allowed only for a loopback redirect
    os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"
    flow = Flow.from_client_secrets_file(str(st.youtube_client_secrets_file), scopes=scopes(), state=state)
    flow.redirect_uri = st.gemini_redirect
    return flow


def authorization_url() -> str:
    flow = _flow()
    url, state = flow.authorization_url(access_type="offline", prompt="consent")
    secrets_store.put(STATE_NAME, {"state": state, "code_verifier": getattr(flow, "code_verifier", None)})
    return url


def finish_authorization(authorization_response_url: str) -> None:
    """Exchange the code from Google's redirect for tokens. The saved state must
    match, which blocks forged callbacks."""
    saved = secrets_store.get(STATE_NAME) or {}
    if not saved.get("state"):
        raise NotConnected("No sign-in in progress. Start again from Settings > Connect Gemini.")
    flow = _flow(state=saved["state"])
    if saved.get("code_verifier"):
        flow.code_verifier = saved["code_verifier"]
    flow.fetch_token(authorization_response=authorization_response_url)
    _save(flow.credentials, get_settings().gemini_quota_project or _client_file_project())
    secrets_store.delete(STATE_NAME)


def _save(c, project: str) -> None:
    secrets_store.put(TOKEN_NAME, {"token": c.token, "refresh_token": c.refresh_token, "token_uri": c.token_uri,
                                   "client_id": c.client_id, "client_secret": c.client_secret,
                                   "scopes": list(c.scopes or scopes()),
                                   "expiry": c.expiry.isoformat() if c.expiry else None, "project": project})


def is_connected() -> bool:
    try:
        return bool(secrets_store.get(TOKEN_NAME))
    except Exception:
        return False


def status() -> dict:
    data = (secrets_store.get(TOKEN_NAME) or {}) if is_connected() else {}
    return {"connected": bool(data), "project": data.get("project") or None,
            "client_secrets_present": get_settings().youtube_client_secrets_file.exists(),
            "redirect_uri": get_settings().gemini_redirect}


def auth_headers(force_refresh: bool = False) -> dict:
    """Bearer token (refreshed when expired) and the quota project header."""
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    data = secrets_store.get(TOKEN_NAME)
    if not data:
        raise NotConnected("Gemini is not connected. Use Settings > Connect Gemini, or set an API key.")
    expiry = datetime.fromisoformat(data["expiry"]) if data.get("expiry") else None
    creds = Credentials(token=data["token"], refresh_token=data.get("refresh_token"), token_uri=data["token_uri"],
                        client_id=data["client_id"], client_secret=data["client_secret"], scopes=data.get("scopes"), expiry=expiry)
    if force_refresh or not creds.valid:
        if not creds.refresh_token:
            raise NotConnected("Gemini sign-in has no refresh token. Reconnect in Settings.")
        try:
            creds.refresh(Request())
        except RefreshError as e:
            raise NotConnected(f"Gemini sign-in expired or was revoked ({e}). Reconnect in Settings.") from e
        _save(creds, data.get("project", ""))
    headers = {"Authorization": f"Bearer {creds.token}"}
    if data.get("project"):
        headers["x-goog-user-project"] = data["project"]
    return headers


def disconnect() -> None:
    """Revoke the token at Google (best effort) and delete it locally."""
    data = secrets_store.get(TOKEN_NAME) or {}
    tok = data.get("refresh_token") or data.get("token")
    if tok:
        try:
            import httpx

            httpx.post("https://oauth2.googleapis.com/revoke", data={"token": tok}, timeout=10)
        except Exception as e:
            log.warning("token revoke failed", extra={"data": {"error": str(e)}})
    secrets_store.delete(TOKEN_NAME)
