"""Uploads a rendered story (the video and its Short) to its own channel, always as Private.

Rules this file enforces, whatever a setting, story or caller says:
- privacyStatus is "private" and nothing is scheduled (no publishAt). You make a
  video public yourself in YouTube Studio.
- made-for-kids and the altered-content answer are sent only when the story's
  youtube: block answers them; otherwise they're left unset for you to answer.
- The token must belong to the channel the profile names, checked live with
  YouTube before every upload, and never to a blocked channel (Fatal Flaws).
- Resumable upload with retries on server and network errors; quota errors stop.
- Every attempt is logged (uploads table and output/uploads.jsonl) with its video ID.
"""
from __future__ import annotations

import hashlib
import json
import random
import threading
import time
from pathlib import Path

from .. import config, db
from . import auth, quota

PRIVACY = "private"          # the only privacy this studio ever sends
CHUNK = 8 * 1024 * 1024
MAX_RETRIES = 8
RETRY_STATUS = {500, 502, 503, 504}
RETRY_REASONS = {"rateLimitExceeded", "userRateLimitExceeded", "backendError", "internalError"}
QUOTA_REASONS = {"quotaExceeded", "dailyLimitExceeded", "uploadLimitExceeded"}
RENDERED = ("ready_for_review", "approved", "changes_requested", "published")


class UploadError(RuntimeError):
    pass


class NotPrivate(UploadError):
    """YouTube reported something other than Private. Never retried: look at it in YouTube Studio."""


_one_at_a_time = threading.Lock()  # the queue and the Upload button never send the same file twice


def log_path() -> Path:
    return config.OUTPUT_DIR / "uploads.jsonl"


def _log(event: dict) -> None:
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": db.now(), **event}, ensure_ascii=False) + "\n")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# --- request body -------------------------------------------------------------

def _clean(text: str) -> str:
    # YouTube rejects < and > in titles and descriptions
    return str(text or "").replace("<", "‹").replace(">", "›")


def _tags(tags: list[str], limit: int = 500) -> list[str]:
    """YouTube allows about 500 characters of tags in total (a tag with a space counts its quotes)."""
    out, used = [], 0
    for t in tags:
        t = _clean(t).replace(",", " ").strip()
        if not t:
            continue
        cost = len(t) + (2 if " " in t else 0) + (1 if out else 0)
        if used + cost > limit:
            break
        out.append(t)
        used += cost
    return out


def build_body(meta: dict, channel: config.Channel) -> dict:
    yt_cfg = channel.youtube or {}
    lang = yt_cfg.get("default_language", "en")
    description = _clean(meta.get("description", ""))
    while len(description.encode("utf-8")) > 5000:
        description = description[:-50]
    status = {"privacyStatus": PRIVACY, "license": "youtube", "embeddable": True}
    # Owner decisions: sent only when the story answers them.
    if isinstance(meta.get("made_for_kids"), bool):
        status["selfDeclaredMadeForKids"] = meta["made_for_kids"]
    if isinstance(meta.get("altered_content"), bool):
        status["containsSyntheticMedia"] = meta["altered_content"]
    body = {
        "snippet": {"title": _clean(meta["title"])[:100], "description": description,
                    "tags": _tags(list(meta.get("tags") or [])), "categoryId": str(yt_cfg.get("category_id", 27)),
                    "defaultLanguage": lang, "defaultAudioLanguage": lang},
        "status": status,
    }
    assert_private(body)
    return body


def assert_private(body: dict) -> None:
    st = body.get("status") or {}
    if st.get("privacyStatus") != PRIVACY or "publishAt" in st:
        raise UploadError("Refusing to upload: this studio only uploads as Private, with nothing scheduled.")


# --- the upload itself --------------------------------------------------------

def _reason(err) -> str:
    try:
        data = json.loads(err.content.decode("utf-8") if isinstance(err.content, bytes) else err.content)
        errs = data.get("error", {}).get("errors") or []
        if errs:
            return errs[0].get("reason", "")
        return data.get("error", {}).get("status", "")
    except Exception:
        return ""


def resumable_upload(request, sleep=time.sleep, max_retries: int = MAX_RETRIES, on_progress=None) -> dict:
    """Sends the file in chunks; a dropped chunk is retried from where the upload got to."""
    from googleapiclient.errors import HttpError

    response, retry = None, 0
    while response is None:
        try:
            status, response = request.next_chunk()
            if status is not None and on_progress:
                on_progress(status.progress())
            continue
        except HttpError as e:
            code, reason = e.resp.status, _reason(e)
            if reason in QUOTA_REASONS:
                raise quota.QuotaExceeded(f"YouTube says the daily quota is used up ({reason}). "
                                          "It resets at midnight Pacific time.") from e
            if code not in RETRY_STATUS and code != 429 and reason not in RETRY_REASONS:
                raise
            err = f"HTTP {code} {reason}".strip()
        except (ConnectionError, TimeoutError, OSError) as e:
            err = f"{type(e).__name__}: {e}"
        retry += 1
        if retry > max_retries:
            raise UploadError(f"Upload failed after {max_retries} retries: {err}")
        sleep(min(64, 2 ** retry) * (0.5 + random.random() / 2))
    return response


def find_existing(yt, title: str, project_id: str, limit: int = 25) -> str | None:
    """A recent upload on this channel with exactly this title (after an interrupted upload)."""
    try:
        quota.charge("channels.list", project_id)
        ch = yt.channels().list(part="contentDetails", mine=True).execute()["items"][0]
        playlist = ch["contentDetails"]["relatedPlaylists"]["uploads"]
        quota.charge("playlistItems.list", project_id)
        items = yt.playlistItems().list(part="snippet", playlistId=playlist, maxResults=limit).execute().get("items", [])
    except Exception as exc:  # don't risk a duplicate: stop and let the owner look
        raise UploadError("An earlier upload of this video was interrupted and the channel couldn't be checked "
                          f"for it, so nothing was uploaded: {exc}") from exc
    for it in items:
        if it["snippet"]["title"] == title:
            return it["snippet"]["resourceId"]["videoId"]
    return None


def _files(project_id: str) -> list[dict]:
    out = config.OUTPUT_DIR / project_id
    found = []
    parts = sorted((p for p in out.glob("metadata-part*.json") if p.stem.removeprefix("metadata-part").isdigit()),
                   key=lambda p: int(p.stem.removeprefix("metadata-part")))
    for fmt, name in (("main", "metadata.json"), ("short", "metadata-short.json"),
                      *((p.stem.removeprefix("metadata-"), p.name) for p in parts)):
        mp = out / name
        if not mp.exists():
            continue
        meta = json.loads(mp.read_text(encoding="utf-8"))
        tail = "" if fmt == "main" else f"-{fmt}"
        video = out / meta.get("video_file", f"{project_id}{tail}.mp4")
        if not video.exists():
            continue
        caps = out / meta.get("captions_file", "captions.srt" if fmt == "main" else f"captions{tail}.srt")
        thumb = out / meta["thumbnail_file"] if meta.get("thumbnail_file") else None
        found.append({"format": fmt, "meta": meta, "video": video,
                      "captions": caps if caps.exists() else None,
                      "thumbnail": thumb if thumb and thumb.exists() else None})
    return found


def upload_project(project_id: str, formats: tuple[str, ...] | None = None, build=None,
                   sleep=time.sleep, say=print) -> list[dict]:
    """Uploads a rendered project's video and its Short (or each part of its Shorts series) to its channel as Private.
    Returns one result per file. formats limits it to some of them, by name: main, short, part1, part2, part3."""
    with _one_at_a_time:
        return _upload_project(project_id, formats, build, sleep, say)


def _upload_project(project_id: str, formats, build, sleep, say) -> list[dict]:
    p = db.row("SELECT * FROM projects WHERE id=?", project_id)
    if not p:
        raise UploadError(f"No project named {project_id!r}.")
    if p["status"] not in RENDERED:
        raise UploadError(f"{project_id} has no finished video yet (status: {p['status']}). Render it first.")
    channel = config.load_channel(p["channel"])
    if config.is_blocked(channel.handle):
        raise auth.WrongChannel(f"{channel.handle} is a channel this studio must never touch.")
    todo = [f for f in _files(project_id) if formats is None or f["format"] in formats]
    if not todo:
        raise UploadError(f"No rendered files found for {project_id} in {config.OUTPUT_DIR / project_id}.")

    pending = [f for f in todo if not _done(project_id, f)]
    results = [{"format": f["format"], "skipped": True, **_done(project_id, f)} for f in todo if f not in pending]
    if not pending:
        return results
    yt = auth.client(channel.slug, build=build)
    # Live check, every time: the token must still be this profile's channel.
    identity = auth.whoami(yt)
    auth.check_identity(channel, identity)
    quota.ensure(len(pending), sum(quota.upload_cost(bool(f["thumbnail"]), bool(f["captions"])) for f in pending))
    for f in pending:
        results.append(_upload_one(yt, project_id, channel, identity, f, sleep, say))
    return results


def _done(project_id: str, f: dict) -> dict:
    """An earlier successful upload of exactly this file, if any."""
    r = db.row("SELECT * FROM uploads WHERE project_id=? AND format=? AND file_sha256=? AND status='uploaded' "
               "ORDER BY id DESC LIMIT 1", project_id, f["format"], f.setdefault("sha", sha256(f["video"])))
    return {"youtube_video_id": r["youtube_video_id"], "upload_id": r["id"]} if r else {}


def _upload_one(yt, project_id: str, channel, identity: dict, f: dict, sleep, say) -> dict:
    from googleapiclient.http import MediaFileUpload

    meta, fmt = f["meta"], f["format"]
    body = build_body(meta, channel)
    title = body["snippet"]["title"]
    # A failed attempt may have reached YouTube after all (a connection lost at the very end), so look before sending again.
    interrupted = db.row("SELECT * FROM uploads WHERE project_id=? AND format=? AND file_sha256=? AND status IN ('uploading','failed') "
                         "ORDER BY id DESC LIMIT 1", project_id, fmt, f["sha"])
    if interrupted:
        row_id = interrupted["id"]
        db.execute("UPDATE uploads SET attempts=attempts+1, status='uploading' WHERE id=?", row_id)
        found = find_existing(yt, title, project_id)
        if found:
            db.execute("UPDATE uploads SET status='uploaded', youtube_video_id=?, finished_at=?, error=NULL WHERE id=?",
                       found, db.now(), row_id)
            _log({"event": "recovered", "project": project_id, "channel": channel.slug, "format": fmt,
                  "youtube_video_id": found})
            say(f"{fmt}: found the earlier upload on the channel ({found}); not uploading it twice.")
            return {"format": fmt, "youtube_video_id": found, "recovered": True}
    else:
        row_id = db.execute(
            "INSERT INTO uploads (project_id, channel, format, file_sha256, title, status, youtube_channel_id, privacy, "
            "attempts, started_at) VALUES (?,?,?,?,?,'uploading',?,?,1,?)",
            project_id, channel.slug, fmt, f["sha"], title, identity.get("id"), PRIVACY, db.now())
    _log({"event": "start", "project": project_id, "channel": channel.slug, "format": fmt, "title": title,
          "privacy": PRIVACY, "file": f["video"].name, "sha256": f["sha"]})
    say(f"{fmt}: uploading {f['video'].name} to {channel.name} as Private...")
    try:
        media = MediaFileUpload(str(f["video"]), chunksize=CHUNK, resumable=True, mimetype="video/mp4")
        request = yt.videos().insert(part="snippet,status", body=body, media_body=media, notifySubscribers=False)
        quota.charge("videos.insert", project_id)
        resp = resumable_upload(request, sleep=sleep)
        vid = resp["id"]
        got = (resp.get("status") or {}).get("privacyStatus", PRIVACY)
        if got != PRIVACY:  # should never happen; say so loudly rather than quietly
            raise NotPrivate(f"YouTube reports video {vid} as {got}, not private. Check it in YouTube Studio now.")
    except Exception as exc:
        db.execute("UPDATE uploads SET status='failed', error=?, finished_at=? WHERE id=?", str(exc)[:2000], db.now(), row_id)
        _log({"event": "failed", "project": project_id, "channel": channel.slug, "format": fmt, "error": str(exc)[:500]})
        raise
    db.execute("UPDATE uploads SET status='uploaded', youtube_video_id=?, error=NULL WHERE id=?", vid, row_id)

    thumb_state, caps_state = "skipped", "skipped"
    if f.get("thumbnail") and fmt == "main":
        try:
            quota.charge("thumbnails.set", project_id)
            yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(f["thumbnail"]), mimetype="image/jpeg")).execute()
            thumb_state = "set"
        except Exception as exc:  # custom thumbnails need a phone-verified channel; not fatal
            thumb_state = f"failed: {str(exc)[:300]}"
    if f.get("captions"):
        try:
            quota.charge("captions.insert", project_id)
            lang = (channel.youtube or {}).get("default_language", "en")
            yt.captions().insert(part="snippet",
                                 body={"snippet": {"videoId": vid, "language": lang, "name": "English", "isDraft": False}},
                                 media_body=MediaFileUpload(str(f["captions"]), mimetype="application/octet-stream")).execute()
            caps_state = "uploaded"
        except Exception as exc:
            caps_state = f"failed: {str(exc)[:300]}"
    db.execute("UPDATE uploads SET thumbnail=?, captions=?, finished_at=? WHERE id=?", thumb_state, caps_state, db.now(), row_id)
    _log({"event": "uploaded", "project": project_id, "channel": channel.slug, "format": fmt,
          "youtube_video_id": vid, "privacy": PRIVACY, "thumbnail": thumb_state, "captions": caps_state})
    say(f"{fmt}: uploaded as Private, video ID {vid} (thumbnail {thumb_state}, captions {caps_state}).")
    return {"format": fmt, "youtube_video_id": vid, "thumbnail": thumb_state, "captions": caps_state}


def uploads(channel: str = "") -> list[dict]:
    sql = "SELECT * FROM uploads" + (" WHERE channel=?" if channel else "") + " ORDER BY id DESC"
    return db.rows(sql, *([channel] if channel else []))
