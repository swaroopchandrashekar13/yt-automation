"""Series playlists: every full video goes into the playlist for its kind of failure (bridges, dams, space...).

A playlist keeps a viewer on the channel (YouTube plays the next one) and gives search and suggested videos a series to
show. The playlists are made on the channel the first time a video needs one; their ids and the videos already added are
kept in the settings table, so nothing is added twice and quota is spent only on real changes (about 50 units each)."""
from __future__ import annotations

import re

from ..db import Setting, session
from ..logging_setup import get_logger

log = get_logger("playlists")
KEY = "youtube:playlists"

# (playlist title, description, words that put a video in it); the first match wins, so the narrow series come first
SERIES = [
    ("Space Disasters", "Rockets, shuttles, probes and telescopes: the engineering flaws behind space failures.",
     r"shuttle|apollo|rocket|orbiter|probe|hubble|ariane|spacecraft|satellite|launch|nasa|space"),
    ("Dam Failures", "Dams that failed and the flaw behind each one.", r"\bdams?\b|reservoir|levee|spillway"),
    ("Bridge Collapses", "Bridges that fell, and the design or construction flaw that brought each one down.", r"bridges?\b|eyebar|span"),
    ("Aviation Disasters", "Aircraft accidents traced to an engineering flaw.", r"airliner|aircraft|comet|flight\b|jet\b|plane"),
    ("Building Collapses", "Towers, walkways and buildings that failed, and why.", r"tower|building|walkway|skyscraper|hotel|block|roof|stadium|citicorp"),
    ("Deadly Machines and Software", "When machines and software trusted the wrong thing.", r"software|radiation|therac|machine|computer|code|overflow"),
]
OTHER = ("Engineering Investigations", "How investigators traced a disaster to its flaw.")


def series_for(text: str) -> tuple[str, str]:
    for title, desc, pattern in SERIES:
        if re.search(pattern, text, re.I):
            return title, desc
    return OTHER


def _state() -> dict:
    with session() as s:
        rec = s.get(Setting, KEY)
        return dict(rec.value) if rec else {"ids": {}, "added": {}}


def _save(state: dict) -> None:
    with session() as s:
        rec = s.get(Setting, KEY)
        if rec:
            rec.value = state
        else:
            s.add(Setting(key=KEY, value=state))


def _find(yt, title: str) -> str | None:
    req = yt.playlists().list(part="snippet", mine=True, maxResults=50)
    while req is not None:
        res = req.execute()
        for p in res.get("items", []):
            if p["snippet"]["title"] == title:
                return p["id"]
        req = yt.playlists().list_next(req, res)
    return None


def add_to_series(youtube_video_id: str, text: str, yt=None) -> str:
    """Put a full video in its series playlist, making the playlist if needed. Best effort: returns what happened and
    never raises, because a playlist must never hold up an upload."""
    from .client import youtube

    title, desc = series_for(text)
    state = _state()
    if youtube_video_id in state["added"].get(title, []):
        return f"already in {title}"
    try:
        yt = yt or youtube()
        pid = state["ids"].get(title) or _find(yt, title)
        if not pid:
            pid = yt.playlists().insert(part="snippet,status", body={"snippet": {"title": title, "description": desc},
                                                                     "status": {"privacyStatus": "public"}}).execute()["id"]
        state["ids"][title] = pid
        yt.playlistItems().insert(part="snippet", body={"snippet": {"playlistId": pid, "resourceId": {"kind": "youtube#video", "videoId": youtube_video_id}}}).execute()
        state["added"].setdefault(title, []).append(youtube_video_id)
        _save(state)
        return f"added to {title}"
    except Exception as e:  # noqa: BLE001
        _save(state)
        log.warning("playlist not updated", extra={"data": {"video": youtube_video_id, "playlist": title, "error": str(e)[:300]}})
        return f"failed: {str(e)[:200]}"
