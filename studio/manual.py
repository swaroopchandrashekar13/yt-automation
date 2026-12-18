"""Videos the owner uploads to YouTube by hand.

A finished video waits on the front page's "To upload" list. When it's on YouTube, the owner ticks it there and can
paste its link; the tick is kept here (the hand_uploads table) and the video moves to the published list.

Ticks for Fatal Flaws are kept here too and nowhere else: nothing is sent to Creator OS, which the studio only reads.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

from . import db, production

VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
KEY = re.compile(r"^(q\d+|p[A-Za-z0-9_.-]+|ff-[A-Za-z0-9_-]+)$")
PRIVACY = ("public", "unlisted", "private")
HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "studio.youtube.com", "youtu.be",
         "www.youtube-nocookie.com")


class BadLink(ValueError):
    pass


def video_id(text: str | None) -> str | None:
    """The video id in a pasted YouTube link (watch, Shorts, youtu.be, live, embed or YouTube Studio), or a bare id.
    None for an empty box; BadLink for anything else."""
    text = (text or "").strip()
    if not text:
        return None
    if VIDEO_ID.match(text):
        return text
    url = urlparse(text if "://" in text else "https://" + text)
    host = (url.hostname or "").lower()
    if host not in HOSTS:
        raise BadLink("That isn't a YouTube link. Paste the link from YouTube or YouTube Studio, or just the video's id.")
    parts = [p for p in url.path.split("/") if p]
    found = None
    if host == "youtu.be" and parts:
        found = parts[0]
    elif parse_qs(url.query).get("v"):
        found = parse_qs(url.query)["v"][0]
    elif len(parts) >= 2 and parts[0] in ("shorts", "live", "embed", "v", "video"):
        found = parts[1]
    if not found or not VIDEO_ID.match(found):
        raise BadLink("That link doesn't name a video. Paste the video's own link, for example youtube.com/watch?v=…")
    return found


def ticks() -> dict[str, dict]:
    return {r["key"]: r for r in db.rows("SELECT * FROM hand_uploads")}


def mark(key: str, channel: str, title: str, video: str | None = None, short: str | None = None,
         privacy: str = "public") -> dict:
    """Records that the owner uploaded a video by hand. Ticking again keeps the earlier links unless new ones are given."""
    key, channel, title = str(key or ""), str(channel or ""), str(title or "").strip()
    if not KEY.match(key):
        raise ValueError("That isn't a video on the front page.")
    privacy = (privacy or "public").lower()
    if privacy not in PRIVACY:
        raise ValueError("Pick public, unlisted or private.")
    vid, sid = video_id(video), video_id(short)
    queue_id = project_id = run_id = None
    if key.startswith("q"):
        it = production.item(int(key[1:]))
        if not it:
            raise ValueError("That video isn't in the queue any more.")
        production.mark_uploaded(it["id"])
        queue_id, project_id, channel = it["id"], it["project_id"], it["channel"]
        title = title or it["title"]
    elif key.startswith("p"):
        p = db.row("SELECT id, channel, title FROM projects WHERE id=?", key[1:])
        if not p:
            raise ValueError("That story isn't in the studio any more.")
        project_id, channel, title = p["id"], p["channel"], title or p["title"]
    else:
        run_id = key[3:]
        if channel != "fatal-flaws":
            raise ValueError("That isn't a Fatal Flaws video.")
    if not channel or not title:
        raise ValueError("The video needs its channel and title.")
    old = db.row("SELECT * FROM hand_uploads WHERE key=?", key) or {}
    db.execute("INSERT OR REPLACE INTO hand_uploads (key, channel, title, queue_id, project_id, run_id, video_id, short_id, "
               "privacy, marked_at) VALUES (?,?,?,?,?,?,?,?,?,?)", key, channel, title[:300], queue_id, project_id, run_id,
               vid or old.get("video_id"), sid or old.get("short_id"), privacy, old.get("marked_at") or db.now())
    return db.row("SELECT * FROM hand_uploads WHERE key=?", key)


def unmark(key: str) -> None:
    """Takes a tick back: the video goes back on the "To upload" list."""
    tick = db.row("SELECT * FROM hand_uploads WHERE key=?", str(key or ""))
    if not tick:
        raise ValueError("That video wasn't marked as uploaded.")
    db.execute("DELETE FROM hand_uploads WHERE key=?", tick["key"])
    if tick["queue_id"]:
        production.unmark_uploaded(tick["queue_id"])
