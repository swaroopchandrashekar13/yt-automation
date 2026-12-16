"""Runs a story pack through every stage and records progress for the dashboard."""
from __future__ import annotations

import hashlib
import json
import shutil
import threading
import time
import traceback
from pathlib import Path

from PIL import Image

from . import config, db
from .config import Channel, load_channel
from .stages import assemble as asm
from .stages import captions, compliance, package, visuals, voice
from .story import Story, load_story

STAGES = [
    ("check", "Checking facts and licences"),
    ("frames", "Drawing scenes"),
    ("voice", "Recording narration"),
    ("captions", "Timing captions"),
    ("motion", "Animating scenes"),
    ("assemble", "Mixing the final video"),
    ("package", "Writing title, description and thumbnail"),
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


def generate(project_id: str, job: Job | None = None) -> Path:
    job = job or Job(project_id)
    try:
        return _generate(project_id, job)
    except Exception as exc:
        job.log("Stopped: " + str(exc).splitlines()[0])
        job.finish(False, f"{exc}\n\n{traceback.format_exc(limit=3)}")
        db.set_project(project_id, status="failed")
        raise


def _generate(project_id: str, job: Job) -> Path:
    settings = db.get_settings()
    W, H, fps = settings["width"], settings["height"], settings["fps"]
    story, channel = story_for(project_id)
    out = out_dir(project_id)
    work = out / "work"
    (work / "voice").mkdir(parents=True, exist_ok=True)
    db.set_project(project_id, status="generating")

    job.stage("check", 0.02)
    issues = compliance.check(story, channel)
    for i in issues:
        job.log(f"  {i.level}: " + (f"scene {i.scene}: " if i.scene else "") + i.message)
    if compliance.has_errors(issues):
        raise RuntimeError("The story has problems to fix before it can be rendered (see the checks).")

    job.stage("frames", 0.08)
    stills = visuals.render_scenes(story, channel, out / "frames", W, H)

    job.stage("voice", 0.2)
    vcfg = channel.voice
    engine = voice.pick_engine(vcfg.get("engine", "kokoro"))
    if engine != vcfg.get("engine"):
        job.log(f"  Using the {engine} voice, because {vcfg.get('engine')} isn't set up on this computer.")
    audio, lengths, timings = [], [], []
    speed = float(vcfg.get("speed", 1.0))
    for i, scene in enumerate(story.scenes):
        path = work / f"scene-{i + 1:02d}.wav"
        key = lambda line: _voice_cache(line, engine, vcfg)
        timings.append(voice.narrate_scene(scene.narration, scene.speak, work / "voice", path, engine,
                                           vcfg.get("voice", ""), speed, key))
        audio.append(path)
        lengths.append(voice.wav_duration(path))
        db.execute("UPDATE jobs SET progress=? WHERE id=?", 0.2 + 0.2 * (i + 1) / len(story.scenes), job.id)

    job.stage("captions", 0.42)
    shots = []
    for i, scene in enumerate(story.scenes):
        lead = 0.9 if i == 0 else 0.45
        tail = 2.2 if i == len(story.scenes) - 1 else 0.65
        shots.append(asm.Shot(stills[i], audio[i], lengths[i], lead, tail))
    total = asm.plan(shots)
    all_cues = []
    for s, sentence_times in zip(shots, timings):
        for a, b, text in sentence_times:
            all_cues += captions.cues(text, s.start + s.lead + a, b - a)
    captions.write_srt(all_cues, out / "captions.srt")
    ass = work / "captions.ass"
    body_family = _font_family(channel.font_path("body"))
    captions.write_ass(all_cues, ass, body_family, W, H, channel.palette["text"])

    job.stage("motion", 0.45)
    clips = []
    for i, s in enumerate(shots):
        clip = work / f"clip-{i + 1:02d}.mp4"
        asm.render_shot(s, i, clip, W, H, fps)
        clips.append(clip)
        db.execute("UPDATE jobs SET progress=? WHERE id=?", 0.45 + 0.35 * (i + 1) / len(shots), job.id)

    job.stage("assemble", 0.82)
    video = out / f"{project_id}.mp4"
    music = Path(channel.music["track"]) if channel.music.get("track") else None
    burn = settings.get("burn_captions", True)
    asm.assemble(shots, clips, video, total, ass if burn else None, channel.font_path("body").parent,
                 music, float(channel.music.get("volume", 0.12)))

    job.stage("package", 0.95)
    thumb = visuals.render_thumbnail(story, channel, out / "thumbnail.jpg")
    package.build(story, channel, [s.start for s in shots], total, [i.as_dict() for i in issues], engine, out)
    shutil.rmtree(work / "clips", ignore_errors=True)
    for c in clips:
        c.unlink(missing_ok=True)

    db.set_project(project_id, status="ready_for_review", video_path=str(video), thumb_path=str(thumb),
                   duration=total)
    job.log(f"Ready for review: {total:.0f} seconds, voice: {engine}.")
    job.finish(True)
    return video


def _font_family(path: Path) -> str:
    from PIL import ImageFont
    return ImageFont.truetype(str(path), 20).getname()[0]


def start_background(project_id: str) -> int:
    """Starts a render on a worker thread and returns its job id."""
    running = db.row("SELECT id FROM jobs WHERE project_id=? AND status='running'", project_id)
    if running:
        return running["id"]
    job = Job(project_id)
    threading.Thread(target=lambda: _safe(project_id, job), daemon=True).start()
    return job.id


def _safe(project_id, job):
    try:
        generate(project_id, job)
    except Exception:
        pass  # already recorded on the job
