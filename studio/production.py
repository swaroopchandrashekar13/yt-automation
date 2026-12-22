"""Continuous production: moves every channel's stories from its topic pool to a Private upload.

    research -> fact-check -> script                       Creator OS, over its API (one run at a time)
    voice -> visuals -> render -> thumbnail -> package     this studio's render queue (one at a time)
    upload                                                 always Private, channels taking turns

Everything is in the `queue` table, so nothing is lost when the app or the computer stops: on the next
start each story carries on from the stage it had reached. `tick()` does one pass and returns at once;
a thread in the dashboard calls it every few seconds.

A problem is one of two things. Something a retry may fix counts as an attempt and is tried again later,
up to MAX_ATTEMPTS. Something only time or you can fix (today's quota, a channel that isn't connected,
Creator OS not running, a plan's usage limit) puts the story on hold with the reason, uses no attempt,
and clears by itself when the cause is gone.

Nothing here can publish. Uploads go through youtube/upload.py, which only sends Private videos, only to
the channel the story belongs to, and never to Fatal Flaws.
"""
from __future__ import annotations

import re
import threading
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from . import config, creator_api, db, pipeline
from .stages import voice

STAGES = [("research", "Research"), ("fact_check", "Fact-check"), ("script", "Script"), ("voice", "Voice"), ("visuals", "Visuals"),
          ("render", "Render"), ("thumbnail", "Thumbnail"), ("package", "Package"), ("upload", "Upload")]
STAGE_KEYS = [k for k, _ in STAGES]
STAGE_NAMES = dict(STAGES)
WRITING = STAGE_KEYS[:3]

# Creator OS's steps and the studio's render steps, as the stages shown on the dashboard.
CREATOR_STEPS = {"discover_topic": "research", "research": "research", "fact_check": "fact_check", "write_script": "script",
                 "storyboard": "script", "quality_gate": "script", "quality_failed": "script", "script_ready": "script", "done": "script"}
RENDER_STEPS = {"check": "voice", "voice": "voice", "frames": "visuals", "captions": "visuals", "motion": "visuals",
                "assemble": "render", "short": "render", "thumbnail": "thumbnail", "package": "package"}

ACTIVE = ("running", "retrying", "holding")
MAX_ATTEMPTS = 3
RETRY_MINUTES = (2, 15, 60)
HOLD_MINUTES = 5
CLOSED = "Stopped when the app closed"   # what the dashboard writes on renders cut off by a restart


class Permanent(RuntimeError):
    """A retry would end the same way; it needs a person."""


class Hold(RuntimeError):
    """Nothing is wrong with the story; it has to wait. until: when to look again (default: in a few minutes)."""

    def __init__(self, reason: str, until: datetime | None = None):
        super().__init__(reason)
        self.until = until


# --- time -----------------------------------------------------------------------

def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def stamp(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat(timespec="seconds")


def quota_reset(now: datetime) -> datetime:
    """Just after the next midnight Pacific, when YouTube's daily quota starts again."""
    from zoneinfo import ZoneInfo

    local = now.astimezone(ZoneInfo("America/Los_Angeles"))
    return (local + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0).astimezone(timezone.utc)


# --- rows ------------------------------------------------------------------------

def items(where: str = "1=1", *args) -> list[dict]:
    return db.rows(f"SELECT * FROM queue WHERE {where} ORDER BY position, id", *args)


def item(item_id: int) -> dict | None:
    return db.row("SELECT * FROM queue WHERE id=?", item_id)


def update(item_id: int, **fields) -> None:
    fields["updated_at"] = db.now()
    db.execute(f"UPDATE queue SET {', '.join(f'{k}=?' for k in fields)} WHERE id=?", *fields.values(), item_id)


def log(item_id: int | None, text: str) -> None:
    db.execute("INSERT INTO queue_log (item_id, at, text) VALUES (?,?,?)", item_id, db.now(), text)


def key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:80]


def _insert(channel: str, title: str, angle: str, source: str, stage: str, topic_key: str, position: float,
            project_id: str | None = None) -> int:
    now = db.now()
    return db.execute("INSERT OR IGNORE INTO queue (channel, topic_key, title, angle, source, position, stage, project_id, created_at, "
                      "updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      channel, topic_key, title, angle, source, position, stage, project_id, now, now)


def sync_topics() -> None:
    """The waiting line follows each profile's topic pool: new topics join it, removed ones that haven't started leave it."""
    for slug, ch in config.load_channels().items():
        if config.is_blocked(ch.handle):
            continue
        have = {r["topic_key"]: r for r in items("channel=?", slug)}
        pool = set()
        for n, topic in enumerate(ch.topics or []):
            if not isinstance(topic, dict) or not str(topic.get("title") or "").strip():
                continue
            title, angle = str(topic["title"]).strip(), str(topic.get("angle") or "").strip()
            k, position = key(title), 100 + n
            pool.add(k)
            if k not in have:
                _insert(slug, title, angle, "pool", "research", k, position)
            elif (have[k]["status"], have[k]["source"]) == ("waiting", "pool") and (have[k]["angle"], have[k]["position"]) != (angle, position):
                update(have[k]["id"], angle=angle, position=position)
        for k, r in have.items():
            if r["source"] == "pool" and r["status"] == "waiting" and k not in pool:
                db.execute("DELETE FROM queue WHERE id=?", r["id"])


def _channel(slug: str) -> config.Channel:
    ch = config.load_channels().get(slug)
    if ch is None:
        raise ValueError(f"No channel named {slug!r}.")
    if config.is_blocked(ch.handle):
        raise ValueError(f"{ch.handle} is a channel this studio must never touch.")
    return ch


def _front(channel: str) -> float:
    """After other items you added, before the topic pool."""
    last = db.row("SELECT MAX(position) AS p FROM queue WHERE channel=? AND position < 100 AND status='waiting'", channel)["p"]
    return min(99.0, (last or 0) + 0.01)


def add_topic(channel: str, title: str, angle: str = "") -> int:
    """A topic you typed in. It goes ahead of the pool."""
    _channel(channel)
    title = " ".join(title.split())[:150]
    if not key(title):
        raise ValueError("Give the topic a title.")
    if db.row("SELECT id FROM queue WHERE channel=? AND topic_key=?", channel, key(title)):
        raise ValueError("That topic has already been in this channel's queue.")
    new = _insert(channel, title, " ".join(angle.split())[:300], "added", "research", key(title), _front(channel))
    log(new, "Added to the queue")
    return new


def add_story(project_id: str) -> int:
    """An existing story (projects/<id>/story.yaml): it skips research and starts at the voice stage."""
    p = db.row("SELECT * FROM projects WHERE id=?", project_id)
    if not p:
        raise ValueError(f"No story named {project_id!r}.")
    _channel(p["channel"])
    if db.row("SELECT id FROM queue WHERE project_id=?", project_id):
        raise ValueError("That story has already been in the queue.")
    new = _insert(p["channel"], p["title"], "", "story", "voice", f"story:{project_id}", _front(p["channel"]), project_id)
    log(new, "Story added to the queue")
    return new


# --- starting new videos ------------------------------------------------------------

def channel_state(ch: config.Channel, now: datetime | None = None) -> dict:
    """Why a channel would or wouldn't start its next video now. `reason` is None when it can."""
    now = now or utcnow()
    rows = items("channel=?", ch.slug)
    waiting = [r for r in rows if r["status"] == "waiting"]
    # Finished videos that wait to be uploaded (by the studio, or by you from the "To upload" list as 'ready') don't stop
    # the next one being made; they count, with the uploaded ones, towards max_waiting_review.
    making = [r for r in rows if r["status"] in ACTIVE and r["stage"] != "upload"]
    review = [r for r in rows if r["status"] in ("uploaded", "ready") or (r["status"] in ACTIVE and r["stage"] == "upload")]
    started = max((r["started_at"] for r in rows if r["started_at"]), default=None)
    problems = config.validate_channel(ch) + config.lookalikes(config.load_channels()).get(ch.slug, [])
    due = now
    reason = None
    if problems:
        reason = "Profile needs fixing: " + "; ".join(problems)
    elif ch.slug in db.get_settings()["paused_channels"]:
        reason = "Paused"
    else:
        if started:
            due = datetime.fromisoformat(started) + timedelta(days=7 / ch.per_week)
        if making:
            reason = "One video at a time"
        elif len(review) >= ch.max_waiting_review:
            reason = (f"{len(review)} finished videos are waiting for your review or to be uploaded; "
                      "the next one starts when you've dealt with one")
        elif not waiting:
            reason = "The topic pool is empty: add a topic here or in the channel's profile"
        elif due > now:
            reason = "On schedule"
    return {"reason": reason, "next_due": stamp(due), "next_title": waiting[0]["title"] if waiting else None}


def start_item(item_id: int, why: str) -> None:
    update(item_id, status="running", started_at=db.now(), attempts=0, next_try_at=None, note=None, error=None)
    log(item_id, why)


def start_due(now: datetime) -> None:
    for slug, ch in config.load_channels().items():
        if config.is_blocked(ch.handle) or channel_state(ch, now)["reason"]:
            continue
        start_item(items("channel=? AND status='waiting'", slug)[0]["id"], f"Started (this channel makes {ch.per_week:g} a week)")


# --- outcomes ---------------------------------------------------------------------

def _first_line(exc) -> str:
    return (str(exc).strip().splitlines() or [type(exc).__name__])[0][:400]


def _record(it: dict, exc: BaseException, now: datetime) -> None:
    """Turns whatever went wrong into a hold, a retry or a failure."""
    reason = _first_line(exc)
    if isinstance(exc, Hold):
        if it["status"] != "holding" or it["note"] != reason:
            log(it["id"], f"On hold: {reason}")
        update(it["id"], status="holding", note=reason, next_try_at=stamp(exc.until or now + timedelta(minutes=HOLD_MINUTES)))
        return
    attempts = it["attempts"] + 1
    stage, detail = STAGE_NAMES[it["stage"]], "".join(traceback.format_exception_only(exc)).strip()[:4000]
    if isinstance(exc, Permanent) or attempts >= MAX_ATTEMPTS:
        log(it["id"], f"{stage} failed: {reason}")
        update(it["id"], status="failed", attempts=attempts, error=detail, note=reason, next_try_at=None)
        return
    wait = RETRY_MINUTES[min(attempts, len(RETRY_MINUTES)) - 1]
    log(it["id"], f"{stage} failed (try {attempts} of {MAX_ATTEMPTS}), trying again in {wait} minutes: {reason}")
    update(it["id"], status="retrying", attempts=attempts, error=detail, note=reason, next_try_at=stamp(now + timedelta(minutes=wait)))


def _advance(it: dict, stage: str, **fields) -> None:
    """Moves a story on and clears any wait. Attempts start again only when the caller says so (attempts=0): a render
    that always fails in the same place passes through its earlier stages again on every try."""
    if stage != it["stage"]:
        log(it["id"], STAGE_NAMES[stage])
    elif it["status"] == "running" and not fields:
        return
    update(it["id"], **{"stage": stage, "status": "running", "note": None, "next_try_at": None, **fields})


def _ready(it: dict, now: datetime) -> bool:
    return it["status"] == "running" or not it["next_try_at"] or it["next_try_at"] <= stamp(now)


# --- research, fact-check, script ------------------------------------------------------

NEEDS_A_PERSON = ("was already produced",)
THIN_RESEARCH = ("claims survived fact-checking", "script too short")
NOBODY_TO_ASK = "that can search the web is set up"   # Claude Code and Codex are signed out: every topic would fail the same way


def channel_brief(ch: config.Channel) -> dict:
    """What Creator OS is told about the channel it writes for."""
    brief = {"slug": ch.slug, "name": ch.name, "handle": ch.handle, "words": ch.words,
             **{k: " ".join(str(v).split()) for k, v in ch.script.items() if v}}
    if ch.series_cut:   # 12-20 minute episodes with a three-part Shorts series, in this channel's own words
        ep = ch.episode
        brief["episode"] = {"format": "series", **{k: ep[k] for k in ("wedge", "parts", "series") if ep.get(k)}}
    return brief


def _write(it: dict, now: datetime) -> None:
    ch = _channel(it["channel"])
    try:
        run = creator_api.run(it["run_id"]) if it["run_id"] else None
        if run is None or (run["status"] == "cancelled" and it["status"] == "retrying"):
            rid = creator_api.start(f"studio-{it['id']}-{it['topic_key']}", it["title"], it["angle"], channel_brief(ch))
            _advance(it, "research", run_id=rid)
            return
        if run["status"] == "failed" and it["status"] in ("retrying", "holding"):
            creator_api.resume(it["run_id"])   # carries on at the step that failed
            _advance(it, it["stage"])
            return
    except creator_api.Unavailable as exc:
        raise Hold(str(exc), now + timedelta(minutes=1)) from exc
    except creator_api.Refused as exc:
        raise Permanent(f"Creator OS refused this: {exc}") from exc
    status, stage = run["status"], CREATOR_STEPS.get(run.get("current_step") or "", it["stage"])
    if status == "completed":
        _advance(it, "voice", project_id=_import(it, ch), attempts=0, error=None)
        return
    if status in ("failed", "paused") and stage != it["stage"]:
        _advance(it, stage)
    if status == "failed":
        error = run.get("error") or "Creator OS stopped without saying why"
        if NOBODY_TO_ASK in error:
            raise Hold("Creator OS has no signed-in Claude Code or Codex to research with. Open a terminal, run claude, and sign in "
                       "with /login.", now + timedelta(minutes=30))
        if any(s in error for s in THIN_RESEARCH):
            if it["attempts"]:
                raise Permanent(f"{error} Two rounds of research didn't find enough. Try a different topic or angle.")
            creator_api.cancel(it["run_id"])   # checking the same research again would end the same way: look for better sources once
            update(it["id"], run_id=None, stage="research")
            raise RuntimeError("Too few facts for a full story, so it's researched again from the start.")
        raise (Permanent if any(s in error for s in NEEDS_A_PERSON) else RuntimeError)(error)
    if status == "cancelled":
        raise Permanent("The run was cancelled in Creator OS.")
    if status == "paused":
        raise Hold(run.get("error") or "Paused in Creator OS. Resume it there.")
    if status == "awaiting_script":
        raise Hold("Creator OS is waiting for a script from your chat assistant.")
    _advance(it, stage)


def _import(it: dict, ch: config.Channel) -> str:
    """The finished script becomes projects/<id>/story.yaml, in the channel's own wording."""
    from .creator_os import import_story

    sid = f"{key(it['title'])[:48].strip('-')}-{it['id']}"
    path = config.PROJECTS_DIR / sid / "story.yaml"
    if not path.exists():   # it exists when a restart came right after the import
        try:
            path = import_story(it["run_id"], it["channel"], sid)
        except SystemExit as exc:
            raise RuntimeError(str(exc)) from exc
        try:
            channel_wording(path, ch)
        except Exception:
            path.unlink()   # or the next try would take the half-finished story for a finished one
            raise
    pipeline.sync_projects()
    return sid


def channel_wording(path: Path, ch: config.Channel) -> None:
    """Chapter cards and the closing line, worded the way this channel does it."""
    text = path.read_text(encoding="utf-8")
    head = "".join(line + "\n" for line in text.splitlines() if line.startswith("#"))
    story = yaml.safe_load(text)
    n = 0
    for scene in story["scenes"]:
        if scene["kind"] == "chapter":
            n += 1
            if ch.wording.get("chapter_label"):
                scene["label"] = str(ch.wording["chapter_label"]).format(n=n)
        elif scene["kind"] == "end" and not scene.get("short_only") and ch.wording.get("sign_off"):
            scene["narration"] = ch.wording["sign_off"]
    path.write_text(head + yaml.safe_dump(story, sort_keys=False, allow_unicode=True, width=110), encoding="utf-8")


# --- voice, visuals, render, thumbnail, package --------------------------------------------

def _make(it: dict, now: datetime) -> None:
    ch, pid = _channel(it["channel"]), it["project_id"]
    job = db.row("SELECT * FROM jobs WHERE id=?", it["job_id"]) if it["job_id"] else None
    if job and job["status"] in ("queued", "running"):
        _advance(it, RENDER_STEPS.get(job["stage"] or "", it["stage"]))
        return
    if job and job["status"] == "done":
        _advance(it, "upload", job_id=None, attempts=0, error=None)
        return
    if job and job["status"] == "failed":
        _advance(it, RENDER_STEPS.get(job["stage"] or "", it["stage"]), job_id=None)
        if not (job["error"] or "").startswith(CLOSED):   # cut off by a restart: start it again, it isn't the story's fault
            raise RuntimeError((job["error"] or "The render stopped").split("\n\n")[0])
    if ch.voice.get("engine", "kokoro") == "kokoro" and voice.pick_engine("kokoro") != "kokoro":
        raise Hold("The Kokoro voice isn't installed, and a video shouldn't go out with the robotic draft voice. Run: python -m studio setup")
    errors = [i for i in pipeline.check(pid) if i["level"] == "error"]
    if errors:
        raise Permanent("The story needs fixing before it can be made: "
                        + "; ".join((f"scene {i['scene']}: " if i["scene"] else "") + i["message"] for i in errors[:4]))
    _advance(it, "voice", job_id=pipeline.start_background(pid))


# --- upload ------------------------------------------------------------------------

_upload_thread: threading.Thread | None = None


def uploading() -> bool:
    return _upload_thread is not None and _upload_thread.is_alive()


def next_upload(now: datetime) -> dict | None:
    """The next story to upload: the channel with the fewest uploads today goes first, then the one that waited longest
    since its last upload. One busy channel can't use up the day's quota while the others wait."""
    from .youtube import quota

    paused = db.get_settings()["paused_channels"]
    ready = [r for r in items("stage='upload' AND status IN ('running','retrying','holding')") if _ready(r, now) and r["channel"] not in paused]
    if not ready:
        return None
    day, today, last = quota.pacific_day(now), {}, {}
    for u in db.rows("SELECT channel, started_at FROM uploads WHERE status='uploaded'"):
        if quota.pacific_day(datetime.fromisoformat(u["started_at"])) == day:
            today[u["channel"]] = today.get(u["channel"], 0) + 1
        last[u["channel"]] = max(last.get(u["channel"], ""), u["started_at"])
    return min(ready, key=lambda r: (today.get(r["channel"], 0), last.get(r["channel"], ""), r["position"], r["id"]))


def _upload(it: dict, now: datetime) -> None:
    from .youtube import auth, quota, upload

    ch = _channel(it["channel"])
    decided = (db.row("SELECT status FROM projects WHERE id=?", it["project_id"]) or {}).get("status")
    if decided == "rejected":
        raise Permanent("You rejected this video, so it wasn't uploaded.")
    if decided == "changes_requested":
        raise Hold("You asked for changes. It goes up after you've edited the story and made the video again.", now + timedelta(minutes=1))
    if decided in ("queued", "generating"):
        raise Hold("It's being made again first.", now + timedelta(minutes=1))
    if not auth.token_file(ch.slug).exists():
        raise Hold(f"{ch.name} isn't connected to YouTube yet. Run: python -m studio connect {ch.slug}", now + timedelta(seconds=30))
    try:
        results = upload.upload_project(it["project_id"], say=lambda m: log(it["id"], m))
    except quota.QuotaExceeded as exc:
        raise Hold(f"{_first_line(exc)} This one goes up after that.", quota_reset(now)) from exc
    except auth.NotConnected as exc:
        raise Hold(str(exc)) from exc
    except (auth.WrongChannel, upload.NotPrivate) as exc:
        raise Permanent(str(exc)) from exc
    ids = ", ".join(r["youtube_video_id"] for r in results)
    freed = tidy(it["project_id"])
    update(it["id"], status="uploaded", uploaded_at=db.now(), attempts=0, note=None, error=None, next_try_at=None)
    log(it["id"], f"Uploaded to {ch.name} as Private ({ids}). It's yours to review and publish in YouTube Studio."
        + (f" Freed {freed / 1e9:.1f} GB of working files." if freed > 50e6 else ""))


def by_hand() -> bool:
    return bool(db.get_settings().get("upload_by_hand", True))


def hand_over(now: datetime) -> None:
    """When the owner uploads by hand, a finished video waits on the front page's "To upload" list as 'ready'. That
    isn't one of the busy states, so the channel's next video starts on schedule instead of waiting behind it. When
    uploading by hand is turned off, those videos go back to the queue's own uploads."""
    if by_hand():
        for it in items("stage='upload' AND status IN ('running','retrying','holding')"):
            update(it["id"], status="ready", attempts=0, note=None, error=None, next_try_at=None)
            log(it["id"], "Finished. It's ready for you to upload by hand")
    else:
        for it in items("status='ready'"):
            update(it["id"], status="running", note=None, next_try_at=None)
            log(it["id"], "Uploading by hand is off, so the queue uploads it as Private")


def mark_uploaded(item_id: int) -> None:
    """The owner uploaded a finished video by hand. It's done: the working files go, as after the queue's own upload."""
    it = item(item_id)
    if not it or it["status"] not in ("ready", "reviewed", "uploaded"):
        raise ValueError("Only a finished video can be marked as uploaded.")
    if it["status"] == "ready":
        freed = tidy(it["project_id"]) if it["project_id"] else 0
        update(item_id, status="reviewed", uploaded_at=db.now(), note=None)
        log(item_id, "You uploaded it by hand" + (f". Freed {freed / 1e9:.1f} GB of working files." if freed > 50e6 else ""))


def unmark_uploaded(item_id: int) -> None:
    """Undoes a tick: the video goes back on the "To upload" list."""
    it = item(item_id)
    if it and it["status"] == "reviewed" and it["stage"] == "upload" and not db.row(
            "SELECT 1 FROM uploads WHERE project_id=? AND status='uploaded'", it["project_id"]):
        update(item_id, status="ready", uploaded_at=None)
        log(item_id, "You said it isn't uploaded after all")


def tidy(project_id: str) -> int:
    """Deletes a finished story's working files: the animated scene clips, the voice parts and the full-size scene
    pictures. The video, the Short, the captions, the thumbnail and the small scene previews stay. A re-render makes the
    deleted files again, identically, so nothing about the video changes; it only takes longer. Returns the bytes freed."""
    import shutil

    out = config.OUTPUT_DIR / project_id
    freed = 0
    for sub in ("cache", "work"):
        d = out / sub
        if d.is_dir() and d.parent == out:
            freed += sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
            shutil.rmtree(d, ignore_errors=True)
    for png in [*out.glob("frames/scene-*.png"), *out.glob("frames-short/scene-*.png")]:
        freed += png.stat().st_size
        png.unlink(missing_ok=True)
    return freed


def _step(it: dict, fn, now: datetime) -> None:
    try:
        fn(it, now)
    except Exception as exc:  # noqa: BLE001 - one story's problem never stops the others
        _record(item(it["id"]), exc, now)


# --- one pass ------------------------------------------------------------------------

_tick_lock = threading.Lock()


def tick(now: datetime | None = None, background_uploads: bool = False) -> None:
    """One pass over the queue. Does nothing while production is stopped."""
    global _upload_thread
    if not db.get_settings()["production_on"] or not _tick_lock.acquire(blocking=False):
        return
    try:
        now = now or utcnow()
        sync_topics()
        start_due(now)
        paused = db.get_settings()["paused_channels"]
        for it in items("status IN ('running','retrying','holding') AND stage != 'upload'"):
            in_hand = it["run_id"] and it["stage"] in WRITING or it["job_id"]   # already with Creator OS or the renderer
            if _ready(it, now) and (in_hand or it["channel"] not in paused):
                _step(it, _write if it["stage"] in WRITING else _make, now)
        if not uploading():
            hand_over(now)
        it = None if uploading() else next_upload(now)
        if it and background_uploads:
            _upload_thread = threading.Thread(target=_step, args=(it, _upload, now), daemon=True, name=f"upload-queue-{it['id']}")
            _upload_thread.start()
        elif it:
            _step(it, _upload, now)
    finally:
        _tick_lock.release()


class Runner:
    """Calls tick() every few seconds while the dashboard is running."""

    def __init__(self, every: float = 15.0):
        self.every, self._stop, self._thread = every, threading.Event(), None
        self.problem: str | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, daemon=True, name="production")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                tick(background_uploads=True)
                self.problem = None
            except Exception as exc:  # noqa: BLE001 - e.g. a profile saved half-written: say so and look again
                self.problem = f"{type(exc).__name__}: {_first_line(exc)}"
            self._stop.wait(self.every)


# --- what you can do from the dashboard ---------------------------------------------------

def set_production(on: bool) -> None:
    db.set_setting("production_on", bool(on))
    log(None, "Production started" if on else "Production stopped")


def pause_channel(slug: str, paused: bool) -> None:
    ch = _channel(slug)
    now = set(db.get_settings()["paused_channels"])
    db.set_setting("paused_channels", sorted(now | {slug} if paused else now - {slug}))
    log(None, f"{ch.name} {'paused' if paused else 'resumed'}")


def make_next(slug: str) -> int:
    """Start this channel's next video now, without waiting for its schedule."""
    ch = _channel(slug)
    sync_topics()
    reason = channel_state(ch)["reason"]
    if reason not in (None, "On schedule"):
        raise ValueError(reason)
    nxt = items("channel=? AND status='waiting'", slug)[0]
    start_item(nxt["id"], "Started by you, ahead of schedule")
    return nxt["id"]


def retry(item_id: int) -> None:
    it = item(item_id)
    if not it or it["status"] not in ("failed", "holding", "retrying"):
        raise ValueError("Only a failed or waiting story can be tried again.")
    # 'retrying' with nothing to wait for: a failed Creator OS run is then resumed rather than read as failed again
    update(item_id, status="retrying", attempts=0, next_try_at=None, note="Trying again", error=None)
    log(item_id, "You asked to try again")


def reviewed(item_id: int) -> None:
    it = item(item_id)
    if not it or it["status"] != "uploaded":
        raise ValueError("Only an uploaded video can be marked as reviewed.")
    update(item_id, status="reviewed")
    log(item_id, "You marked it as reviewed")


def remove(item_id: int) -> None:
    """Takes a story out of production. Its files stay, and a topic from the pool doesn't come back by itself."""
    it = item(item_id)
    if not it or it["status"] in ("uploaded", "reviewed", "removed"):
        raise ValueError("This story can't be removed.")
    if it["stage"] == "upload" and uploading():
        raise ValueError("An upload is in progress. Try again when it has finished.")
    if it["run_id"] and it["stage"] in WRITING:
        try:
            creator_api.cancel(it["run_id"])
        except (creator_api.Unavailable, creator_api.Refused):
            pass   # the run ends by itself; nothing more happens with it here
    update(item_id, status="removed", note=None, next_try_at=None)
    log(item_id, "Removed from the queue")


# --- what the dashboard shows ----------------------------------------------------------------

def view(it: dict) -> dict:
    p = db.row("SELECT title FROM projects WHERE id=?", it["project_id"]) if it["project_id"] else None
    ups = db.rows("SELECT format, youtube_video_id, thumbnail, captions FROM uploads WHERE project_id=? AND youtube_video_id IS NOT NULL "
                  "ORDER BY id", it["project_id"]) if it["project_id"] else []
    keep = ("id", "channel", "stage", "status", "attempts", "next_try_at", "note", "error", "project_id", "started_at", "uploaded_at")
    return {**{k: it[k] for k in keep}, "title": p["title"] if p else it["title"], "stage_index": STAGE_KEYS.index(it["stage"]),
            "stage_name": STAGE_NAMES[it["stage"]], "uploads": ups}


def summary(now: datetime | None = None) -> dict:
    """The numbers at the top of the dashboard, per channel and in total, and one entry per video."""
    now = now or utcnow()
    sync_topics()
    channels, videos, waiting = [], [], []
    for slug, ch in config.load_channels().items():
        if config.is_blocked(ch.handle):
            continue
        rows = items("channel=? AND status != 'removed'", slug)
        by: dict[str, list] = {}
        for r in rows:
            by.setdefault("active" if r["status"] in ACTIVE else r["status"], []).append(r)
        active = by.get("active", [])
        channels.append({"slug": slug, "name": ch.name, "handle": ch.handle, "per_week": ch.per_week,
                         "in_progress": len(active), "stages": [STAGE_NAMES[r["stage"]] for r in active],
                         "waiting": len(by.get("waiting", [])), "review": len(by.get("uploaded", [])), "failed": len(by.get("failed", [])), "to_upload": len(by.get("ready", [])),
                         "reviewed": len(by.get("reviewed", [])), **channel_state(ch, now)})
        videos += [view(r) for r in rows if r["status"] not in ("waiting", "reviewed")]
        waiting += [{k: r[k] for k in ("id", "channel", "title", "angle", "source")} for r in by.get("waiting", [])]
    ff = fatal_flaws(now)
    if ff:
        channels.append(ff[0])
        videos += ff[1]
    order = {"failed": 0, "uploaded": 1, "approval": 1}
    videos.sort(key=lambda v: (order.get(v["status"], 2), -v["stage_index"], str(v["id"])))  # queue ids are numbers, Fatal Flaws ids text
    total = {k: sum(c[k] for c in channels) for k in ("in_progress", "waiting", "review", "failed")}
    return {"on": bool(db.get_settings()["production_on"]), "stages": [n for _, n in STAGES], "total": total,
            "channels": channels, "videos": videos, "waiting": waiting}


# Fatal Flaws is made in Creator OS, start to finish, and approved there. The front page only shows where it is.
FATAL_FLAWS = {"slug": "fatal-flaws", "name": "Fatal Flaws", "handle": "@fatalflawsdocs"}
CREATOR_STAGES = {**CREATOR_STEPS, "voice": "voice", "keyframes": "visuals", "ai_clips": "visuals", "opening": "visuals",
                  "render_scenes": "visuals", "edit_video": "render", "shorts": "render", "thumbnails": "thumbnail", "seo": "package",
                  "register_videos": "package", "video_qa": "package", "compliance": "package", "await_approval": "package",
                  "publish": "upload", "done": "upload"}


def fatal_flaws(now: datetime | None = None) -> tuple[dict, list[dict]] | None:
    """Fatal Flaws' runs in Creator OS (not the studio's script runs), as a channel row and video rows. None if
    Creator OS isn't running."""
    runs = creator_api.recent_runs()
    if runs is None:
        return None
    mine = [r for r in runs if (r.get("params") or {}).get("stop_after") != "script"]
    active = [r for r in mine if r["status"] in ("queued", "running", "paused", "awaiting_gpu", "awaiting_script")]
    review = [r for r in mine if r["status"] == "awaiting_approval"]
    failed = [r for r in mine if r["status"] == "failed"]
    stage = lambda r: CREATOR_STAGES.get(r.get("current_step") or "", "research")  # noqa: E731
    row = {**FATAL_FLAWS, "external": True, "per_week": 0, "in_progress": len(active), "stages": [STAGE_NAMES[stage(r)] for r in active],
           "waiting": 0, "review": len(review), "failed": len(failed), "reviewed": 0, "to_upload": 0, "reason": "Made and approved in Creator OS",
           "next_due": None, "next_title": None}
    videos = []
    for r in active + review + failed:
        status = {"awaiting_approval": "approval", "failed": "failed", "paused": "holding"}.get(r["status"], "running")
        videos.append({"id": f"ff-{r['id']}", "channel": "fatal-flaws", "external": True, "title": r.get("title") or "A Fatal Flaws video",
                       "stage": stage(r), "stage_index": STAGE_KEYS.index(stage(r)), "stage_name": STAGE_NAMES[stage(r)], "status": status,
                       "attempts": 0, "next_try_at": None, "note": (r.get("error") or "")[:300] or None, "error": r.get("error"),
                       "project_id": None, "started_at": r.get("created_at"), "uploaded_at": None, "uploads": []})
    return row, videos


def activity(limit: int = 80) -> list[dict]:
    return db.rows("SELECT l.at, l.text, q.title, q.channel FROM queue_log l LEFT JOIN queue q ON q.id=l.item_id "
                   "ORDER BY l.id DESC LIMIT ?", limit)
