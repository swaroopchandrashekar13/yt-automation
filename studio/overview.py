"""All four channels in one list: every video the system knows about, which channel it is for, the stage it has
reached, and where to watch it once it is on YouTube.

Five sources feed it, and nothing here changes any of them:
- the production queue (the studio's three channels, from topic to finished video),
- stories made by hand that never went through the queue (the pilots, for example),
- Fatal Flaws, read from Creator OS's own API with GET requests only. The studio never acts on Fatal Flaws,
- what is already on each channel's YouTube page (studio/published.py), so videos uploaded by hand or before the
  studio show with their links too,
- the owner's own ticks for videos uploaded by hand (studio/manual.py).

Each video gets one state, so the counts add up:
  queued         a topic waiting its turn in the pool
  in_production  being researched, written, voiced, rendered or uploaded (on hold and trying again count here)
  failed         stopped after its last try and needs a person
  upload         finished and waiting for the owner to upload it by hand
  review         needs you: on YouTube as Private waiting for your review, or a Fatal Flaws video waiting for approval
  out            on YouTube: uploaded by the queue and reviewed, uploaded by hand, or found on the channel
  idle           a story that exists but isn't in production
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from . import config, creator_api, db, manual, production, published

STATES = [("in_production", "In production"), ("upload", "To upload"), ("review", "Needs you"), ("failed", "Failed"), ("out", "On YouTube"),
          ("idle", "Not in production"), ("queued", "Queued")]
STATE_NAMES = dict(STATES)

# The dashboard's colour for each channel, light and dark. The brand marks in channels/*.yaml are too close to each
# other to tell apart on a chart (Fatal Flaws' slate and Fortune and Folly's green differ by 8.7 ΔE, under the
# 15 that normal vision needs), so the dashboard uses these instead, checked with the dataviz palette validator:
# light on #ffffff passes every pair; dark on #1b2c33 passes, with colour-blind separation 6.5, so every swatch sits
# beside the channel's name. Colour follows the channel and never its place in a list.
COLOURS = {"the-unseen-years": ("#f2a600", "#c99400"), "hard-light": ("#ec4647", "#ef5a5b"),
           "fortune-and-folly": ("#00967a", "#00a888"), "fatal-flaws": ("#257de0", "#4a8fec")}
FALLBACK_COLOUR = ("#6b7b80", "#9aabb0")

FATAL_FLAWS = production.FATAL_FLAWS
YOUTUBE_ID = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
FF_ACTIVE = ("queued", "running", "paused", "awaiting_gpu", "awaiting_script")


def link(video_id: str | None, kind: str, privacy: str | None) -> dict | None:
    """Where to watch an upload, and where to manage it. Ids that don't look like YouTube's are left out."""
    if not video_id or not YOUTUBE_ID.match(str(video_id)):
        return None
    short = kind in ("short", "Short")
    return {"kind": "Short" if short else "Video", "id": video_id, "privacy": (privacy or "private").lower(),
            "watch": f"https://www.youtube.com/{'shorts/' if short else 'watch?v='}{video_id}",
            "studio": f"https://studio.youtube.com/video/{video_id}/edit"}


def _when(*values) -> str | None:
    for v in values:
        if v:
            return str(v)
    return None


def _video(**fields) -> dict:
    stage = fields.get("stage")
    index = production.STAGE_KEYS.index(stage) if stage in production.STAGE_KEYS else -1
    links = [x for x in fields.pop("links", []) if x]
    base = {"stage": stage, "stage_index": index, "stage_name": production.STAGE_NAMES.get(stage, "Not started"),
            "links": links, "on_youtube": bool(links), "note": None, "error": None, "started_at": None, "uploaded_at": None,
            "queue_id": None, "project_id": None, "run_id": None, "external": False, "status": None, "attempts": 0,
            "next_try_at": None, "ticked": False, "found_on_youtube": False, "suggest": [], "files": [], "meta": None}
    v = {**base, **fields}
    v["state_name"] = STATE_NAMES[v["state"]]
    return v


# --- the studio's three channels ------------------------------------------------------------------------

def _uploads_by_project() -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for u in db.rows("SELECT project_id, format, youtube_video_id, privacy, finished_at FROM uploads "
                     "WHERE status='uploaded' AND youtube_video_id IS NOT NULL ORDER BY id"):
        out.setdefault(u["project_id"], []).append(u)
    return out


def _queue_video(it: dict, titles: dict, ups: dict) -> dict:
    status = it["status"]
    state = {"waiting": "queued", "failed": "failed", "ready": "upload", "uploaded": "review", "reviewed": "out"}.get(status, "in_production")
    mine = ups.get(it["project_id"], []) if it["project_id"] else []
    where = {"waiting": "Waiting its turn", "ready": "Finished, ready for you to upload", "uploaded": "On YouTube as Private, waiting for your review",
             "reviewed": "Reviewed", "failed": f"Failed at {production.STAGE_NAMES[it['stage']].lower()}",
             "retrying": f"{production.STAGE_NAMES[it['stage']]}, trying again",
             "holding": f"{production.STAGE_NAMES[it['stage']]}, on hold"}.get(status, production.STAGE_NAMES[it["stage"]])
    return _video(key=f"q{it['id']}", channel=it["channel"], title=titles.get(it["project_id"]) or it["title"], state=state,
                  where=where, stage=None if status == "waiting" else it["stage"], status=status, queue_id=it["id"],
                  project_id=it["project_id"], note=it["note"], error=it["error"], attempts=it["attempts"],
                  next_try_at=it["next_try_at"], started_at=it["started_at"], uploaded_at=it["uploaded_at"],
                  angle=it.get("angle") or "", made_in="Studio",
                  links=[link(u["youtube_video_id"], u["format"], u["privacy"]) for u in mine])


def _hand_made(p: dict, ups: dict) -> dict | None:
    """A story that never went through the queue: how far it got by hand."""
    mine = ups.get(p["id"], [])
    status = p["status"]
    if status == "rejected":
        return None
    if mine or status == "published":
        state, stage, where = "out", "upload", "Uploaded by hand"
    elif status in ("queued", "generating"):
        state, stage, where = "in_production", "render", "Rendering"
    elif status == "failed":
        state, stage, where = "failed", "render", "The render failed"
    elif p["video_path"] and Path(p["video_path"]).exists():
        state, stage, where = "upload", "upload", "Finished, ready for you to upload"
    elif p["video_path"]:
        state, stage, where = "idle", "package", "Made, but its video file isn't on this computer any more"
    else:
        state, stage, where = "idle", "script", "Story written, not in production"
    finished = max((u["finished_at"] or "" for u in mine), default="") or None
    return _video(key=f"p{p['id']}", channel=p["channel"], title=p["title"], state=state, where=where, stage=stage,
                  status=status, project_id=p["id"], uploaded_at=finished, started_at=p["updated_at"], made_in="Studio",
                  links=[link(u["youtube_video_id"], u["format"], u["privacy"]) for u in mine])


def studio_videos(slugs: list[str]) -> list[dict]:
    titles = {r["id"]: r["title"] for r in db.rows("SELECT id, title FROM projects")}
    ups = _uploads_by_project()
    videos, used = [], set()
    for it in production.items("status != 'removed'"):
        if it["channel"] in slugs:
            videos.append(_queue_video(it, titles, ups))
            used.add(it["project_id"])
    for p in db.rows("SELECT id, channel, title, status, video_path, updated_at FROM projects ORDER BY id"):
        if p["channel"] in slugs and p["id"] not in used:
            v = _hand_made(p, ups)
            if v:
                videos.append(v)
    return videos


# --- Fatal Flaws, read from Creator OS ------------------------------------------------------------------

def fatal_flaws_videos() -> list[dict] | None:
    """Fatal Flaws' videos as Creator OS reports them; None when Creator OS isn't running. Only GET requests."""
    runs = creator_api.recent_runs()
    if runs is None:
        return None
    pubs = creator_api.publications() or []
    script_runs = {r["id"] for r in runs if (r.get("params") or {}).get("stop_after") == "script"}
    by_run: dict[str, list[dict]] = {}
    for p in pubs:
        if p.get("status") == "uploaded" and p.get("run_id") and p["run_id"] not in script_runs:
            by_run.setdefault(p["run_id"], []).append(p)
    stage_of = lambda r: production.CREATOR_STAGES.get(r.get("current_step") or "", "research")  # noqa: E731
    videos = []
    for r in runs:
        if r["id"] in script_runs or r.get("status") in ("cancelled", "rejected", "expired"):
            continue
        mine = sorted(by_run.pop(r["id"], []), key=lambda p: p.get("kind") != "long")
        links = [link(p.get("youtube_video_id"), p.get("kind") or "long", p.get("privacy")) for p in mine]
        status = r.get("status")
        if status in FF_ACTIVE:
            stage = stage_of(r)
            state = "in_production"
            where = production.STAGE_NAMES[stage] + (", paused" if status == "paused" else "")
        elif status == "awaiting_approval":
            state, stage, where = "review", "package", "Waiting for your approval in Creator OS"
        elif status == "failed":
            stage = stage_of(r)
            state, where = "failed", f"Failed at {production.STAGE_NAMES[stage].lower()}"
        elif links:
            state, stage, where = "out", "upload", "Uploaded by Creator OS"
        else:
            state, stage, where = "upload", "upload", "Finished in Creator OS, not uploaded"
        uploaded = max((str(p.get("updated_at") or "") for p in mine), default="") or None
        videos.append(_video(key=f"ff-{r['id']}", channel="fatal-flaws", title=r.get("title") or "A Fatal Flaws video",
                             state=state, where=where, stage=stage, status=status, run_id=r["id"], external=True,
                             note=(r.get("error") or "")[:300] or None, error=r.get("error"), started_at=r.get("created_at"),
                             uploaded_at=uploaded, made_in="Creator OS", links=links))
    # uploads from runs older than the ones Creator OS listed
    for run_id, mine in by_run.items():
        mine.sort(key=lambda p: p.get("kind") != "long")
        title = next((p.get("title") for p in mine if p.get("title")), None) or "A Fatal Flaws video"
        videos.append(_video(key=f"ff-{run_id}", channel="fatal-flaws", title=title, state="out", where="Uploaded by Creator OS",
                             stage="upload", run_id=run_id, external=True, made_in="Creator OS",
                             uploaded_at=max(str(p.get("updated_at") or "") for p in mine) or None,
                             links=[link(p.get("youtube_video_id"), p.get("kind") or "long", p.get("privacy")) for p in mine]))
    return videos


# --- the whole picture -----------------------------------------------------------------------------------

ORDER = {"failed": 0, "upload": 1, "review": 2, "in_production": 3, "idle": 4, "out": 5, "queued": 6}


def _sort_key(v: dict):
    when = v["uploaded_at"] or v["started_at"] or ""
    later_first = -datetime.fromisoformat(when.replace("Z", "+00:00")).timestamp() if _iso(when) else 0
    return (ORDER[v["state"]], -v["stage_index"] if v["state"] == "in_production" else 0,
            later_first if v["state"] in ("out", "review", "upload") else 0, v["key"] if v["state"] != "queued" else "")


def _iso(text: str) -> bool:
    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def _count(videos: list[dict]) -> dict:
    c = {k: 0 for k, _ in STATES}
    for v in videos:
        c[v["state"]] += 1
    c["on_youtube"] = sum(1 for v in videos if v["on_youtube"] or v["state"] == "out")
    c["public"] = sum(1 for v in videos if any(x["privacy"] == "public" for x in v["links"]))
    return c


def overview(now=None, summary: dict | None = None) -> dict:
    """Every channel with its counts, and every video in one list, most urgent first."""
    s = summary or production.summary(now)  # also tops up each channel's pool from its profile
    plan = {c["slug"]: c for c in s["channels"]}
    chans = config.load_channels()
    slugs = [slug for slug, ch in chans.items() if not config.is_blocked(ch.handle)]
    videos = studio_videos(slugs)
    ff = fatal_flaws_videos()
    if ff:
        videos += ff
    videos = _with_ticks(videos, manual.ticks())
    videos = _with_youtube(videos, published.videos(), slugs + [FATAL_FLAWS["slug"]])
    for v in videos:
        if v["state"] == "upload":
            v["files"], v["meta"] = _files(v.get("project_id"))
    videos.sort(key=_sort_key)
    synced = published.sync_state()
    paused = db.get_settings()["paused_channels"]
    channels = []
    for slug in slugs:
        ch = chans[slug]
        mine = [v for v in videos if v["channel"] == slug]
        p = plan.get(slug, {})
        channels.append({"slug": slug, "name": ch.name, "handle": ch.handle, "made_in": "Studio", "external": False,
                         "colour": COLOURS.get(slug, FALLBACK_COLOUR), "font": Path(ch.fonts["title"]).stem,
                         "per_week": ch.per_week, "paused": slug in paused, "reason": p.get("reason"),
                         "next_due": p.get("next_due"), "offline": False, "counts": _count(mine),
                         "stages": _stages(mine), "synced": synced.get(slug)})
    mine = [v for v in videos if v["channel"] == FATAL_FLAWS["slug"]]
    channels.append({**FATAL_FLAWS, "made_in": "Creator OS", "external": True, "colour": COLOURS["fatal-flaws"], "font": "Inter",
                     "per_week": 0, "paused": False, "reason": "Made, approved and uploaded in Creator OS", "next_due": None,
                     "offline": ff is None, "counts": _count(mine), "stages": _stages(mine),
                     "synced": synced.get(FATAL_FLAWS["slug"])})
    total = _count(videos)
    return {"on": s["on"], "stages": [{"key": k, "name": n} for k, n in production.STAGES],
            "states": [{"key": k, "name": n} for k, n in STATES], "channels": channels, "total": total, "videos": videos,
            "creator_os": "offline" if ff is None else "online", "creator_url": creator_api.base_url(),
            "to_upload": _to_upload(videos, channels), "looking": published.looking(), "by_hand": production.by_hand()}


def _stages(videos: list[dict]) -> list[dict]:
    """How many of a channel's videos in production sit at each stage."""
    counts = {k: 0 for k in production.STAGE_KEYS}
    for v in videos:
        if v["state"] == "in_production" and v["stage"] in counts:
            counts[v["stage"]] += 1
    return [{"key": k, "name": production.STAGE_NAMES[k], "count": counts[k]} for k in production.STAGE_KEYS]


# --- uploaded by hand, and what is on YouTube ---------------------------------------------------------------

def _add_links(v: dict, new: list) -> None:
    have = {x["id"] for x in v["links"]}
    for x in new:
        if x and x["id"] not in have:
            v["links"].append(x)
            have.add(x["id"])
    v["on_youtube"] = bool(v["links"])


def _with_ticks(videos: list[dict], ticks: dict) -> list[dict]:
    """The owner's ticks: a ticked video is on YouTube, with the links that were pasted in."""
    seen = set()
    for v in videos:
        t = ticks.get(v["key"])
        if not t:
            continue
        seen.add(v["key"])
        if v["state"] in ("upload", "idle", "out"):
            v.update(state="out", state_name=STATE_NAMES["out"], stage="upload", stage_index=production.STAGE_KEYS.index("upload"),
                     stage_name=production.STAGE_NAMES["upload"], where="Uploaded by you", uploaded_at=t["marked_at"])
        v["ticked"] = True
        _add_links(v, [link(t["video_id"], "video", t["privacy"]), link(t["short_id"], "short", t["privacy"])])
    for key, t in ticks.items():   # e.g. a Fatal Flaws run that Creator OS no longer lists
        if key not in seen:
            videos.append(_video(key=key, channel=t["channel"], title=t["title"], state="out", where="Uploaded by you",
                                 stage="upload", uploaded_at=t["marked_at"], external=key.startswith("ff-"), ticked=True,
                                 run_id=t["run_id"], project_id=t["project_id"], queue_id=t["queue_id"],
                                 made_in="Creator OS" if key.startswith("ff-") else "Studio",
                                 links=[link(t["video_id"], "video", t["privacy"]), link(t["short_id"], "short", t["privacy"])]))
    return videos


def _title(text: str | None) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().casefold()


def _with_youtube(videos: list[dict], found: list[dict], slugs: list[str]) -> list[dict]:
    """Adds what is on each channel's YouTube page. A video the studio already knows keeps its row and takes the
    privacy YouTube reports now; one waiting to be uploaded by hand with exactly the same title gets it as a
    suggestion; anything else gets a row of its own."""
    known = {}
    for v in videos:
        for x in v["links"]:
            known[x["id"]] = x
    waiting = {}
    for v in videos:
        if v["state"] == "upload":
            waiting.setdefault((v["channel"], _title(v["title"])), v)
    for y in found:
        if y["channel"] not in slugs:
            continue
        here = link(y["video_id"], y["kind"], y["privacy"])
        if not here:
            continue
        if y["video_id"] in known:
            known[y["video_id"]]["privacy"] = here["privacy"]
            continue
        match = waiting.get((y["channel"], _title(y["title"])))
        if match:
            match.setdefault("suggest", []).append(here)
            continue
        where = "Published" if here["privacy"] == "public" else f"On YouTube, {here['privacy']}"
        videos.append(_video(key=f"yt-{y['video_id']}", channel=y["channel"], title=y["title"], state="out", where=where,
                             stage="upload", uploaded_at=y["published_at"], external=y["channel"] == FATAL_FLAWS["slug"],
                             made_in=None, found_on_youtube=True, links=[here]))
        known[y["video_id"]] = here
    return videos


def _files(project_id: str | None) -> tuple[list[dict], dict | None]:
    """The files to upload for a finished studio video, and the title, description and tags written for it."""
    if not project_id:
        return [], None
    from .youtube import upload

    files, meta = [], None
    for f in upload._files(project_id):
        name = {"main": "Video", "short": "Short"}.get(f["format"]) or f"Short, Part {f['format'].removeprefix('part')}"
        files.append({"label": name, "path": str(f["video"])})
        if f["thumbnail"]:
            files.append({"label": f"{name} thumbnail", "path": str(f["thumbnail"])})
        if f["captions"]:
            files.append({"label": f"{name} captions", "path": str(f["captions"])})
        if f["format"] == "main" or meta is None:
            m = f["meta"]
            meta = {"title": str(m.get("title") or ""), "description": str(m.get("description") or ""),
                    "tags": ", ".join(str(t) for t in (m.get("tags") or []))}
    plan = config.OUTPUT_DIR / project_id / "release_plan.md"
    if files and plan.exists():   # a Shorts series: the days to publish on and the Related video links to set
        files.append({"label": "Release plan", "path": str(plan)})
    return files, meta


def _to_upload(videos: list[dict], channels: list[dict]) -> list[dict]:
    """The finished videos waiting for the owner to upload them, channel by channel."""
    out = []
    for c in channels:
        mine = [v for v in videos if v["channel"] == c["slug"] and v["state"] == "upload"]
        out.append({"slug": c["slug"], "name": c["name"], "videos": mine})
    return out
