"""End-to-end renders: every channel, both formats, through the real FFmpeg pipeline.

They use a small frame size and the quick draft voice so the whole file runs in
a couple of minutes. Skipped where FFmpeg isn't installed.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

if not shutil.which("ffmpeg"):
    pytest.skip("FFmpeg isn't installed", allow_module_level=True)

FIXTURE = Path(__file__).parent / "fixtures" / "showcase" / "story.yaml"


def probe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def loudness(path: Path) -> float:
    err = subprocess.run(["ffmpeg", "-nostats", "-i", str(path), "-af", "ebur128", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    line = [l for l in err.splitlines() if l.strip().startswith("I:")][-1]
    return float(line.split()[1])


@pytest.fixture()
def studio(tmp_path, monkeypatch):
    from studio import config, db, pipeline
    from studio.stages import voice
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "out" / "t.db")
    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path / "projects")
    engine = "espeak" if voice.espeak_ready() else "silent"
    monkeypatch.setattr(voice, "pick_engine", lambda wanted: engine)
    db.set_setting("width", 480)
    db.set_setting("height", 270)
    db.set_setting("fps", 12)
    return config, db, pipeline


def add_story(config, channel: str) -> str:
    data = yaml.safe_load(FIXTURE.read_text())
    data["id"] = f"show-{channel}"
    data["channel"] = channel
    folder = config.PROJECTS_DIR / data["id"]
    folder.mkdir(parents=True)
    (folder / "story.yaml").write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
    return data["id"]


@pytest.mark.parametrize("channel", ["the-unseen-years", "fortune-and-folly", "hard-light"])
def test_full_render_for_every_channel(studio, channel):
    config, db, pipeline = studio
    pid = add_story(config, channel)
    pipeline.sync_projects()
    video = pipeline.generate(pid)
    out = pipeline.out_dir(pid)

    main = probe(video)
    kinds = {s["codec_type"] for s in main["streams"]}
    assert kinds == {"video", "audio"}
    v = next(s for s in main["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"]) == (480, 270)
    proj = db.row("SELECT * FROM projects WHERE id=?", pid)
    assert proj["status"] == "ready_for_review"
    assert abs(float(main["format"]["duration"]) - proj["duration"]) < 0.25
    assert -16.5 < loudness(video) < -12.5

    short = out / f"{pid}-short.mp4"
    s = probe(short)
    sv = next(x for x in s["streams"] if x["codec_type"] == "video")
    assert sv["height"] > sv["width"] and abs(sv["height"] / sv["width"] - 16 / 9) < 0.02
    assert float(s["format"]["duration"]) < float(main["format"]["duration"])

    meta = json.loads((out / "metadata.json").read_text())
    assert meta["privacy"] == "private" and meta["synthetic_voice_disclosed"] is True
    assert meta["made_for_kids"] is None and meta["altered_content"] is None  # owner decides per video
    assert "newtonandthemint.history.ox.ac.uk" in meta["description"]
    smeta = json.loads((out / "metadata-short.json").read_text())
    assert smeta["format"] == "short" and "shorts" in smeta["tags"]
    assert (out / "captions.srt").read_text().strip()
    assert (out / "captions-short.srt").read_text().strip()
    assert (out / "thumbnail.jpg").exists()


def test_rerender_reuses_unchanged_scenes(studio):
    config, db, pipeline = studio
    pid = add_story(config, "the-unseen-years")
    pipeline.sync_projects()
    pipeline.generate(pid)
    path = config.PROJECTS_DIR / pid / "story.yaml"
    data = yaml.safe_load(path.read_text())
    data["scenes"][3]["text"] = "Then, in June, he went back in."
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
    job = pipeline.Job(pid)
    pipeline.generate(pid, job)
    reused = [l for l in job.lines if "Reused" in l]
    assert reused, job.lines
    # 10 scenes in the main video; only the edited one had to be animated again
    assert "Reused 9 of 10" in reused[0]


def test_shorts_and_music_can_be_turned_off(studio):
    config, db, pipeline = studio
    pid = add_story(config, "hard-light")
    pipeline.sync_projects()
    db.set_setting("make_shorts", False)
    db.set_setting("music_enabled", False)
    pipeline.generate(pid)
    out = pipeline.out_dir(pid)
    assert (out / f"{pid}.mp4").exists()
    assert not (out / f"{pid}-short.mp4").exists()
    assert not (out / "cache" / "music").exists()


def test_queue_runs_renders_one_after_another(studio):
    config, db, pipeline = studio
    a = add_story(config, "fortune-and-folly")
    b = add_story(config, "hard-light")
    pipeline.sync_projects()
    db.set_setting("make_shorts", False)
    ja = pipeline.start_background(a)
    assert pipeline.start_background(a) == ja       # asking twice doesn't queue twice
    jb = pipeline.start_background(b)
    assert pipeline.queue_position(jb) in (1, 2)
    pipeline.wait_for_queue()
    jobs = db.rows("SELECT * FROM jobs WHERE id IN (?, ?) ORDER BY id", ja, jb)
    assert [j["status"] for j in jobs] == ["done", "done"]
    assert jobs[0]["finished_at"] <= jobs[1]["finished_at"]
    assert db.row("SELECT status FROM projects WHERE id=?", b)["status"] == "ready_for_review"


def test_broken_channel_profile_stops_the_render(studio, monkeypatch):
    config, db, pipeline = studio
    pid = add_story(config, "hard-light")
    pipeline.sync_projects()
    real = config.load_channel

    def broken(slug):
        ch = real(slug)
        ch.palette = {**ch.palette, "accent": "red"}
        return ch
    monkeypatch.setattr(pipeline, "load_channel", broken)
    with pytest.raises(RuntimeError, match="palette.accent"):
        pipeline.generate(pid)
    assert db.row("SELECT status FROM projects WHERE id=?", pid)["status"] == "failed"
