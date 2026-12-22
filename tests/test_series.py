"""Growth strategy v2 in the studio: 12-20 minute episodes, each with a three-part cliffhanger Shorts series. The story
holds the parts (short_only scenes with part: 1, 2 or 3 and a series: block), the studio renders one vertical video
per part, and the release plan lists the days to publish and the Related video links to set by hand."""
import copy
import json
import shutil
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import yaml

from studio import config, production, release
from studio.story import load_story

IST = ZoneInfo("Asia/Kolkata")
FIXTURE = Path(__file__).parent / "fixtures" / "showcase" / "story.yaml"
SERIES = {"story": "The Mint", "name": "Before the Fortune", "hashtag": "#BeforeTheFortune", "question": "Would you have sold?",
          "parts": [{"part": 1, "of": 3, "title": "The Mint, Part 1/3: Why Did He Take the Job?"},
                    {"part": 2, "of": 3, "title": "The Mint, Part 2/3: Who Doubted Him?"},
                    {"part": 3, "of": 3, "title": "The Mint, Part 3/3: What Did He Find?"}]}


def part_scenes(n: int) -> list[dict]:
    first = ({"kind": "text", "text": "A clipped coin", "narration": "Why would a famous scientist take a job counting coins?"}
             if n == 1 else {"kind": "title", "title": f"PART {n} OF 3", "subtitle": "He took the job.", "narration": "He took the job."})
    end = "The full story is linked below." if n == 3 else f"Part {n + 1} tomorrow."
    return [{**first, "short_only": True, "part": n},
            {"kind": "text", "text": "One in ten coins", "narration": "One coin in ten was clipped or fake.", "fact": True,
             "sources": ["mint-history"], "short_only": True, "part": n},
            {"kind": "text", "text": "Then what?", "narration": "So what did he do next?", "short_only": True, "part": n},
            {"kind": "text", "text": end, "narration": end, "short_only": True, "part": n}]


def series_story(channel: str = "the-unseen-years") -> dict:
    data = yaml.safe_load(FIXTURE.read_text())
    data["channel"] = channel
    data["scenes"] = [s for s in data["scenes"] if not s.get("short_only")] + [sc for n in (1, 2, 3) for sc in part_scenes(n)]
    data["series"] = copy.deepcopy(SERIES)
    if not any(s["id"] == "mint-history" for s in data["sources"]):
        data["sources"].append({"id": "mint-history", "title": "The Royal Mint's history", "url": "https://example.org/mint"})
    return data


def write(tmp_path, data, name="s1") -> Path:
    data = {**data, "id": name}
    path = tmp_path / name / "story.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
    return path


# --------------------------------------------------------------------------- the story
def test_a_story_holds_its_shorts_series(tmp_path):
    story = load_story(write(tmp_path, series_story()))
    assert story.parts == [1, 2, 3] and story.short_scenes() == []
    assert len(story.part_scenes(2)) == 4 and story.scenes[story.part_scenes(2)[0]].title == "PART 2 OF 3"
    assert story.part_title(3) == "The Mint, Part 3/3: What Did He Find?"
    assert not set(story.main_scenes()) & {i for n in story.parts for i in story.part_scenes(n)}


@pytest.mark.parametrize("change, problem", [
    (lambda d: d["scenes"][-1].update(short_only=False), "short_only"),
    (lambda d: d.pop("series"), "no series: block"),
    (lambda d: [s.update(part=4) for s in d["scenes"] if s.get("part") == 3], "numbered"),
    (lambda d: d["series"]["parts"].pop(), "each part that has scenes"),
    (lambda d: d["series"].update(colour="red"), "unknown field"),
])
def test_a_broken_series_is_refused(tmp_path, change, problem):
    data = series_story()
    change(data)
    with pytest.raises(ValueError, match=problem):
        load_story(write(tmp_path, data))


# --------------------------------------------------------------------------- the channels
@pytest.mark.parametrize("slug, days", [("hard-light", ["wed", "sat"]), ("the-unseen-years", ["mon", "thu"]),
                                        ("fortune-and-folly", ["thu", "sun"])])
def test_every_studio_channel_makes_the_series_cut(slug, days):
    ch = config.load_channel(slug)
    assert ch.series_cut and ch.episode["days"] == days and config.validate_channel(ch) == []
    assert ch.words == {"min": 1800, "max": 3000}
    brief = production.channel_brief(ch)
    assert brief["episode"]["format"] == "series" and brief["episode"]["wedge"] and len(brief["episode"]["series"]) >= 3
    assert set(brief["episode"]["parts"]) <= set(config.EPISODE_PARTS)
    assert "days" not in brief["episode"]  # publishing days stay in the studio
    assert config.lookalikes(config.load_channels()) == {}


def test_a_bad_episode_block_is_reported():
    ch = config.load_channel("hard-light")
    ch.episode.update(days=["someday"], time="25:00", parts={"intro": "x"})
    ch.length.update(min_minutes=6)
    problems = " | ".join(config.validate_channel(ch))
    assert "episode.days" in problems and "episode.time" in problems and "episode.parts" in problems
    assert "at least 12" in problems
    ch.episode["format"] = "classic"
    assert production.channel_brief(ch).get("episode") is None


# --------------------------------------------------------------------------- the release plan
def test_the_release_plan_uses_the_channels_days():
    ch = config.load_channel("hard-light")   # Wednesday and Saturday, 8:30 PM IST
    assert release.next_slot(ch, datetime(2026, 12, 22, 12, 0, tzinfo=IST)) == datetime(2026, 12, 23, 20, 30, tzinfo=IST)
    assert release.next_slot(ch, datetime(2026, 12, 23, 21, 0, tzinfo=IST)) == datetime(2026, 12, 26, 20, 30, tzinfo=IST)
    plan = release.plan(ch, "Full", ["A?", "B?", "C?"], "Would you?", start=datetime(2026, 12, 23, 20, 30, tzinfo=IST))
    d1, d2, d3 = plan["days"]
    assert [d["when"] for d in plan["days"]] == ["2026-12-23T20:30+05:30", "2026-12-24T20:30+05:30", "2026-12-25T20:30+05:30"]
    assert d1["steps"][0] == "Publish the full episode: Full" and "Set Part 1's Related video to the full episode" in d1["steps"]
    assert "Change Part 1's Related video to Part 2" in d2["steps"] and "Change Part 2's Related video to Part 3" in d3["steps"]
    assert plan["pinned_comment"] == "Watch in order:\n1. A?\n2. B?\n3. C?\n4. Full episode: Full\n\nWould you?"
    assert "- [ ] Change Part 1's Related video to Part 2" in release.as_text(plan)


# --------------------------------------------------------------------------- the render
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg isn't installed")
def test_a_series_story_renders_one_vertical_video_per_part(tmp_path, monkeypatch):
    from studio import db, overview, pipeline
    from studio.stages import voice
    from studio.youtube import upload

    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path / "projects")
    engine = "espeak" if voice.espeak_ready() else "silent"
    monkeypatch.setattr(voice, "pick_engine", lambda wanted: engine)
    for k, v in (("width", 480), ("height", 270), ("fps", 12)):
        db.set_setting(k, v)
    write(config.PROJECTS_DIR, series_story(), "mint")
    pipeline.sync_projects()
    job = pipeline.Job("mint")
    pipeline.generate("mint", job)
    out = pipeline.out_dir("mint")
    assert not (out / "mint-short.mp4").exists()
    for n in (1, 2, 3):
        assert (out / f"mint-part{n}.mp4").exists() and (out / f"captions-part{n}.srt").read_text().strip()
        meta = json.loads((out / f"metadata-part{n}.json").read_text())
        assert meta["title"] == SERIES["parts"][n - 1]["title"] and meta["privacy"] == "private"
        assert meta["description"].startswith("#BeforeTheFortune #Shorts") and meta["pinned_comment"].startswith("Watch in order:")
    assert "Next: The Mint, Part 2/3" in json.loads((out / "metadata-part1.json").read_text())["description"]
    assert "Next:" not in json.loads((out / "metadata-part3.json").read_text())["description"]
    main = json.loads((out / "metadata.json").read_text())
    assert main["description"].startswith("#BeforeTheFortune") and len(main["release_plan"]["days"]) == 3
    assert main["series"]["parts"] == [p["title"] for p in SERIES["parts"]]
    assert "Change Part 2's Related video to Part 3" in (out / "release_plan.md").read_text()
    assert "3-part Shorts series" in job.lines[-1]
    assert [f["format"] for f in upload._files("mint")] == ["main", "part1", "part2", "part3"]
    files, _ = overview._files("mint")
    labels = [f["label"] for f in files]
    assert "Short, Part 2" in labels and labels[-1] == "Release plan"
