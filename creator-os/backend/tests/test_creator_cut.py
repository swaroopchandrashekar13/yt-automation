from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from creator_os import documentary as doc
from creator_os.agents import distribution, production
from creator_os.agents.common import load_json, run_dir, save_json
from creator_os.config import get_settings
from creator_os.db import Publication, Run, Video, session
from creator_os.media import render
from creator_os.media.scale_lab import experiment
from creator_os.release import validate_schedule

PILOT = Path(__file__).resolve().parents[2] / "seed/documentaries/vajont.json"


def test_pilot():
    book = load_json(PILOT)
    script, scenes, facts, takes, result = doc.compile_book(book)
    assert len(script["sections"]) == 4
    assert len(scenes) == len(facts) == 16
    assert len(takes) == 19
    assert result["gap_cm"] == 12.5
    assert result["low"] == pytest.approx(1.4142, abs=.0001)
    assert result["high"] == pytest.approx(1.76777, abs=.0001)
    assert result["trial"] == pytest.approx(8.48528, abs=.0001)
    with pytest.raises(ValueError):
        experiment(0, 1, 0, 10, [2,1])
    flags = doc.audit(scenes + scenes[:1], [("test", scenes)])
    assert any("Similar writing" in v for v in flags)
    assert any("100%" in v for v in doc.audit(scenes, [("exact", scenes)]))
    assert any("Shared drawing" in v for v in flags)
    book["shorts"][0]["shots"][0] = -1
    with pytest.raises(ValueError):
        doc.compile_book(book)


def test_thumbnail_and_shot_selection():
    p = doc.prepare(PILOT)
    rid = p["run_id"]
    doc.approve_cut(rid, p["digest"], "kokoro")
    with session() as db:
        state = doc.reviewed(dict(run_id=rid, params=db.get(Run, rid).params))
    variants = production.render_thumbnail_variants(rid, "THE DAM HELD", state["storyboard"]["storyboard_path"], False)
    assert len(variants) == 2 and Path(variants[0]).read_bytes() != Path(variants[1]).read_bytes()
    script, scenes, facts, _, _ = doc.compile_book(load_json(PILOT))
    short = script["shorts"][0]
    specs = production.short_visuals(short, short["fact_ids"], {f["id"]:f for f in facts}, {}, scenes)
    assert [v["mode"] for v in specs] == ["ruler", "scale", "bench", "level"]


def test_approval_digest():
    p = doc.prepare(PILOT)
    folder = run_dir(p["run_id"])
    with pytest.raises(ValueError, match="rights"):
        doc.approve_cut(p["run_id"], p["digest"], "elevenlabs")
    with pytest.raises(ValueError, match="Expected one"):
        doc.approve_cut(p["run_id"], p["digest"], "recorded", True)
    book = load_json(folder / "book.json")
    book["title"] = "Different"
    save_json(folder / "book.json", book)
    with pytest.raises(ValueError, match="changed"):
        doc.approve_cut(p["run_id"], p["digest"], "kokoro")


@pytest.mark.parametrize("voice", ["recorded", "elevenlabs"])
def test_real_audio_import_and_sync(tmp_path, voice):
    book = load_json(PILOT)
    book["scenes"] = book["scenes"][:1]
    book["scenes"][0]["text"] = "First sound. Second sound."
    book["shorts"] = []
    p = doc.prepare(save_json(tmp_path / "edit.json", book))
    rid = p["run_id"]
    folder = run_dir(rid)
    for i in range(2):
        render.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"sine=frequency=440:duration={1+i}", str(folder / "recordings" / f"scene01_{i:03d}.wav")])
    if voice == "elevenlabs":
        audio = folder / "recordings"
        for f in audio.glob("*.wav"):
            f.rename(folder / f.name)
        render.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=3", str(audio / "scene01.wav")])
        save_json(audio / "scene01.json", [1.0])
    doc.approve_cut(rid, p["digest"], voice, True)
    with session() as db:
        state = dict(run_id=rid, params=db.get(Run, rid).params)
    state.update(doc.reviewed(state))
    out = production.VoiceGenerationAgent().run(state["storyboard"], rid)
    timeline = load_json(out.manifest_path)["scenes"][0]
    assert timeline["sentences"][1]["start"] == pytest.approx(1.22, abs=.04)
    assert timeline["speech_s"] == pytest.approx(3.22, abs=.04)
    state.update(voice=out.model_dump(), edit={"chapters":[]}, shorts={"shorts":[]})
    md = doc.metadata(state)["seo"]["long"]
    assert md["contains_synthetic_media"] == (voice == "elevenlabs")
    assert ("AI voice" in md["description"]) == (voice == "elevenlabs")
    (folder / "mastered/scene01_000.wav").write_bytes(b"changed")
    with pytest.raises(production.NonRetryable):
        production.synthesize_lines(["First sound."], folder, "scene01", rid)


def test_schedule(monkeypatch):
    st = get_settings()
    monkeypatch.setattr(st, "calibration_uploads", 0)
    monkeypatch.setattr(st, "public_publishing_enabled", True)
    first = datetime.now(timezone.utc) + timedelta(days=5)
    later = first + timedelta(days=1)
    with session() as db:
        for i in ["episode", "short"]:
            db.add(Video(id=i, kind="long" if i=="episode" else "short", run_id="r", topic_id="t",
                         path=i, parent_id=None if i=="episode" else "episode", approved=True,
                         qa={"passed": True}, compliance={"passed": True}, metadata_={"title":i}))
    ids = ["short","episode"]
    dates = {"episode":first,"short":later}
    assert validate_schedule("r",ids,dates) == dates
    for altered in [{"episode":first},dict(dates, short=first),dict(dates,short=first-timedelta(days=1)),
                    dict(dates, short=later.replace(tzinfo=None)),dict(dates,episode=first-timedelta(days=9))]:
        with pytest.raises(ValueError):
            validate_schedule("r",ids,altered)
    with pytest.raises(ValueError):
        validate_schedule("r",ids,{},privacy="public",creator=True)
    with pytest.raises(ValueError):
        validate_schedule("other",ids,dates)
    with pytest.raises(ValueError):
        validate_schedule("r",ids,{},shared=first)
    from creator_os.youtube import client
    calls = []
    def mock_upload(vid, path, meta, privacy, at, **kwargs):
        calls.append((vid, privacy, at))
        return {"youtube_video_id":vid}
    monkeypatch.setattr(client,"upload_video",mock_upload)
    distribution.YouTubePublishingAgent().execute(distribution.PublishIn(video_ids=ids,approved_by_owner=True,schedule=dates),"r")
    assert calls == [("episode","private",first),("short","private",later)]
    with session() as db:
        db.add(Publication(video_id="other",idempotency_key="other",publish_at=first,status="uploaded"))
    with pytest.raises(ValueError,match="conflict"):
        validate_schedule("r",ids,dates)


def test_metrics():
    assert distribution.conversion({"engagedViews":0}) is None
    assert distribution.conversion({"engagedViews":500,"subscribersGained":2}) == 4
    assert distribution.conversion({"engagedViews":500,"subscribersGained":0}) == 0
    assert distribution.conversion({"engagedViews":500}) is None
