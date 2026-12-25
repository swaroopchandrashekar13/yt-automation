"""The engineer's cut (Fatal Flaws, strategy v2): 12-20 minute episodes in six parts, each with a three-part
cliffhanger Shorts series, tested on the Vajont Dam research pack."""
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


from creator_os import episode
from creator_os.agents import content
from creator_os.agents.common import load_json
from creator_os.config import Settings, apply_episode_format, reset_settings
from creator_os.db import Video, session
from creator_os.orchestrator import graph as orch
from creator_os.youtube import client

IST = ZoneInfo("Asia/Kolkata")
CUT = {"episode_format": "engineers_cut"}


def _script(slug="vajont-dam", fmt="engineers_cut"):
    t = content.TopicDiscoveryAgent().run({"preferred_slug": slug}, "t-run")
    r = content.ResearchAgent().run({"topic_id": t.topic_id, "slug": t.slug, "title": t.title, "angle": t.angle}, "t-run")
    fc = content.FactCheckingAgent().run({"dossier_path": r.dossier_path}, "t-run")
    sc = content.ScriptwritingAgent().run({"topic_id": t.topic_id, "verified_path": fc.verified_path, "episode_format": fmt}, "t-run")
    return fc, sc


# --------------------------------------------------------------------------- which runs use it
def test_the_engineers_cut_is_the_default_for_this_apps_channel(monkeypatch):
    monkeypatch.delenv("CREATOR_OS_EPISODE_FORMAT", raising=False)
    assert Settings(_env_file=None).episode_format == "engineers_cut"


def test_studio_runs_and_older_runs_keep_their_format(monkeypatch):
    monkeypatch.setenv("CREATOR_OS_EPISODE_FORMAT", "engineers_cut")
    reset_settings()
    studio = {"channel": {"slug": "hard-light", "name": "Hard Light"}, "stop_after": "script"}
    assert apply_episode_format(studio) == studio  # the studio's three channels are untouched
    assert episode.episode_format({**studio, "episode_format": "engineers_cut"}) == "classic"
    assert apply_episode_format({})["episode_format"] == "engineers_cut"
    assert episode.episode_format({}) == "classic"  # a run created before the setting existed carries on as it was
    rid = orch.create_run({"topic_slug": "vajont-dam"})
    from creator_os.db import Run

    with session() as s:
        assert s.get(Run, rid).params["episode_format"] == "engineers_cut"


# --------------------------------------------------------------------------- the series and the release plan
def test_series_titles_end_lines_and_labels():
    part = {"part": 2, "of": 3, "hook": "What moved?", "recap": "The dam held.",
            "lines": ["The slope slid.", "Water rose."], "cliffhanger": "Who saw it?"}
    assert episode.spoken_lines(part) == ["What moved?", "The slope slid.", "The dam held.",
                                          "Water rose.", "Who saw it?", "Part 3 tomorrow."]
    part["lines"] = ["Picture a great bank of earth in Idaho."]
    assert any("restarts the setup" in issue for issue in episode.series_problems({"parts": [part]}))
    assert episode.part_title("Vajont Dam", 2, 3, "why did they keep filling it") == "Vajont Dam, Part 2/3: Why did they keep filling it?"
    assert episode.end_line(1, 3) == "Part 2 tomorrow." and episode.end_line(3, 3) == "The full story is linked below."
    assert episode.part_label(2, 3) == "PART 2 OF 3"
    assert episode.series_for("Teton Dam collapse") == ("Warned for Years: Dams", "#WarnedForYears")
    assert episode.series_for("Silver Bridge eyebar") == ("Bridges That Moved", "#BridgesThatMoved")


def test_a_series_that_cannot_chain_is_flagged():
    bad = episode.normalise_series({"story": "X", "parts": [{"title": "X Part 1", "hook": "h", "lines": [], "cliffhanger": "the answer.", "fact_ids": []},
                                                            {"title": "X, Part 2/2: Why?", "hook": "h", "lines": [], "cliffhanger": "Why?", "fact_ids": ["f1"]}]},
                                   {"f1"})
    problems = " | ".join(episode.series_problems(bad))
    assert "part 1 must end on an open question" in problems
    assert "part 2 needs a one-line recap" in problems
    assert "part 1 must cite at least one verified fact" in problems
    assert "spoken words" in problems
    assert episode.series_problems(None) == ["no Shorts series (3 parts, or 2 for a thin story)"]


def test_release_plan_keeps_every_short_linked_to_its_episode():
    start = datetime(2026, 12, 29, 20, 30, tzinfo=IST)
    titles = ["V, Part 1/3: A?", "V, Part 2/3: B?", "V, Part 3/3: C?"]
    plan = episode.release_plan("Full episode title", titles, "What would you have done?", start=start)
    d1, d2, d3 = plan["days"]
    assert [d["when"] for d in plan["days"]] == ["2026-12-29T20:30+05:30", "2026-12-30T20:30+05:30", "2026-12-31T20:30+05:30"]
    assert d1["steps"][0] == "Publish the full episode: Full episode title"
    assert "Set Part 1's Related video to the full episode" in d1["steps"]
    assert "Set Part 2's Related video to the full episode" in d2["steps"]
    assert "Set Part 3's Related video to the full episode" in d3["steps"]
    assert plan["pinned_comment"].startswith("Watch in order:\n1. V, Part 1/3: A?") and "4. Full episode: Full episode title" in plan["pinned_comment"]
    assert "Change Part" not in episode.release_plan_text(plan)
    assert episode.release_plan_text(plan).count("verify the link") == 3


def test_next_slot_is_tuesday_or_friday_at_half_past_eight_ist():
    assert episode.next_slot(datetime(2026, 12, 20, 12, 0, tzinfo=IST)) == datetime(2026, 12, 22, 20, 30, tzinfo=IST)
    assert episode.next_slot(datetime(2026, 12, 22, 21, 0, tzinfo=IST)) == datetime(2026, 12, 25, 20, 30, tzinfo=IST)


# --------------------------------------------------------------------------- the script
def test_the_vajont_pack_makes_an_engineers_cut():
    fc, sc = _script()
    script = load_json(sc.script_path)
    assert script["format"] == "engineers_cut"
    assert sc.word_count >= episode.WORDS[0], sc.word_count  # 12 minutes or more at 150 words a minute
    parts = [sec["part"] for sec in script["sections"]]
    assert [k for i, k in enumerate(parts) if i == 0 or parts[i - 1] != k] == episode.PART_KEYS
    assert next(sec for sec in script["sections"] if sec["part"] == "decide")["title"] == "What would you have done?"
    sources = script["sections"][-1]
    assert sources["part"] == "sources" and sources["beats"][0]["visual"]["headline"] == "Sources"
    assert "Wikipedia" not in sources["beats"][0]["text"]
    series = script["series"]
    assert series["hashtag"] == "#WarnedForYears" and [p["part"] for p in series["parts"]] == [1, 2, 3]
    assert series["parts"][0]["title"] == "Vajont Dam, Part 1/3: Did the Vajont Dam Break?"
    assert [sh["part"] for sh in script["shorts"]] == [1, 2, 3] and script["shorts"][1]["recap"] == "The dam held."
    sb = content.StoryboardAgent().run({"script_path": sc.script_path, "verified_path": fc.verified_path}, "t-run")
    q = content.ContentQualityAgent().run({"script_path": sc.script_path, "storyboard_path": sb.storyboard_path,
                                           "min_words": episode.WORDS[0], "episode_format": "engineers_cut"}, "t-run")
    assert q.passed, q.issues
    assert q.metrics["planned_minutes"] >= 12


def test_a_classic_short_script_fails_the_engineers_cut():
    fc, sc = _script("tacoma-narrows-flutter", fmt="classic")
    sb = content.StoryboardAgent().run({"script_path": sc.script_path, "verified_path": fc.verified_path}, "t-run")
    q = content.ContentQualityAgent().run({"script_path": sc.script_path, "storyboard_path": sb.storyboard_path,
                                           "min_words": episode.WORDS[0], "episode_format": "engineers_cut"}, "t-run")
    issues = " | ".join(q.issues)
    assert not q.passed
    assert "script too short" in issues and "six parts in order" in issues and "no Shorts series" in issues


def test_chat_written_scripts_get_the_engineers_cut_brief_and_checks():
    fc, _ = _script()
    brief = content.chat_script_brief(fc.verified_path, episode_format="engineers_cut")
    assert "series" in brief["script_format"] and "shorts" not in brief["script_format"]
    assert any("engineer's cut" in r for r in brief["rules"])
    errors = content.check_chat_script({"title": "T", "sections": [{"title": "A", "part": "moment", "beats": [{"fact_ids": ["m1"], "text": "One. Two three."}]}] * 3},
                                       load_json(fc.verified_path), "engineers_cut")
    assert any("too short for the engineer's cut" in e for e in errors) and any("Shorts series" in e for e in errors)


# --------------------------------------------------------------------------- the whole episode, rendered
def test_vajont_episode_end_to_end(monkeypatch):
    """The dam episode, made start to finish with the free providers (espeak voice, small frames): a long video of
    10 minutes or more and Parts 1-3 of its Shorts series, packaged and planned, then held for approval."""
    rid = orch.create_run({"topic_slug": "vajont-dam", **CUT})
    out = orch.execute(rid, fresh=True)
    assert out["status"] == "awaiting_approval", orch.run_state(rid)["values"].get("quality")

    with session() as s:
        vids = s.query(Video).filter_by(run_id=rid).all()
        long_v = next(v for v in vids if v.kind == "long")
        shorts = sorted((v for v in vids if v.kind == "short"), key=lambda v: v.metadata_["part"])
        for v in vids:
            assert Path(v.path).exists() and v.qa["passed"], v.qa
            assert v.compliance["passed"], v.compliance
            assert not v.approved
        assert long_v.duration_s >= episode.LONG_MIN_SECONDS, long_v.duration_s
        assert [v.metadata_["title"] for v in shorts] == ["Vajont Dam, Part 1/3: Did the Vajont Dam Break?",
                                                         "Vajont Dam, Part 2/3: Who Saw the Mountain Moving?",
                                                         "Vajont Dam, Part 3/3: What Happened That Night?"]
        for v in shorts:
            assert v.duration_s <= episode.SHORT_MAX_SECONDS + 1, v.duration_s
            assert "#WarnedForYears" in v.metadata_["description"] and "#Shorts" in v.metadata_["description"]
            assert v.metadata_["pinned_comment"].startswith("Watch in order:")
        assert "Next: Vajont Dam, Part 2/3" in shorts[0].metadata_["description"]
        assert shorts[2].metadata_["description"].count("From our full video: ") == 1
        long_meta = long_v.metadata_
        assert long_meta["hashtags"][0] == "#WarnedForYears"
        assert long_meta["series"]["parts"] == [v.metadata_["title"] for v in shorts]
        assert len(long_meta["release_plan"]["days"]) == 3
        chapters = [c["title"] for c in long_meta["chapters"]]
        assert "What would you have done?" in chapters and "Sources" in chapters
        run_folder = Path(long_v.path).parent
    plan = (run_folder / "release_plan.md").read_text(encoding="utf-8")
    assert plan.count("Related video to the full episode") == 3
    captions = [Path(v.captions_path).read_text(encoding="utf-8") for v in shorts]
    assert "PART" not in captions[1]  # the label is drawn on screen, not spoken
    assert "Part 2 tomorrow" in captions[0] and "The dam held" in captions[1] and "The full story is linked below" in captions[2]

    uploads = []
    monkeypatch.setattr(client, "upload_video", lambda vid, path, meta, privacy, publish_at=None, **kw:
                        uploads.append((vid, privacy)) or {"youtube_video_id": f"yt-{vid}"})
    monkeypatch.setattr(client, "post_comment", lambda vid, text: {"posted": True, "text": text})
    out = orch.execute(rid, resume={"approved": True, "privacy": "public"})
    assert out["status"] == "completed"
    assert {u[1] for u in uploads} == {"private"}  # nothing goes public before the calibration uploads and the owner's switch
