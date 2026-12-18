"""What is already on each channel's YouTube page, with links, including videos uploaded by hand or before the studio.

Two ways to read a channel, both read only:
- A connected studio channel (python -m studio connect <slug>) is read through YouTube's API with its own sign-in:
  every upload, private and unlisted ones too. It costs a few quota units per look.
- Any other channel, Fatal Flaws included, is read from its public feed: public videos only, the latest 15. Its
  channel id comes from the channel's profile (youtube.channel_id), from the sign-in, from Creator OS (a GET request)
  or from the channel's public page. The studio never uses a Fatal Flaws sign-in.

The answers are kept in the youtube_videos table and looked at again every half hour while the front page is open.
"""
from __future__ import annotations

import re
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

from . import config, creator_api, db

FEED = "https://www.youtube.com/feeds/videos.xml?channel_id={}"
CHANNEL_ID = re.compile(r"^UC[A-Za-z0-9_-]{22}$")
VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
PAGE_ID = re.compile(r'"(?:externalId|channelId)":"(UC[A-Za-z0-9_-]{22})"')
CANONICAL = re.compile(r'<link rel="canonical" href="https://www\.youtube\.com/channel/(UC[A-Za-z0-9_-]{22})"')
NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
      "media": "http://search.yahoo.com/mrss/"}
EVERY = timedelta(minutes=30)
MAX_PAGES = 10            # 500 videos per channel
SHORT_SECONDS = 180

FATAL_FLAWS = {"slug": "fatal-flaws", "name": "Fatal Flaws", "handle": "@fatalflawsdocs"}


def _get(url: str, timeout: float = 15) -> str:
    import httpx

    r = httpx.get(url, timeout=timeout, follow_redirects=True, headers={"User-Agent": "creator-studio"})
    r.raise_for_status()
    return r.text


# --- which channel ------------------------------------------------------------------------------

def channels() -> list[dict]:
    """The four channels to read: the studio's own (never a blocked one) and Fatal Flaws."""
    out = []
    for slug, ch in config.load_channels().items():
        if not config.is_blocked(ch.handle):
            out.append({"slug": slug, "name": ch.name, "handle": ch.handle,
                        "channel_id": (ch.youtube or {}).get("channel_id"), "studio": True})
    return out + [{**FATAL_FLAWS, "channel_id": None, "studio": False}]


def _signed_in(slug: str) -> dict | None:
    """The YouTube channel a studio channel's sign-in is for, without using the sign-in."""
    import json

    from .youtube import auth

    path = auth.token_file(slug)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("_channel") or None
    except (OSError, ValueError):
        return None


def channel_id(c: dict, get=_get) -> str | None:
    """A channel's YouTube id (UC…): from its profile, its sign-in, Creator OS for Fatal Flaws, or its public page."""
    if c.get("channel_id") and CHANNEL_ID.match(str(c["channel_id"])):
        return c["channel_id"]
    if c["studio"]:
        me = _signed_in(c["slug"]) or {}
        if CHANNEL_ID.match(str(me.get("id") or "")):
            return me["id"]
    else:
        try:
            st = creator_api.call("GET", "/api/youtube/status", timeout=5) or {}
            cid = str(((st.get("channel") or {}).get("id")) or "")
            if CHANNEL_ID.match(cid):
                return cid
        except (creator_api.Unavailable, creator_api.Refused):
            pass
    handle = str(c.get("handle") or "").lstrip("@")
    if not re.match(r"^[A-Za-z0-9._-]{3,100}$", handle):
        return None
    page = get(f"https://www.youtube.com/@{handle}")
    found = CANONICAL.search(page) or PAGE_ID.search(page)
    return found.group(1) if found else None


# --- reading ------------------------------------------------------------------------------------

def _seconds(duration: str) -> int | None:
    m = re.match(r"^P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", duration or "")
    if not m:
        return None
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return ((d * 24 + h) * 60 + mi) * 60 + s


def from_api(slug: str, build=None) -> list[dict]:
    """Every upload on a connected studio channel, as its owner sees it."""
    from .youtube import auth, quota

    yt = auth.client(slug, build=build)   # refuses a sign-in for a channel the studio must never touch
    quota.charge("channels.list")
    found = yt.channels().list(part="contentDetails", mine=True).execute().get("items") or []
    if not found:
        return []
    playlist = found[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, token = [], None
    for _ in range(MAX_PAGES):
        quota.charge("playlistItems.list")
        page = yt.playlistItems().list(part="contentDetails", playlistId=playlist, maxResults=50,
                                       **({"pageToken": token} if token else {})).execute()
        ids += [i["contentDetails"]["videoId"] for i in page.get("items", [])]
        token = page.get("nextPageToken")
        if not token:
            break
    out = []
    for start in range(0, len(ids), 50):
        quota.charge("videos.list")
        res = yt.videos().list(part="snippet,status,contentDetails", id=",".join(ids[start:start + 50])).execute()
        for v in res.get("items", []):
            secs = _seconds((v.get("contentDetails") or {}).get("duration", ""))
            out.append({"video_id": v["id"], "title": v["snippet"]["title"], "published_at": v["snippet"].get("publishedAt"),
                        "privacy": (v.get("status") or {}).get("privacyStatus", "private"),
                        "kind": "short" if secs is not None and secs <= SHORT_SECONDS else "video"})
    return out


def from_feed(cid: str, get=_get) -> list[dict]:
    """A channel's latest public videos from its public feed."""
    root = ET.fromstring(get(FEED.format(cid)))
    out = []
    for e in root.findall("a:entry", NS):
        vid = (e.findtext("yt:videoId", "", NS) or "").strip()
        if not VIDEO_ID.match(vid):
            continue
        href = next((x.get("href", "") for x in e.findall("a:link", NS) if x.get("rel") == "alternate"), "")
        out.append({"video_id": vid, "title": (e.findtext("a:title", "", NS) or "").strip() or "A video",
                    "published_at": e.findtext("a:published", None, NS), "privacy": "public",
                    "kind": "short" if "/shorts/" in href else "video"})
    return out


def _store(slug: str, cid: str | None, source: str, found: list[dict]) -> None:
    now = db.now()
    with db.connect() as con:
        if source == "api":   # the whole list: a video that's gone from it was deleted on YouTube
            con.execute("DELETE FROM youtube_videos WHERE channel=?", (slug,))
        for v in found:
            con.execute("INSERT OR REPLACE INTO youtube_videos (video_id, channel, title, kind, privacy, published_at, source, "
                        "seen_at) VALUES (?,?,?,?,?,?,?,?)", (v["video_id"], slug, v["title"][:300], v["kind"],
                                                             v["privacy"], v["published_at"], source, now))
        con.execute("INSERT OR REPLACE INTO youtube_sync (channel, channel_id, source, fetched_at, count, error) "
                    "VALUES (?,?,?,?,?,NULL)", (slug, cid, source, now, len(found)))


def _failed(slug: str, error: str) -> None:
    with db.connect() as con:
        con.execute("INSERT INTO youtube_sync (channel, fetched_at, error) VALUES (?,?,?) ON CONFLICT(channel) "
                    "DO UPDATE SET fetched_at=excluded.fetched_at, error=excluded.error", (slug, db.now(), error[:300]))


def refresh_channel(c: dict, get=_get, build=None) -> dict:
    from .youtube import auth

    try:
        if c["studio"] and auth.token_file(c["slug"]).exists():
            try:
                found = from_api(c["slug"], build=build)
                cid = (_signed_in(c["slug"]) or {}).get("id")
                _store(c["slug"], cid, "api", found)
                return {"channel": c["slug"], "source": "api", "count": len(found)}
            except auth.WrongChannel:
                raise
            except Exception:  # noqa: BLE001 - an expired sign-in: the public feed still shows the public videos
                pass
        cid = channel_id(c, get=get)
        if not cid:
            raise LookupError(f"Couldn't find {c['name']}'s YouTube channel. Add its id (UC…) as youtube.channel_id in its profile.")
        found = from_feed(cid, get=get)
        _store(c["slug"], cid, "feed", found)
        return {"channel": c["slug"], "source": "feed", "count": len(found)}
    except Exception as exc:  # noqa: BLE001 - one channel's problem never stops the others
        reason = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
        _failed(c["slug"], reason)
        return {"channel": c["slug"], "error": reason}


def refresh(get=_get, build=None) -> list[dict]:
    return [refresh_channel(c, get=get, build=build) for c in channels()]


_thread: threading.Thread | None = None
_lock = threading.Lock()
_asked = {"at": 0.0}


def stale(now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    seen = {r["channel"]: r["fetched_at"] for r in db.rows("SELECT channel, fetched_at FROM youtube_sync")}
    for c in channels():
        at = seen.get(c["slug"])
        if not at or datetime.fromisoformat(at) + EVERY <= now:
            return True
    return False


def refresh_soon(force: bool = False) -> bool:
    """Looks at the channels again in the background when the last look is half an hour old (or when asked).
    Returns True if a look started."""
    global _thread
    with _lock:
        if _thread and _thread.is_alive():
            return False
        if not force and (time.monotonic() - _asked["at"] < 60 or not stale()):
            return False
        _asked["at"] = time.monotonic()
        _thread = threading.Thread(target=refresh, daemon=True, name="youtube-published")
        _thread.start()
        return True


def looking() -> bool:
    return bool(_thread and _thread.is_alive())


def videos() -> list[dict]:
    return db.rows("SELECT * FROM youtube_videos ORDER BY published_at DESC")


def sync_state() -> dict[str, dict]:
    return {r["channel"]: r for r in db.rows("SELECT * FROM youtube_sync")}
