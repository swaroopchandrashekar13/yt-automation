"""Packaging for search and suggested views (docs/GROWTH_STRATEGY.md): a searchable, honest title; a keyword-first
description with chapters, sources and 3 hashtags; short thumbnail text; Shorts hook titles; re-packaging before approval."""
import json

import pytest
from fastapi.testclient import TestClient

from creator_os.agents import distribution, production
from creator_os.agents.distribution import SENSATIONAL, SEOAgent, _clean_title, _hashtag, _thumbnail_text, _with_brand
from creator_os.api.main import app
from creator_os.db import Channel, Run, Video, session
from creator_os.orchestrator import graph as orch
from creator_os.providers.llm import LLMChain, LLMResult

H = {"Authorization": "Bearer test-token"}
TOPIC = "The Hyatt Regency Walkway Collapse"
SCRIPT = {"title": f"{TOPIC}: One Change, Double the Load", "topic_title": TOPIC,
          "angle": "A late change doubled the load on one connection.",
          "sections": [{"title": "Intro", "beats": [{"text": "On July 17, 1981, two walkways fell.", "fact_ids": ["f1"]}]}],
          "sources": [{"title": "NBS report", "publisher": "NIST", "url": "https://www.nist.gov/x"}]}
SHORTS = [{"title": "The Rod Change That Doubled the Load", "hook": "One drawing change doubled the load."},
          {"title": "Approved Over the Phone", "hook": "The change was approved by phone."}]
CHAPTERS = [{"start": 0, "title": "The day"}, {"start": 30, "title": "The design"}, {"start": 70, "title": "The change"},
            {"start": 120, "title": "After"}]
NICHE = "one engineering failure and the design flaw behind it, in every video"


def _inputs(tmp_path, **kw) -> dict:
    p = tmp_path / "script.json"
    p.write_text(json.dumps(SCRIPT))
    return {"script_path": str(p), "chapters": CHAPTERS, "duration_s": 200, "shorts": SHORTS, **kw}


@pytest.fixture
def brand():
    with session() as s:
        s.add(Channel(name="Fatal Flaws", brand={"name": "Fatal Flaws"}, niche=NICHE))


def _fake_llm(monkeypatch, payload: dict) -> list:
    prompts = []
    monkeypatch.setattr(LLMChain, "available", lambda self, grounded=False: True)
    monkeypatch.setattr(LLMChain, "generate", lambda self, prompt, *a, **k: prompts.append(prompt) or LLMResult(json.dumps(payload), "fake", "fake-1"))
    return prompts


def test_offline_packaging_follows_the_strategy(tmp_path, brand):
    out = SEOAgent().run(_inputs(tmp_path), "run_seo_offline")
    long = out.long
    assert long["title"] == SCRIPT["title"] and len(long["title"]) <= 70 and not SENSATIONAL.search(long["title"])
    desc = long["description"]
    assert desc.startswith(SCRIPT["angle"]) and "\n\nChapters\n0:00 The day" in desc and "\n\nSources\n- NBS report" in desc
    assert f"Fatal Flaws: {NICHE}. Sources are linked above." in desc and "AI voice" in desc
    assert long["hashtags"] == ["#TheHyattRegencyWalkwayCollapse", "#FatalFlaws"] and desc.endswith("#TheHyattRegencyWalkwayCollapse #FatalFlaws")
    assert desc.index("AI voice") < desc.index("#FatalFlaws")  # the disclosure stays above the hashtags
    assert {"the hyatt regency walkway collapse explained", "engineering failure", "fatal flaws"} <= set(long["tags"])
    t = long["thumbnail_text"]
    assert t == t.upper() and len(t) <= 22 and 1 <= len(t.split()) <= 4
    for sh in out.shorts:
        assert sh["title"].endswith(" #Shorts") and len(sh["title"]) <= 64
        assert f"From our full video: {long['title']}" in sh["description"] and sh["description"].endswith("#Shorts #TheHyattRegencyWalkwayCollapse #FatalFlaws")


def test_llm_packaging_is_checked_before_use(tmp_path, monkeypatch, brand):
    prompts = _fake_llm(monkeypatch, {
        "title": "SHOCKING: You won't believe this collapse", "summary": "  Two walkways fell in 1981.  You'll see why. ",
        "tags": ["hyatt regency collapse", "Hyatt Regency Collapse"], "hashtags": ["#hyatt regency", "Structural Engineering!", "#Third"],
        "thumbnail_text": "ONE ROD CHANGE KILLED EVERYONE THAT DAY", "shorts_titles": ["The drawing change nobody rechecked", "x " * 60]})
    out = SEOAgent().run(_inputs(tmp_path), "run_seo_llm")
    assert "<name people search for> <year>: <specific hook>" in prompts[0] and "One specific question" in prompts[0] and "thumbnail_text" in prompts[0] and "Fatal Flaws" in prompts[0]
    assert out.long["title"] == SCRIPT["title"]  # clickbait from the model is not used
    assert out.long["description"].startswith("Two walkways fell in 1981. You'll see why.")
    assert out.long["hashtags"] == ["#HyattRegency", "#StructuralEngineering", "#FatalFlaws"]  # 3 at most, the brand last
    assert out.long["tags"].count("hyatt regency collapse") == 1
    assert len(out.long["thumbnail_text"]) <= 22 and len(out.long["thumbnail_text"].split()) <= 4
    assert out.shorts[0]["title"] == "The drawing change nobody rechecked #Shorts" and len(out.shorts[1]["title"]) <= 64


def test_good_llm_packaging_is_kept(tmp_path, monkeypatch, brand):
    _fake_llm(monkeypatch, {"title": "One Rod Change Doubled the Load: The Hyatt Regency Collapse",
                            "summary": "In 1981 a late design change doubled the load on one hanger connection. You'll see how.",
                            "tags": ["hyatt regency collapse"], "hashtags": ["#HyattRegency", "#StructuralEngineering"],
                            "thumbnail_text": "Double the load", "thumbnail_alt": "One rod changed", "shorts_titles": []})
    drawn = []
    monkeypatch.setattr(production, "render_thumbnail_variants", lambda rid, headline, sb, record_assets, alternate: drawn.append((headline, sb, record_assets, alternate)))
    out = SEOAgent().run(_inputs(tmp_path, storyboard_path="sb.json"), "run_seo_good")
    assert out.long["title"] == "One Rod Change Doubled the Load: The Hyatt Regency Collapse"
    assert out.long["thumbnail_variants"]["thumb_b.jpg"] == "ONE ROD CHANGED"
    assert drawn == [("DOUBLE THE LOAD", "sb.json", False, "ONE ROD CHANGED")]
    assert out.shorts[0]["title"] == "The Rod Change That Doubled the Load #Shorts"  # no model title: the script's one


def test_helpers():
    assert _hashtag("Apollo 13's oxygen tank") == "#Apollo13SOxygenTank" or _hashtag("Apollo 13 oxygen tank") == "#Apollo13OxygenTank"
    assert _hashtag("!!") == ""
    long_title = _clean_title("The Rod Change That Doubled the Load", "fallback title for the video", TOPIC)
    assert long_title.startswith("The Rod Change That Doubled the Load: The Hyatt Regency") and len(long_title) <= 70  # hook, then the name
    assert _clean_title("How NASA Lost a Probe: The Mars Climate Orbiter", "fb title is long enough", "Mars Climate Orbiter").startswith("How NASA")
    fb = "Pounds Versus Newtons: The Mars Climate Orbiter"
    assert _clean_title("How NASA LOST a Probe: The Mars Climate Orbiter", fb, "Mars Climate Orbiter") == fb  # two all-caps words: shouting
    assert _clean_title("x", "A Fallback Without the Name", "Mars Climate Orbiter") == "A Fallback Without the Name: Mars Climate Orbiter"
    assert _thumbnail_text("", "A 16-Bit Overflow: Ariane 5 Flight 501", "Ariane 5 Flight 501") == "A 16-BIT OVERFLOW"
    assert _with_brand("Short title", "Fatal Flaws") == "Short title | Fatal Flaws"
    assert _with_brand("x" * 70, "Fatal Flaws") == "x" * 70 and _with_brand("Fatal Flaws: Intro", "Fatal Flaws") == "Fatal Flaws: Intro"
    assert _thumbnail_text("", "x", "") == "X"


@pytest.fixture
def waiting_run(tmp_path, monkeypatch, brand):
    with session() as s:
        r = Run(params={}, status="awaiting_approval")
        s.add(r)
        s.flush()
        long_v = Video(run_id=r.id, topic_id="top_1", kind="long", path="long.mp4", metadata_={"title": "Old"})
        s.add(long_v)
        s.flush()
        short_v = Video(run_id=r.id, topic_id="top_1", kind="short", path="s.mp4", parent_id=long_v.id, metadata_={"title": "Old #Shorts"})
        s.add(short_v)
        s.flush()
        ids = (r.id, long_v.id, short_v.id)
    inp = _inputs(tmp_path)
    monkeypatch.setattr(orch, "run_state", lambda rid: {"values": {
        "script": {"script_path": inp["script_path"]}, "edit": {"chapters": CHAPTERS, "duration_s": 200},
        "shorts": {"shorts": SHORTS[:1]}, "storyboard": {"storyboard_path": "sb.json"}, "fact_check": {"verified_path": "v.json"},
        "videos": {"long": ids[1], "shorts": [ids[2]]}}})
    monkeypatch.setattr(production, "render_thumbnail_variants", lambda *a, **k: [])
    checked = []
    monkeypatch.setattr(distribution.ComplianceAgent, "run",
                        lambda self, p, rid: checked.append(p["video_id"]) or distribution.ComplianceOut(passed=True, checks=[]))
    return ids, checked


def test_refresh_repackages_a_waiting_run(waiting_run):
    (rid, long_id, short_id), checked = waiting_run
    r = TestClient(app).post(f"/api/runs/{rid}/refresh-seo", headers=H)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["hashtags"][-1] == "#FatalFlaws" and set(body["videos"]) == {long_id, short_id}
    assert all(v["compliance_passed"] for v in body["videos"].values()) and checked == [long_id, short_id]
    with session() as s:
        assert s.get(Video, long_id).metadata_["title"] == SCRIPT["title"]  # no ' | Fatal Flaws' ending (CREATOR_OS_SEO_BRAND_SUFFIX)
        assert s.get(Video, long_id).metadata_["description"].endswith("#FatalFlaws")
        assert s.get(Video, short_id).metadata_["title"].endswith("#Shorts")


def test_refresh_refuses_approved_or_unfinished_runs(waiting_run):
    (rid, long_id, _), _ = waiting_run
    c = TestClient(app)
    with session() as s:
        s.get(Video, long_id).approved = True
    assert c.post(f"/api/runs/{rid}/refresh-seo", headers=H).status_code == 409
    assert c.post("/api/runs/run_missing/refresh-seo", headers=H).status_code == 404


def test_tags_fit_youtubes_count_with_quotes():
    """Sayano-Shushenskaya's 17 long tags were 480 by plain length but 509 the way YouTube counts them, and the upload was refused."""
    from creator_os.agents.distribution import _fit_tags, _tag_cost

    tags = ["the sayano-shushenskaya turbine disaster explained"] * 3 + [f"sayano-shushenskaya turbine failure {i}" for i in range(20)]
    kept = _fit_tags(tags)
    assert sum(_tag_cost(t) for t in kept) <= 480 < 500
