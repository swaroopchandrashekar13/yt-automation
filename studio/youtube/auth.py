"""Connecting channels: your own OAuth client, one token per channel.

Each channel profile (channels/<slug>.yaml) gets its own token file in
secrets/tokens/<slug>.json. When you connect, Google asks which channel to use
(your account, or one of its Brand Account channels). The studio then reads the
channel's handle back from YouTube and only keeps the token if it is the channel
the profile names. A token for a blocked channel (Fatal Flaws) is never kept.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .. import config

# Upload, plus force-ssl for captions.insert, thumbnails.set and reading the
# channel's own uploads. Nothing here can delete or edit other videos by itself;
# the code only calls the methods in quota.COSTS.
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]


class NotConnected(RuntimeError):
    pass


class WrongChannel(RuntimeError):
    pass


def client_secrets_file() -> Path:
    return Path(os.environ.get("STUDIO_CLIENT_SECRETS", config.SECRETS_DIR / "client_secret.json"))


def token_file(slug: str) -> Path:
    return config.SECRETS_DIR / "tokens" / f"{slug}.json"


def check_identity(channel: config.Channel, found: dict) -> None:
    """Raise unless `found` (id, title, handle from channels.list) is the profile's channel."""
    handle = found.get("handle") or ""
    if config.is_blocked(handle) or config.is_blocked(channel.handle):
        raise WrongChannel(f"{handle or channel.handle} is a channel this studio must never touch. Nothing was saved or uploaded.")
    if config.norm_handle(handle) != config.norm_handle(channel.handle):
        raise WrongChannel(f"You signed in to {found.get('title') or 'a channel'} ({handle or 'no handle'}), but the "
                           f"{channel.name} profile is for {channel.handle}. Connect again and pick {channel.handle} "
                           f"on Google's channel list.")
    pinned = (channel.youtube or {}).get("channel_id")
    if pinned and pinned != found.get("id"):
        raise WrongChannel(f"{channel.name} is pinned to channel id {pinned}, but this token is for {found.get('id')}.")


def whoami(yt) -> dict:
    """The channel a token belongs to (1 quota unit)."""
    from . import quota

    quota.charge("channels.list")
    r = yt.channels().list(part="id,snippet", mine=True).execute()
    items = r.get("items") or []
    if not items:
        raise NotConnected("This Google sign-in has no YouTube channel.")
    it = items[0]
    sn = it.get("snippet", {})
    return {"id": it["id"], "title": sn.get("title", ""), "handle": sn.get("customUrl", "")}


def save_token(slug: str, creds, identity: dict) -> Path:
    path = token_file(slug)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(creds.to_json())
    data["_channel"] = identity
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


def connect(slug: str, flow_factory=None, build=None) -> dict:
    """Opens Google's sign-in in your browser and stores the channel's token.

    flow_factory and build are for tests; by default the installed-app (Desktop)
    flow runs a one-time local web server on 127.0.0.1 for Google's redirect."""
    channel = config.load_channel(slug)
    problems = config.validate_channel(channel)
    if problems:
        raise WrongChannel(f"The {channel.name} profile needs fixing first: " + "; ".join(problems))
    secrets = client_secrets_file()
    if not secrets.exists():
        raise NotConnected(f"OAuth client file not found at {secrets}. Create a Desktop app OAuth client and save its "
                           "JSON there (see WINDOWS.md, 'Connect your channels').")
    if flow_factory is None:
        from google_auth_oauthlib.flow import InstalledAppFlow

        def flow_factory():
            return InstalledAppFlow.from_client_secrets_file(str(secrets), scopes=SCOPES)
    flow = flow_factory()
    print(f"\nA browser window will open. Sign in, then choose the channel {channel.handle} ({channel.name}).")
    creds = flow.run_local_server(host="127.0.0.1", port=0, open_browser=True, prompt="consent select_account",
                                  authorization_prompt_message="If no browser opened, visit this link: {url}",
                                  success_message="Connected. You can close this tab and go back to the studio.")
    yt = (build or _build)(creds)
    identity = whoami(yt)
    try:
        check_identity(channel, identity)
    except WrongChannel:
        revoke(creds)
        raise
    save_token(slug, creds, identity)
    return identity


def credentials(slug: str):
    """Stored credentials for a channel, refreshed if needed."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    path = token_file(slug)
    if not path.exists():
        raise NotConnected(f"{slug} isn't connected yet. Run: python -m studio connect {slug}")
    data = json.loads(path.read_text(encoding="utf-8"))
    identity = data.pop("_channel", {})
    channel = config.load_channel(slug)
    check_identity(channel, identity)
    creds = Credentials.from_authorized_user_info(data, SCOPES)
    if not creds.valid:
        if not creds.refresh_token:
            raise NotConnected(f"The {slug} sign-in has expired. Run: python -m studio connect {slug}")
        try:
            creds.refresh(Request())
        except Exception as exc:  # e.g. invalid_grant: testing-mode tokens expire after 7 days
            raise NotConnected(f"The {slug} sign-in has expired or was revoked ({exc}). "
                               f"Run: python -m studio connect {slug}") from exc
        save_token(slug, creds, identity)
    return creds


def _build(creds):
    from googleapiclient.discovery import build

    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def client(slug: str, build=None):
    return (build or _build)(credentials(slug))


def revoke(creds) -> None:
    """Best effort: tell Google to forget a token we won't keep."""
    tok = getattr(creds, "refresh_token", None) or getattr(creds, "token", None)
    if not tok:
        return
    try:
        import httpx

        httpx.post("https://oauth2.googleapis.com/revoke", data={"token": tok}, timeout=10)
    except Exception:
        pass


def disconnect(slug: str) -> bool:
    path = token_file(slug)
    if not path.exists():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))

        class _C:
            refresh_token = data.get("refresh_token")
            token = data.get("token")
        revoke(_C)
    finally:
        path.unlink(missing_ok=True)
    return True


def status() -> dict:
    """Per channel: connected or not, and which YouTube channel the token is for."""
    out = {}
    for slug, ch in config.load_channels().items():
        path = token_file(slug)
        entry = {"name": ch.name, "handle": ch.handle, "connected": False, "identity": None, "problem": None}
        if path.exists():
            try:
                identity = json.loads(path.read_text(encoding="utf-8")).get("_channel", {})
                check_identity(ch, identity)
                entry.update(connected=True, identity=identity)
            except Exception as exc:
                entry["problem"] = str(exc)
        out[slug] = entry
    return out
