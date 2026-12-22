"""Runs a story pack through every stage and records progress for the dashboard."""
from __future__ import annotations

import hashlib
import json
import shutil
import queue
import threading
import time
import traceback
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from . import config, db
from .config import Channel, load_channel
from .stages import assemble as asm
from .stages import captions, compliance, music, package, visuals, voice
from .story import Story, load_story

STAGES = [
    ("check", "Checking facts and licences"),
    ("voice", "Recording narration"),
    ("frames", "Drawing scenes"),
    ("captions", "Timing captions"),
    ("motion", "Animating scenes"),
    ("assemble", "Mixing the final video"),
    ("short", "Making the vertical Short(s)"),
    ("thumbnail", "Making the thumbnail"),
    ("package", "Writing title and description"),
]
STAGE_NAMES = dict(STAGES)


class Job:
    def __init__(self, project_id: str, job_id: int | None = None):
        self.project_id = project_id
        self.id = job_id or db.execute(
            "INSERT INTO jobs (project_id, status, started_at) VALUES (?, 'running', ?)", project_id, db.now())
        self.lines: list[str] = []

    def log(self, msg: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.lines.append(f"{stamp}  {msg}")
        db.execute("UPDATE jobs SET log=? WHERE id=?", "\n".join(self.lines), self.id)

    def stage(self, key: str, progress: float) -> None:
        db.execute("UPDATE jobs SET stage=?, progress=? WHERE id=?", key, progress, self.id)
        self.log(STAGE_NAMES.get(key, key))

    def progress(self, value: float) -> None:
        db.execute("UPDATE jobs SET progress=? WHERE id=?", round(value, 4), self.id)

    def finish(self, ok: bool, error: str | None = None) -> None:
        db.execute("UPDATE jobs SET status=?, progress=?, error=?, finished_at=? WHERE id=?",
                   "done" if ok else "failed", 1.0 if ok else None, error, db.now(), self.id)


def out_dir(project_id: str) -> Path:
    return config.OUTPUT_DIR / project_id


def sync_projects() -> list[Story]:
    """Registers every projects/<id>/story.yaml with the database."""
    stories = []
    for path in sorted(config.PROJECTS_DIR.glob("*/story.yaml")):
        try:
            story = load_story(path)
        except Exception as exc:  # a broken file shouldn't hide the others
            print(f"Skipping {path}: {exc}")
            continue
        db.upsert_project(story.id, story.channel, story.title, str(path))
        stories.append(story)
    return stories


def story_for(project_id: str) -> tuple[Story, Channel]:
    p = db.row("SELECT * FROM projects WHERE id=?", project_id)
    if not p:
        raise KeyError(project_id)
    story = load_story(Path(p["story_path"]))
    return story, load_channel(story.channel)


def check(project_id: str) -> list[dict]:
    story, channel = story_for(project_id)
    return [i.as_dict() for i in compliance.check(story, channel)]


def _voice_cache(text: str, engine: str, vcfg: dict) -> str:
    key = json.dumps([text, engine, vcfg.get("voice"), vcfg.get("speed")])
    return hashlib.sha1(key.encode()).hexdigest()[:16]


def storyboard(project_id: str) -> list[Path]:
    """Draws only the scene frames, in seconds, for a quick look before a full render."""
    story, channel = story_for(project_id)
    settings = db.get_settings()
    frames = visuals.render_scenes(story, channel, out_dir(project_id) / "frames",
                                   settings["width"], settings["height"])
    previews = []
    for f in frames:
        p = f.with_name(f.stem + "-preview.jpg")
        Image.open(f).resize((640, 360), Image.LANCZOS).save(p, quality=85)
        previews.append(p)
    return previews


def _heavy(project_id: str):
    """Creator OS's lock (creator_os/heavy.py): with both in one process, a Fatal Flaws render and a studio render
    never run at the same time. Without Creator OS installed, nothing to share."""
    try:
        from creator_os.heavy import heavy
    except ImportError:
        from contextlib import nullcontext
        return nullcontext()
    return heavy("studio", project_id)


def generate(project_id: str, job: Job | None = None) -> Path:
    job = job or Job(project_id)
    try:
        with _heavy(project_id):
            video = _generate(project_id, job)
    except Exception as exc:
        job.log("Stopped: " + str(exc).splitlines()[0])
        job.finish(False, f"{exc}\n\n{traceback.format_exc(limit=3)}")
        db.set_project(project_id, status="failed")
        raise
    s = db.get_settings()
    if s.get("auto_upload_private") and not s.get("upload_by_hand", True):   # the owner uploads by hand: never behind their back
        upload_after_render(project_id, job)
    return video


def upload_after_render(project_id: str, job: Job) -> list[dict]:
    """Uploads the new video and Short as Private when the channel is connected.
    A failed upload is logged but doesn't undo the render; upload again from the dashboard."""
    from .youtube import auth, upload

    p = db.row("SELECT channel FROM projects WHERE id=?", project_id)
    if not auth.token_file(p["channel"]).exists():
        job.log(f"Not uploaded: {p['channel']} isn't connected to YouTube yet.")
        return []
    try:
        return upload.upload_project(project_id, say=lambda m: job.log("  " + m))
    except Exception as exc:
        job.log("Upload stopped: " + str(exc).splitlines()[0])
        return []


@dataclass
class Format:
    name: str            # "main", "short", or "part1".."part3" for a Shorts series
    width: int
    height: int
    scenes: list[int]    # indexes into story.scenes, in order
    lo: float            # progress range this format reports into
    hi: float

    @property
    def suffix(self) -> str:
        return "" if self.name == "main" else "-" + self.name


def _generate(project_id: str, job: Job) -> Path:
    settings = db.get_settings()
    W, H, fps = int(settings["width"]), int(settings["height"]), int(settings["fps"])
    story, channel = story_for(project_id)
    out = out_dir(project_id)
    work = out / "work"
    (work / "voice").mkdir(parents=True, exist_ok=True)
    db.set_project(project_id, status="generating")
    started = time.time()

    job.stage("check", 0.02)
    problems = config.validate_channel(channel)
    if problems:
        raise RuntimeError(f"The {channel.name} channel profile needs fixing: " + "; ".join(problems))
    issues = compliance.check(story, channel)
    for i in issues:
        job.log(f"  {i.level}: " + (f"scene {i.scene}: " if i.scene else "") + i.message)
    if compliance.has_errors(issues):
        raise RuntimeError("The story has problems to fix before it can be rendered (see the checks).")

    formats = [Format("main", W, H, story.main_scenes(), 0.30, 0.86)]
    if settings.get("make_shorts", True) and channel.shorts.get("enabled", True) and len(story.scenes) >= 2:
        short_w = min(W, H) if W > H else W
        sw, sh = short_w - short_w % 2, int(short_w * 16 / 9) // 2 * 2
        # a Shorts series makes one vertical video per part; otherwise the one Short
        verticals = [(f"part{n}", story.part_scenes(n)) for n in story.parts] or [("short", story.short_scenes())]
        formats[0].hi = 0.80
        step = 0.16 / len(verticals)
        for k, (name, ids) in enumerate(verticals):
            formats.append(Format(name, sw, sh, ids, 0.80 + step * k, 0.80 + step * (k + 1)))

    # Narration once per scene, shared by every format (each sentence is cached on disk).
    job.stage("voice", 0.05)
    vcfg = channel.voice
    engine = voice.pick_engine(vcfg.get("engine", "kokoro"))
    if engine != vcfg.get("engine"):
        job.log(f"  Using the {engine} voice, because {vcfg.get('engine')} isn't set up on this computer.")
    needed = sorted({i for f in formats for i in f.scenes})
    speed = float(vcfg.get("speed", 1.0))
    audio, lengths, timings = {}, {}, {}
    for n, i in enumerate(needed):
        scene = story.scenes[i]
        path = work / f"scene-{i + 1:02d}.wav"
        key = lambda line: _voice_cache(line, engine, vcfg)
        timings[i] = voice.narrate_scene(scene.narration, scene.speak, work / "voice", path, engine,
                                         vcfg.get("voice", ""), speed, key)
        audio[i] = path
        lengths[i] = voice.wav_duration(path)
        job.progress(0.05 + 0.25 * (n + 1) / len(needed))

    used_clips: set[str] = set()
    results = {}
    for fmt in formats:
        results[fmt.name] = _render_format(story, channel, fmt, job, out, work, audio, lengths, timings,
                                           fps, settings, used_clips)

    job.stage("thumbnail", 0.97)
    video, total, starts = results["main"]
    thumb = visuals.render_thumbnail(story, channel, out / "thumbnail.jpg")
    job.stage("package", 0.98)
    package.build(story, channel, starts, total, [i.as_dict() for i in issues], engine, out)
    if "short" in results:
        package.build_short(story, channel, results["short"][1], engine, out)
    else:
        for stale in (out / f"{project_id}-short.mp4", out / "metadata-short.json"):
            stale.unlink(missing_ok=True)
    made = [n for n in story.parts if f"part{n}" in results]
    for n in made:
        package.build_part(story, channel, n, results[f"part{n}"][1], engine, out)
    for stale in out.glob("metadata-part*.json"):   # parts from an earlier render that this one no longer has
        n = stale.stem.removeprefix("metadata-part")
        if not n.isdigit() or int(n) not in made:
            stale.unlink(missing_ok=True)
            (out / f"{project_id}-part{n}.mp4").unlink(missing_ok=True)
    if made:
        package.build_release_plan(story, channel, out)
    else:
        (out / "release_plan.md").unlink(missing_ok=True)
    _prune_clip_cache(out / "cache" / "clips", used_clips)

    db.set_project(project_id, status="ready_for_review", video_path=str(video), thumb_path=str(thumb),
                   duration=total)
    took = time.time() - started
    extra = f", plus a {results['short'][1]:.0f}-second Short" if "short" in results else ""
    if made:
        lengths = ", ".join("%.0f" % results["part%d" % n][1] for n in made)
        extra = f", plus a {len(made)}-part Shorts series ({lengths} seconds)"
    job.log(f"Ready for review: {total:.0f} seconds{extra}, voice: {engine}, made in {took / 60:.1f} minutes.")
    job.finish(True)
    return video


def _render_format(story, channel, fmt: Format, job: Job, out: Path, work: Path, audio, lengths, timings,
                   fps: int, settings: dict, used_clips: set[str]):
    lo, span = fmt.lo, fmt.hi - fmt.lo
    is_short = fmt.name != "main"
    if is_short:
        job.stage("short", lo)
    else:
        job.stage("frames", lo)
    stills = visuals.render_scenes(story, channel, out / ("frames" + fmt.suffix), fmt.width, fmt.height,
                                   only=fmt.scenes)
    music_cfg = channel.music or {}

    if not is_short:
        job.stage("captions", lo + span * 0.12)
    shots = []
    last = len(fmt.scenes) - 1
    for pos, i in enumerate(fmt.scenes):
        scene = story.scenes[i]
        if is_short:
            lead = 0.4 if pos == 0 else 0.3
            tail = (1.6 if pos == last else 0.45) + scene.hold
        else:
            lead = 0.9 if pos == 0 else 0.45
            tail = (2.2 if pos == last else 0.65) + scene.hold
        shots.append(asm.Shot(stills[pos], audio[i], lengths[i], lead, tail,
                              motion=(channel.look or {}).get("motion", "zoom")))
    total = asm.plan(shots)
    all_cues = []
    max_words = 5 if is_short else captions.MAX_WORDS
    for s, i in zip(shots, fmt.scenes):
        for a, b, text in timings[i]:
            all_cues += captions.cues(text, s.start + s.lead + a, b - a, max_words)
    captions.write_srt(all_cues, out / f"captions{fmt.suffix}.srt")
    ass = work / f"captions{fmt.suffix}.ass"
    captions.write_ass(all_cues, ass, _font_family(channel.font_path("body")), fmt.width, fmt.height,
                       channel.palette["text"], (channel.look or {}).get("captions"))

    if not is_short:
        job.stage("motion", lo + span * 0.15)
    cache = out / "cache" / "clips"
    cache.mkdir(parents=True, exist_ok=True)
    clips, reused = [], 0
    for pos, s in enumerate(shots):
        key = asm.shot_key(s, pos, fmt.width, fmt.height, fps)
        clip = cache / f"{key}.mp4"
        used_clips.add(clip.name)
        if clip.exists() and clip.stat().st_size > 0:
            reused += 1
        else:
            tmp = cache / f"{key}.part.mp4"
            asm.render_shot(s, pos, tmp, fmt.width, fmt.height, fps)
            tmp.replace(clip)
        clips.append(clip)
        job.progress(lo + span * (0.15 + 0.65 * (pos + 1) / len(shots)))
    if reused:
        job.log(f"  Reused {reused} of {len(shots)} animated scenes that hadn't changed.")

    if not is_short:
        job.stage("assemble", lo + span * 0.82)
    track, mood = music_cfg.get("track"), music_cfg.get("generate", "off")
    bed = None
    if settings.get("music_enabled", True):
        if track:
            bed = config.ROOT / track
        elif mood and mood != "off":
            bed = music.generate(mood, total + 1, out / "cache" / "music" / f"{mood}2-{int(total + 1)}.wav")
    video = out / f"{story.id}{fmt.suffix}.mp4"
    tmp_video = out / f".{story.id}{fmt.suffix}.part.mp4"
    asm.assemble(shots, clips, tmp_video, total, ass if settings.get("burn_captions", True) else None,
                 channel.font_path("body").parent, bed, float(music_cfg.get("volume", 0.18)),
                 channel.transition or "fade")
    tmp_video.replace(video)
    return video, total, [s.start for s in shots]


def _prune_clip_cache(cache: Path, keep: set[str]) -> None:
    if not cache.exists():
        return
    for f in cache.glob("*.mp4"):
        if f.name not in keep:
            f.unlink(missing_ok=True)


def _font_family(path: Path) -> str:
    from PIL import ImageFont
    return ImageFont.truetype(str(path), 20).getname()[0]


# --- render queue ---------------------------------------------------------------
# One render at a time: each one already uses every CPU core, so running two at
# once would only make both slower. Extra requests wait in line.

_queue: "queue.Queue[tuple[str, int]]" = queue.Queue()
_worker: threading.Thread | None = None
_worker_lock = threading.Lock()


def _work() -> None:
    while True:
        project_id, job_id = _queue.get()
        try:
            j = db.row("SELECT status FROM jobs WHERE id=?", job_id)
            if j and j["status"] == "queued":
                db.execute("UPDATE jobs SET status='running', started_at=? WHERE id=?", db.now(), job_id)
                job = Job(project_id, job_id)
                job.log("Started")
                generate(project_id, job)
        except Exception:
            pass  # recorded on the job by generate()
        finally:
            _queue.task_done()


def start_background(project_id: str) -> int:
    """Adds a render to the queue (or returns the one already waiting or running) and returns its job id."""
    global _worker
    active = db.row("SELECT id FROM jobs WHERE project_id=? AND status IN ('queued','running') "
                    "ORDER BY id DESC LIMIT 1", project_id)
    if active:
        return active["id"]
    job_id = db.execute("INSERT INTO jobs (project_id, status, started_at, log) VALUES (?, 'queued', ?, ?)",
                        project_id, db.now(), time.strftime("%H:%M:%S") + "  Waiting for the renders ahead of it")
    db.set_project(project_id, status="queued")
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work, daemon=True, name="render-queue")
            _worker.start()
    _queue.put((project_id, job_id))
    return job_id


def queue_position(job_id: int) -> int:
    """1 for the next render to start, 0 if the job isn't waiting."""
    j = db.row("SELECT status FROM jobs WHERE id=?", job_id)
    if not j or j["status"] != "queued":
        return 0
    ahead = db.row("SELECT COUNT(*) AS n FROM jobs WHERE status='queued' AND id < ?", job_id)
    return int(ahead["n"]) + 1


def wait_for_queue() -> None:
    """Blocks until every queued render has finished (used by tests and the command line)."""
    _queue.join()
