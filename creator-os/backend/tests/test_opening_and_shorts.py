"""The HyperFrames opening step (with a stand-in model and CLI) and the Shorts that open on the action and link their full video."""
import json
import subprocess
from pathlib import Path

import pytest

from creator_os.agents import distribution, opening, production
from creator_os.config import reset_settings
from creator_os.db import Publication, Video, session

HTML = """<!doctype html><html><head><script src="https://cdn.jsdelivr.net/npm/gsap@3.15.0/dist/gsap.min.js"></script></head><body>
<div id="root" data-composition-id="main" data-start="0" data-duration="6" data-width="1920" data-height="1080">
<svg id="dam"><rect width="10" height="10"/></svg><h1 id="t" class="clip" data-start="0.5" data-duration="5" data-track-index="0">June 5, 1976</h1></div>
<script>const tl = gsap.timeline({ paused: true }); window.__timelines["main"] = tl;</script></body></html>"""


def test_html_is_taken_only_when_it_is_a_composition():
    assert opening.extract_html(f"Here it is:\n```html\n{HTML}\n```") == HTML
    assert opening.extract_html("```html\n<html><body>hi</body></html>\n```") is None


def test_own_problems_catch_unknown_numbers_media_and_length():
    known = {"5", "1976"}
    assert opening.own_problems(HTML, known, 6) == []
    bad = HTML.replace("June 5, 1976", "Built for 300 years").replace("</svg>", '</svg><img src="x.png">').replace('data-duration="6"', 'data-duration="9"', 1)
    out = " | ".join(opening.own_problems(bad, known, 6))
    assert "300" in out and "images" in out and 'data-duration="6"' in out


def test_check_report_becomes_fix_requests():
    report = {"ok": False, "lint": {"errorCount": 1, "findings": [{"severity": "error", "code": "gsap_animates_clip_element", "message": "x", "fix": "animate a child"}]},
              "layout": {"errorCount": 0, "findings": []}}
    assert opening.check_problems("noise\n" + json.dumps(report) + "\nmore") == ["lint: gsap_animates_clip_element: x Fix: animate a child"]
    assert opening.check_problems(json.dumps({"ok": True, "lint": {"errorCount": 0}})) == []


@pytest.fixture
def run_files(tmp_path, monkeypatch):
    monkeypatch.setenv("CREATOR_OS_OPENING", "hyperframes")
    reset_settings()
    sb = {"title": "Teton", "scenes": [{"id": "ch0", "kind": "chapter", "text": ""}, {"id": "s0_0", "kind": "narration", "text": "On June 5, 1976 the dam failed."}]}
    vm = {"scenes": [{"id": "ch0", "duration": 2.0, "sentences": []},
                     {"id": "s0_0", "duration": 6.0, "sentences": [{"text": "On June 5, 1976 the dam failed.", "start": 0.0, "end": 2.5}]}]}
    facts = {"facts": [{"id": "f1", "claim": "Teton Dam failed on June 5, 1976."}]}
    paths = {}
    for name, d in (("sb", sb), ("vm", vm), ("v", facts)):
        paths[name] = tmp_path / f"{name}.json"
        paths[name].write_text(json.dumps(d))
    return opening.OpeningIn(storyboard_path=str(paths["sb"]), voice_manifest_path=str(paths["vm"]), verified_path=str(paths["v"]))


class FakeLLM:
    def __init__(self, answers):
        self.answers, self.prompts = list(answers), []

    def available(self):
        return True

    def generate(self, prompt, **kw):
        self.prompts.append(prompt)
        return type("R", (), {"text": self.answers.pop(0), "provider": "fake", "model": "m", "tokens_out": 1})()


def fake_cli(monkeypatch, check_reports, render_ok=True):
    calls = []

    def run(args, cwd, timeout):
        calls.append(args[0])
        if args[0] == "init":
            (cwd / "project").mkdir(parents=True, exist_ok=True)
            (cwd / "project" / "hyperframes.json").write_text("{}")
            (cwd / "project" / "index.html").write_text("")
            return subprocess.CompletedProcess(args, 0, "", "")
        if args[0] == "check":
            return subprocess.CompletedProcess(args, 0, json.dumps(check_reports.pop(0)), "")
        out = Path(args[args.index("-o") + 1])
        if render_ok:  # a moving 6 s clip
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=6", "-pix_fmt", "yuv420p", str(out)], check=True)
        return subprocess.CompletedProcess(args, 0 if render_ok else 1, "", "boom")

    monkeypatch.setattr(opening, "_cli", lambda: ["npx"])
    monkeypatch.setattr(opening, "_run", run)
    monkeypatch.setattr(production, "_asset", lambda *a, **k: None)
    return calls


def test_opening_is_fixed_after_a_failed_check_then_rendered(run_files, monkeypatch):
    bad = {"ok": False, "lint": {"errorCount": 1, "findings": [{"severity": "error", "code": "x", "message": "broken"}]}}
    calls = fake_cli(monkeypatch, [bad, {"ok": True}])
    llm = FakeLLM([f"```html\n{HTML}\n```", f"```html\n{HTML}\n```"])
    monkeypatch.setattr(opening, "LLMChain", lambda: llm)
    out = opening.OpeningAgent().execute(run_files, "run_open_ok")
    assert list(out.clips) == ["s0_0"] and Path(out.clips["s0_0"]).exists() and Path(out.clips["s0_0"]).is_absolute()
    assert calls == ["init", "check", "check", "render"] and "broken" in llm.prompts[1]
    assert "0.0-2.5 s: On June 5, 1976" in llm.prompts[0]


def test_opening_gives_up_cleanly(run_files, monkeypatch):
    bad = {"ok": False, "lint": {"errorCount": 1, "findings": [{"severity": "error", "code": "x", "message": "broken"}]}}
    fake_cli(monkeypatch, [bad, bad, bad])
    monkeypatch.setattr(opening, "LLMChain", lambda: FakeLLM([f"```html\n{HTML}\n```"] * 3))
    out = opening.OpeningAgent().execute(run_files, "run_open_fail")
    assert out.clips == {} and "motion graphics" in out.notes[-1]
    monkeypatch.setenv("CREATOR_OS_OPENING", "off")
    reset_settings()
    assert opening.OpeningAgent().execute(run_files, "run_open_off").enabled is False


def test_render_failure_keeps_the_scene(run_files, monkeypatch):
    fake_cli(monkeypatch, [{"ok": True}], render_ok=False)
    monkeypatch.setattr(opening, "LLMChain", lambda: FakeLLM([f"```html\n{HTML}\n```"]))
    out = opening.OpeningAgent().execute(run_files, "run_open_render")
    assert out.clips == {} and "render failed" in out.notes[-1]


# --------------------------------------------------------------------------- Shorts
def test_short_opens_on_the_action_with_its_question():
    from creator_os.media import diagram

    d = diagram.clean({"elements": [{"kind": "rect", "x": 0, "y": 0, "w": 9, "h": 9}] * 3})
    board = [{"text": "The dam swallowed two bulldozers.", "visual": d}, {"text": "Water rose fast.", "visual": {**d, "backdrop": "day"}}]
    plan = {"title": "Why Did a Dam Swallow Two Bulldozers? #Shorts", "hook": "Two bulldozers vanish into a hole.", "payoff": "The core was silt."}
    out = production.short_visuals(plan, ["f1"], {"f1": {"claim": "x"}}, {"f1": "Water rose fast."}, board)
    assert out[0]["title"] == "Why Did a Dam Swallow Two Bulldozers?" and out[0]["join_prev"] and out[0]["t_shift"] == 0.45
    assert diagram.clean({**out[0], "elements": d["elements"]})["t_shift"] == 0.45


def test_short_uses_the_matching_diagram_even_when_the_sources_cite_every_fact():
    board = [
        {"id": "s0", "text": "A concrete channel.", "fact_ids": ["f1"], "visual": {"type": "diagram", "set": "hill"}},
        {"id": "s1", "text": "Water pushed up the slab.", "fact_ids": ["f1"], "visual": {"type": "diagram", "set": "floor"}},
        {"id": "s2", "section": "Sources", "text": "Water pushed up the slab.", "fact_ids": ["f1"], "visual": {"type": "text_reveal"}},
    ]
    plan = {"title": "What happened?", "hook": "What moved?", "lines": ["Water pushed up the slab."],
            "payoff": "The hillside washed out.", "scene_ids": {"hook": "s1", "payoff": "s0"}}
    visuals = production.short_visuals(plan, ["f1"], {"f1": {}}, {}, board)
    assert [v["set"] for v in visuals] == ["floor", "floor", "hill"]


def test_shorts_link_their_full_video(monkeypatch):
    from creator_os.youtube import client

    with session() as s:
        s.add(Video(id="vid_long", run_id="r", topic_id="t", path="l.mp4", kind="long", metadata_={"title": "Teton"}))
        s.add(Video(id="vid_short", run_id="r", topic_id="t", path="s.mp4", kind="short", parent_id="vid_long",
                    metadata_={"title": "Why? #Shorts", "description": f"Hook.\n\n{distribution.FULL_VIDEO}Teton\n\nSources\nx"}))
        s.add(Publication(video_id="vid_long", idempotency_key="upload:vid_long", status="uploaded", youtube_video_id="LONG123"))
    meta = distribution._link_full_video("vid_short", {"description": f"Hook.\n\n{distribution.FULL_VIDEO}Teton\n\nSources\nx"})
    assert f"{distribution.FULL_VIDEO}Teton\nhttps://youtu.be/LONG123\n" in meta["description"]
    assert distribution._link_full_video("vid_short", meta) == meta  # never twice
    with session() as s:
        short = s.get(Video, "vid_short")
        assert "youtu.be/LONG123" in short.metadata_["description"]
        short.approved = True
        short.qa = short.compliance = {"passed": True}
    monkeypatch.setattr(client, "upload_video", lambda *args, **kwargs: {"deduplicated": True, "youtube_video_id": "SHORT123"})
    result = distribution.YouTubePublishingAgent().run({"video_ids": ["vid_short"], "approved_by_owner": True}, "r")
    task = result.results[0]["related_video_task"]
    assert task["studio"] == "https://studio.youtube.com/video/SHORT123/edit"
    assert task["episode"] == "https://youtu.be/LONG123"
    assert "comment" not in result.results[0]


def test_growth_keeps_short_retention_separate_and_preserves_metrics_on_curve_failure(monkeypatch):
    from creator_os.youtube import client

    with session() as s:
        for i in range(4):
            s.add(Video(id=str(i), run_id="r", topic_id="t", kind="long" if i == 3 else "short",
                        path="test.mp4", duration_s=25 if i < 3 else 240))
            s.add(Publication(video_id=str(i), idempotency_key=f"upload:{i}", status="uploaded", youtube_video_id=str(i)))

    def curve(vid, start, end):
        if vid == "1":
            raise RuntimeError("curve unavailable")
        return [[0.2, 1.1, 0], [0.4, 0.5, 0]]

    monkeypatch.setattr(client, "video_analytics", lambda vid, *args: {"engagedViews": 140, "averageViewPercentage": 40 + int(vid)})
    monkeypatch.setattr(client, "retention_curve", curve)
    out = distribution.AnalyticsAgent().run({}, "r")
    assert out.snapshots == 4 and len(out.errors) == 1
    report = distribution.GrowthOptimizationAgent().run({}, "r")
    assert any("short: median 41.0%" in rec for rec in report.recommendations)
    assert any("long: 1 of 3" in rec for rec in report.recommendations)
    assert any("110% to 50%" in rec for rec in report.recommendations)
    assert "30s" not in next(r["watchRatio"] for r in report.table if r["video_id"] == "0")


def test_a_comment_that_fails_never_fails_the_upload():
    from creator_os.youtube import client

    class Boom:
        def commentThreads(self):
            raise RuntimeError("comments are off")

    assert client.post_comment("x", "hi", yt=Boom()).startswith("failed")


# --------------------------------------------------------------------------- sound
def test_sound_effects_follow_what_happens_on_screen(tmp_path):
    import wave

    from creator_os.media import sfx

    spec = {"type": "diagram", "camera": [0, 0, 800, 450], "elements": [
        {"kind": "burst", "at": 0.5}, {"kind": "crack", "at": 0.2, "enter": "draw"}, {"kind": "label", "at": 0.1, "enter": "drop"},
        {"kind": "rect", "at": 0.3, "enter": "drop"}, {"kind": "water", "at": 0.0, "level": [500, 300]}]}
    ev = sfx.scene_events(spec, 10.0, 8.0)
    names = [n for _, n, _ in ev]
    assert names[0] == "whoosh" and {"impact", "crack"} <= set(names) and "rumble" not in names and len(ev) <= 5  # the whoosh beats the rumble at the same moment
    assert all(10.0 <= t < 18.0 for t, _, _ in ev) and all(b[0] - a[0] >= 0.25 for a, b in zip(ev, ev[1:]))
    assert sfx.scene_events({"type": "title", "title": "x"}, 0, 5) == []
    assert sfx.scene_events(spec, 2.0, 8.0, opened=True) == [(2.0, "impact", 0.8)]
    out = sfx.build_track(ev + [(-1, "tick", 1.0), (99, "impact", 1.0)], 20.0, tmp_path / "s.wav")
    with wave.open(str(out)) as w:
        assert w.getnchannels() == 2 and abs(w.getnframes() / w.getframerate() - 20.0) < 0.1


def test_shorts_beat_builds_to_a_hit(tmp_path):
    import wave

    import numpy as np

    from creator_os.providers import music

    out = music.generate(tmp_path / "m.wav", 30, mood="drive", hit_at=24.0)
    with wave.open(str(out)) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), np.int16).reshape(-1, 2)[:, 0].astype(float)
    loud = lambda a, b: np.sqrt(np.mean(x[int(a * music.SR):int(b * music.SR)] ** 2))  # noqa: E731
    assert loud(24.0, 25.0) > loud(4.0, 5.0) * 1.3, "busier and harder at the payoff"


def test_mix_takes_the_effects_track(tmp_path):
    from creator_os.media import render, sfx
    from creator_os.providers import music

    v = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=160x90:d=3", "-pix_fmt", "yuv420p", str(v)], check=True)
    voice = tmp_path / "n.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=f=220:d=3", str(voice)], check=True)
    out = render.mix_and_mux(v, voice, music.generate(tmp_path / "m.wav", 4, mood="drive", hit_at=2), tmp_path / "o.mp4",
                             sfx=sfx.build_track([(0.5, "impact", 1.0)], 4, tmp_path / "s.wav"))
    st = render.probe(out)["streams"]
    assert {s["codec_type"] for s in st} == {"video", "audio"}


def test_loud_hits_stay_under_the_peak_limit(tmp_path):
    """A drum hit plus an impact on a loud line used to push a Short over QA's -0.5 dBFS true peak."""
    from creator_os.media import render, sfx
    from creator_os.providers import music

    v = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=160x90:d=6", "-pix_fmt", "yuv420p", str(v)], check=True)
    voice = tmp_path / "n.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=f=180:d=6", "-af", "volume=6dB", str(voice)], check=True)
    out = render.mix_and_mux(v, voice, music.generate(tmp_path / "m.wav", 7, mood="drive", hit_at=3), tmp_path / "o.mp4",
                             sfx=sfx.build_track([(0.0, "impact", 1.0), (3.0, "impact", 1.0)], 7, tmp_path / "s.wav"), sfx_db=0)
    assert render.loudness(out)["true_peak_dbfs"] <= -0.5


# --------------------------------------------------------------------------- playlists
def test_videos_go_to_their_series_once():
    from creator_os.youtube import playlists

    assert playlists.series_for("Teton Dam 1976: The Core That Washed Away")[0] == "Dam Failures"
    assert playlists.series_for("82 Seconds That Doomed Columbia: The Foam Strike shuttle")[0] == "Space Disasters"
    assert playlists.series_for("Ronan Point 1968: One Gas Blast Took a Whole Corner tower block")[0] == "Building Collapses"
    assert playlists.series_for("The Map That Stopped an Epidemic")[0] == "Engineering Investigations"

    calls = []

    class Req:
        def __init__(self, out):
            self.out = out

        def execute(self):
            return self.out

    class YT:
        def playlists(self):
            yt = self

            class P:
                def list(self, **k):
                    calls.append("list")
                    return Req({"items": []})

                def list_next(self, req, res):
                    return None

                def insert(self, **k):
                    calls.append(("make", k["body"]["snippet"]["title"]))
                    return Req({"id": "PL1"})
            return P()

        def playlistItems(self):
            class I:
                def insert(self, **k):
                    calls.append(("add", k["body"]["snippet"]["resourceId"]["videoId"]))
                    return Req({})
            return I()

    assert playlists.add_to_series("v1", "Teton Dam", yt=YT()) == "added to Dam Failures"
    assert playlists.add_to_series("v2", "Vajont Dam", yt=YT()) == "added to Dam Failures"
    assert playlists.add_to_series("v1", "Teton Dam", yt=YT()) == "already in Dam Failures"
    assert calls == ["list", ("make", "Dam Failures"), ("add", "v1"), ("add", "v2")]  # made once, each video once


def test_a_short_with_more_lines_than_facts_is_built(tmp_path, monkeypatch):
    """Malpasset's first Short had 3 spoken lines and 2 facts; the clip names ran off the end of the fact list."""
    from creator_os.agents.common import sentences

    def fake_voice(texts, out_dir, prefix, run_id):
        t, parts = 0.0, []
        for x in texts:
            for s_ in sentences(x):
                parts.append({"text": s_, "start": t, "end": t + 2})
                t += 2.2
        return {"wav": "x.wav", "duration": t, "sentences": parts, "provider": "fake"}

    seen = []
    monkeypatch.setattr(production, "synthesize_lines", fake_voice)
    monkeypatch.setattr(production.render, "render_scenes", lambda jobs, workers=1: seen.append(len(jobs)) or (_ for _ in ()).throw(RuntimeError("stop")))
    script = {"sections": [{"title": "S", "beats": [{"fact_ids": ["f1"], "text": "A."}, {"fact_ids": ["f2"], "text": "B."}]}],
              "shorts": [{"title": "Why?", "hook": "It opens.", "fact_ids": ["f1", "f2"], "lines": ["One.", "Two.", "Three."], "payoff": "So."}]}
    (tmp_path / "s.json").write_text(json.dumps(script))
    (tmp_path / "v.json").write_text(json.dumps({"facts": [{"id": "f1", "claim": "x"}, {"id": "f2", "claim": "y"}]}))
    with pytest.raises(RuntimeError, match="stop"):
        production.ShortsGenerationAgent().execute(production.ShortsIn(script_path=str(tmp_path / "s.json"), verified_path=str(tmp_path / "v.json"), count=1), "run_lines")
    assert seen == [5]  # hook, three lines, payoff
