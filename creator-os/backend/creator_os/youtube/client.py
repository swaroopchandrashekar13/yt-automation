"""Official YouTube Data API v3 + YouTube Analytics API integration.

* OAuth 2.0 web-server flow; tokens stored encrypted (secrets_store).
* Resumable uploads with retry on transient errors.
* Idempotent: a Publication row with a unique idempotency key is written before
  the upload starts; if a retry finds the row already "uploaded" it returns the
  existing YouTube id instead of uploading again.
No browser automation is used anywhere."""
from __future__ import annotations

import os
import random
import time
from urllib.parse import urlparse
from datetime import datetime
from pathlib import Path

from ..config import get_settings
from ..db import Publication, session, utcnow
from ..logging_setup import get_logger
from .. import secrets_store

log = get_logger("youtube")

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/youtube.force-ssl",  # captions upload
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
TOKEN_NAME = "youtube_oauth_token"
RETRIABLE_STATUS = {500, 502, 503, 504}
MAX_RETRIES = 8
CHUNK = 8 * 1024 * 1024


class NotConnected(RuntimeError):
    pass


class BlockedChannel(RuntimeError):
    """The signed-in channel is one this system must never upload to or change."""


def _norm(handle: str | None) -> str:
    return str(handle or "").strip().lstrip("@").lower()


def is_blocked(handle: str | None) -> bool:
    """A channel this app must never upload to: CREATOR_OS_BLOCKED_HANDLES (compared without "@", any case)."""
    return bool(_norm(handle)) and _norm(handle) in {_norm(h) for h in get_settings().blocked_handles.split(",") if h.strip()}


def guard_channel(yt) -> dict:
    """The channel this token uploads to; raises BlockedChannel for a blocked one (1 quota unit)."""
    info = channel_info(yt)
    if is_blocked(info.get("handle")):
        raise BlockedChannel(f"{info.get('handle')} is a channel this system must never upload to. Nothing was uploaded.")
    return info


# ----------------------------------------------------------------------------- OAuth
def _flow(state: str | None = None):
    from google_auth_oauthlib.flow import Flow

    st = get_settings()
    if not st.youtube_client_secrets_file.exists():
        raise NotConnected(f"OAuth client file not found at {st.youtube_client_secrets_file}. See docs/SETUP.md (YouTube).")
    if urlparse(st.youtube_redirect_uri).hostname in ("localhost", "127.0.0.1"):
        os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"  # plain http is allowed only for a loopback redirect
    os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"  # Google may return previously granted scopes too
    flow = Flow.from_client_secrets_file(str(st.youtube_client_secrets_file), scopes=SCOPES, state=state)
    flow.redirect_uri = st.youtube_redirect_uri
    return flow


def authorization_url() -> tuple[str, str]:
    flow = _flow()
    url, state = flow.authorization_url(access_type="offline", include_granted_scopes="true", prompt="consent")
    secrets_store.put("youtube_oauth_state", {"state": state, "code_verifier": getattr(flow, "code_verifier", None)})
    return url, state


def finish_authorization(authorization_response_url: str) -> dict:
    """Exchange the code from Google's redirect for tokens. The state saved by
    authorization_url() must match, which blocks forged callbacks."""
    saved = secrets_store.get("youtube_oauth_state") or {}
    if not saved.get("state"):
        raise NotConnected("No sign-in in progress. Start again from Settings > Connect YouTube.")
    flow = _flow(state=saved.get("state"))
    if saved.get("code_verifier"):
        flow.code_verifier = saved["code_verifier"]
    flow.fetch_token(authorization_response=authorization_response_url)
    c = flow.credentials
    info = channel_info(youtube(c))
    if is_blocked(info.get("handle")):
        secrets_store.delete("youtube_oauth_state")
        raise BlockedChannel(f"{info.get('handle')} is a channel this system must never touch; its sign-in was not saved. "
                             "Connect again and pick another channel.")
    secrets_store.put(TOKEN_NAME, {"token": c.token, "refresh_token": c.refresh_token, "token_uri": c.token_uri,
                                   "client_id": c.client_id, "client_secret": c.client_secret, "scopes": list(c.scopes or SCOPES)})
    secrets_store.delete("youtube_oauth_state")
    return info


def credentials():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    data = secrets_store.get(TOKEN_NAME)
    if not data:
        raise NotConnected("YouTube is not connected. Use Settings > Connect YouTube in the dashboard.")
    creds = Credentials(**data)
    if not creds.valid and creds.refresh_token:
        creds.refresh(Request())
        data["token"] = creds.token
        secrets_store.put(TOKEN_NAME, data)
    return creds


def is_connected() -> bool:
    try:
        return bool(secrets_store.get(TOKEN_NAME))
    except Exception:
        return False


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


def youtube(creds=None):
    from googleapiclient.discovery import build

    return build("youtube", "v3", credentials=creds or credentials(), cache_discovery=False)


def channel_info(yt=None) -> dict:
    yt = yt or youtube()
    r = yt.channels().list(part="snippet,statistics,contentDetails", mine=True).execute()
    items = r.get("items", [])
    if not items:
        return {}
    it = items[0]
    return {"id": it["id"], "title": it["snippet"]["title"], "handle": it["snippet"].get("customUrl", ""),
            "statistics": it.get("statistics", {}),
            "uploads_playlist": it.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")}


# ----------------------------------------------------------------------------- uploads
def build_body(meta: dict, privacy: str, publish_at: datetime | None) -> dict:
    """Made-for-kids and the altered-content answer are the owner's decisions: they are sent
    only when the video's metadata carries an explicit true/false answer (made_for_kids,
    altered_content). Otherwise they stay unset and YouTube Studio asks before publishing."""
    if get_settings().private_only:
        privacy, publish_at = "private", None
    status = {"privacyStatus": privacy, "embeddable": True, "license": "youtube"}
    if not get_settings().owner_answers:  # how this app has always uploaded
        status.update(selfDeclaredMadeForKids=False, containsSyntheticMedia=bool(meta.get("contains_synthetic_media", True)))
    if isinstance(meta.get("made_for_kids"), bool):
        status["selfDeclaredMadeForKids"] = meta["made_for_kids"]
    if isinstance(meta.get("altered_content"), bool):
        status["containsSyntheticMedia"] = meta["altered_content"]
    if publish_at:
        # scheduled publishing requires privacyStatus=private + publishAt
        status["privacyStatus"] = "private"
        status["publishAt"] = publish_at.isoformat().replace("+00:00", "Z")
    return {"snippet": {"title": meta["title"][:100], "description": meta["description"][:5000], "tags": meta.get("tags", []),
                        "categoryId": str(meta.get("category_id", 27)), "defaultLanguage": "en", "defaultAudioLanguage": "en"},
            "status": status}


def resumable_upload(request, sleep=time.sleep) -> dict:
    """Drive a MediaFileUpload request to completion with exponential backoff."""
    from googleapiclient.errors import HttpError

    response, retry = None, 0
    while response is None:
        try:
            _, response = request.next_chunk()
        except HttpError as e:
            if e.resp.status in RETRIABLE_STATUS:
                err = e
            else:
                raise
        except (ConnectionError, TimeoutError, OSError) as e:
            err = e
        else:
            continue
        retry += 1
        if retry > MAX_RETRIES:
            raise RuntimeError(f"Upload failed after {MAX_RETRIES} retries: {err}")
        sleep(min(64, 2 ** retry) * random.random())
    return response


def upload_video(video_id: str, path: str, meta: dict, privacy: str, publish_at: datetime | None = None,
                 thumbnail: str | None = None, captions: str | None = None, yt=None) -> dict:
    """Idempotent upload of one produced video."""
    from googleapiclient.http import MediaFileUpload

    if get_settings().private_only:
        privacy, publish_at = "private", None
    key = f"upload:{video_id}"
    with session() as s:
        pub = s.query(Publication).filter_by(idempotency_key=key).one_or_none()
        if pub and pub.status == "uploaded":
            log.info("upload skipped (already uploaded)", extra={"data": {"video_id": video_id, "yt": pub.youtube_video_id}})
            return {"youtube_video_id": pub.youtube_video_id, "deduplicated": True}
        interrupted = bool(pub and pub.status == "uploading")
        if not pub:
            pub = Publication(video_id=video_id, idempotency_key=key, privacy=privacy, publish_at=publish_at)
            s.add(pub)
        pub.status, pub.attempts, pub.updated_at = "uploading", (pub.attempts or 0) + 1, utcnow()
    yt = yt or youtube()
    try:
        guard_channel(yt)
    except Exception as e:
        with session() as s:
            pub = s.query(Publication).filter_by(idempotency_key=key).one()
            pub.status, pub.error = "failed", str(e)[:2000]
        raise
    if interrupted:
        # A previous attempt died mid-upload. YouTube may have finished processing it,
        # so look for it on the channel before uploading a second copy.
        found = find_recent_upload(yt, meta["title"][:100])
        if found:
            with session() as s:
                pub = s.query(Publication).filter_by(idempotency_key=key).one()
                pub.youtube_video_id, pub.status, pub.updated_at = found, "uploaded", utcnow()
            return {"youtube_video_id": found, "deduplicated": True, "recovered": True}
    try:
        body = build_body(meta, privacy, publish_at)
        media = MediaFileUpload(path, chunksize=CHUNK, resumable=True, mimetype="video/mp4")
        request = yt.videos().insert(part="snippet,status", body=body, media_body=media, notifySubscribers=False)
        resp = resumable_upload(request)
        yid = resp["id"]
        with session() as s:
            pub = s.query(Publication).filter_by(idempotency_key=key).one()
            pub.youtube_video_id, pub.status, pub.updated_at, pub.error = yid, "uploaded", utcnow(), None
    except Exception as e:
        with session() as s:
            pub = s.query(Publication).filter_by(idempotency_key=key).one()
            pub.status, pub.error = "failed", str(e)[:2000]
        raise
    extras = {}
    if thumbnail:
        try:
            yt.thumbnails().set(videoId=yid, media_body=MediaFileUpload(thumbnail, mimetype="image/jpeg")).execute()
            extras["thumbnail"] = "set"
        except Exception as e:  # thumbnails need a verified channel; not fatal
            extras["thumbnail"] = f"failed: {e}"
    if captions:
        try:
            yt.captions().insert(part="snippet", body={"snippet": {"videoId": yid, "language": "en", "name": "English", "isDraft": False}},
                                 media_body=MediaFileUpload(captions, mimetype="application/octet-stream")).execute()
            extras["captions"] = "uploaded"
        except Exception as e:
            extras["captions"] = f"failed: {e}"
    return {"youtube_video_id": yid, "deduplicated": False, **extras}


def post_comment(video_id: str, text: str, yt=None) -> str:
    """A top-level comment from the channel. Best effort: the API can't pin it, and a failure never fails the upload."""
    try:
        r = (yt or youtube()).commentThreads().insert(part="snippet", body={"snippet": {"videoId": video_id, "topLevelComment": {"snippet": {"textOriginal": text}}}}).execute()
        return f"posted {r['id']}"
    except Exception as e:  # noqa: BLE001
        log.warning("comment not posted", extra={"data": {"video": video_id, "error": str(e)[:300]}})
        return f"failed: {str(e)[:200]}"


def find_recent_upload(yt, title: str, limit: int = 25) -> str | None:
    """Return the id of a recent upload on the authorised channel with exactly this title."""
    try:
        ch = yt.channels().list(part="contentDetails", mine=True).execute()["items"][0]
        uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]
        items = yt.playlistItems().list(part="snippet", playlistId=uploads, maxResults=limit).execute().get("items", [])
    except Exception as e:  # don't risk a duplicate: stop and let the owner check the channel
        raise RuntimeError(f"An earlier upload of this video was interrupted and the channel could not be checked for it: {e}") from e
    for it in items:
        if it["snippet"]["title"] == title:
            return it["snippet"]["resourceId"]["videoId"]
    return None


def add_to_playlist(playlist_id: str, youtube_video_id: str, yt=None) -> None:
    yt = yt or youtube()
    yt.playlistItems().insert(part="snippet", body={"snippet": {"playlistId": playlist_id, "resourceId": {"kind": "youtube#video", "videoId": youtube_video_id}}}).execute()


def video_status(youtube_video_ids: list[str], yt=None) -> list[dict]:
    yt = yt or youtube()
    r = yt.videos().list(part="status,processingDetails,statistics", id=",".join(youtube_video_ids)).execute()
    return r.get("items", [])


# ----------------------------------------------------------------------------- analytics
def video_analytics(youtube_video_id: str, start: str, end: str) -> dict:
    from googleapiclient.discovery import build

    ya = build("youtubeAnalytics", "v2", credentials=credentials(), cache_discovery=False)
    metrics = "views,engagedViews,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,subscribersGained,likes,comments,shares"
    r = ya.reports().query(ids="channel==MINE", startDate=start, endDate=end, metrics=metrics, filters=f"video=={youtube_video_id}").execute()
    headers = [h["name"] for h in r.get("columnHeaders", [])]
    rows = r.get("rows") or [[0] * len(headers)]
    return dict(zip(headers, rows[0]))


def retention_curve(youtube_video_id: str, start: str, end: str) -> list:
    from googleapiclient.discovery import build

    ya = build("youtubeAnalytics", "v2", credentials=credentials(), cache_discovery=False)
    r = ya.reports().query(ids="channel==MINE", startDate=start, endDate=end, metrics="audienceWatchRatio,relativeRetentionPerformance",
                           dimensions="elapsedVideoTimeRatio", filters=f"video=={youtube_video_id}").execute()
    return r.get("rows", [])


def _unused(p: Path) -> None:  # keep import for type hints in editors
    _ = p
