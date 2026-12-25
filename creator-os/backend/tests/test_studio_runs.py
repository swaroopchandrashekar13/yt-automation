"""Script-only runs for the studio (yt-automation): per-channel briefs, the early stop and Private-only uploads."""
import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from creator_os import studio_export
from creator_os.agents import content, onscreen
from creator_os.agents.common import run_dir
from creator_os.api.main import app
from creator_os.config import reset_settings
from creator_os.db import AgentRun, Publication, Run, Topic, session
from creator_os.orchestrator import graph as orch
from creator_os.youtube import client

H = {"Authorization": "Bearer test-token"}
HARD = {"slug": "hard-light", "name": "Hard Light", "handle": "@HardLightStories", "about": "turning points", "tone": "tense",
        "opening": "inside the worst minute", "structure": "a countdown", "ending": "on the decision", "words": {"min": 500, "max": 900}}


@pytest.fixture
def c():
    return TestClient(app)


def test_a_script_only_run_stops_before_any_video_work(c, tmp_path):
    channel = {**HARD, "words": {"min": 300, "max": 900}}  # the sample pack makes a short script
    rid = c.post("/api/runs", json={"topic_slug": "mars-climate-orbiter-units", "stop_after": "script", "channel": channel}, headers=H).json()["run_id"]
    assert orch.execute(rid, fresh=True)["status"] == "completed"
    with session() as s:
        agents = {a.agent for a in s.query(AgentRun).filter_by(run_id=rid)}
        assert {"research", "fact_check", "scriptwriter", "storyboard", "content_quality"} <= agents
        assert not agents & {"voice", "voice_generation", "video_generation", "youtube_publishing"}
        assert s.query(Topic).filter_by(run_id=rid).one().status == "produced"  # no channel gets the same story twice
    assert not (run_dir(rid) / "audio").exists()
    out = studio_export.export(str(run_dir(rid)), "hard-light", tmp_path, channel_name="Hard Light")
    assert "fact: true" in out.read_text(encoding="utf-8")


def test_an_ordinary_run_still_goes_on_to_the_voice_step():
    passed = {"quality": {"passed": True}, "params": {}}
    assert orch.route_quality(passed) == "voice"
    assert orch.route_quality({**passed, "params": {"stop_after": "script"}}) == "script_ready"


def test_asking_twice_for_the_same_story_returns_the_same_run(c):
    body = {"topic_title": "The night the mill closed", "stop_after": "script", "client_ref": "studio-7", "channel": HARD}
    first = c.post("/api/runs", json=body, headers=H).json()
    again = c.post("/api/runs", json=body, headers=H).json()
    assert again["run_id"] == first["run_id"] and again["existing"]
    c.post(f"/api/runs/{first['run_id']}/cancel", headers=H)
    assert c.post("/api/runs", json=body, headers=H).json()["run_id"] != first["run_id"]


@pytest.mark.parametrize("extra", [{"stop_after": "voice"}, {"channel": "hard-light"}, {"channel": {"name": ""}},
                                   {"channel": {**HARD, "words": {"min": 10, "max": 20}}}, {"channel": {**HARD, "words": {"min": "x"}}}])
def test_bad_studio_parameters_are_refused(c, extra):
    assert c.post("/api/runs", json={"topic_title": "T", **extra}, headers=H).status_code == 400


def test_never_writes_for_fatal_flaws(c):
    r = c.post("/api/runs", json={"topic_title": "T", "channel": {"name": "Fatal Flaws", "handle": "@FatalFlawsDocs"}}, headers=H)
    assert r.status_code == 400 and "must never touch" in r.json()["detail"]
    with session() as s:
        assert s.query(Run).count() == 0


def test_each_channel_gets_its_own_script_instructions(monkeypatch, tmp_path):
    prompts = []

    class FakeLLM:
        def available(self, grounded=False):
            return True

        def generate(self, prompt, **kw):
            prompts.append(prompt)
            raise RuntimeError("stop here")

    monkeypatch.setattr(content, "LLMChain", FakeLLM)
    monkeypatch.setattr(content.ScriptwritingAgent, "max_retries", 0, raising=False)
    path = tmp_path / "verified.json"
    path.write_text(json.dumps({"title": "T", "angle": "A", "sections": [], "facts": [{"id": "f1", "claim": "It rained."}]}), encoding="utf-8")
    agent = content.ScriptwritingAgent()
    for channel in (HARD, {**HARD, "name": "Fortune and Folly", "tone": "dry", "opening": "on the price"}, {}):
        with pytest.raises(RuntimeError):
            agent.execute(content.ScriptIn(topic_id="t", verified_path=str(path), channel=channel), "run_x")
    hard, folly, own = prompts
    assert "inside the worst minute" in hard and "500 to 900 words" in hard and "It rained." in hard
    assert "on the price" in folly and "inside the worst minute" not in folly
    assert "name the specific flaw" in own and "name the specific flaw" not in hard  # this app's own prompt is unchanged


def test_private_only_beats_every_other_privacy(monkeypatch, tmp_path):
    meta = {"title": "T", "description": "D"}
    when = datetime(2027, 1, 5, tzinfo=timezone.utc)
    monkeypatch.setenv("CREATOR_OS_PRIVATE_ONLY", "true")
    reset_settings()
    for privacy in ("public", "unlisted", "private"):
        status = client.build_body(meta, privacy, when)["status"]
        assert status["privacyStatus"] == "private" and "publishAt" not in status
    sent = {}

    class Fake:
        def videos(self):
            return self

        def insert(self, **kw):
            sent.update(kw["body"]["status"])
            return object()

    monkeypatch.setattr(client, "channel_info", lambda yt=None: {"id": "UC1", "title": "Hard Light", "handle": "@hardlightstories"})
    monkeypatch.setattr(client, "resumable_upload", lambda request: {"id": "yt1"})
    mp4 = tmp_path / "v.mp4"
    mp4.write_bytes(b"0" * 64)
    client.upload_video("v1", str(mp4), meta, "public", when, yt=Fake())
    assert sent["privacyStatus"] == "private" and "publishAt" not in sent
    with session() as s:
        pub = s.query(Publication).one()
        assert pub.privacy == "private" and pub.publish_at is None


def test_words_on_screen_end_at_a_natural_break():
    h = studio_export._headline
    assert h("The bridge fell.") == "The bridge fell."
    assert h("On the twenty third of September 1999, a NASA spacecraft fired its main engine and went quiet.") == "On the twenty third of September 1999"
    no_break = h("The navigators saw that the numbers were slightly off during the whole long cruise to the planet")
    assert no_break.endswith("…") and len(no_break) <= 70


# --- the words on screen, and the Short ------------------------------------------------------
LINE, FACT = "Eight hundred dollars. That is what he was paid, on 12 April 1976.", "Wayne received $800 for his 10% share."


@pytest.mark.parametrize("scene", [
    {"kind": "stat", "value": "$800", "label": "what Wayne was paid"}, {"kind": "date", "value": "12 April 1976", "label": "the share goes back"},
    {"kind": "compare", "items": [{"value": "10%", "label": "his share"}, {"value": "$800", "label": "his payment"}]},
    {"kind": "list", "title": "What he had", "items": ["A share", "A vote"]}, {"kind": "text", "text": "Paid in full"}])
def test_good_scenes_pass(scene):
    out, why = onscreen.check(scene, LINE, FACT)
    assert out and not why and out["kind"] == scene["kind"]


@pytest.mark.parametrize("scene, why", [
    ({"kind": "stat", "value": "$900", "label": "what Wayne was paid"}, "number"),
    ({"kind": "stat", "value": "$800", "label": "what Wayne was paid for giving up the"}, "cut off"),
    ({"kind": "stat", "value": "Eight hundred dollars", "label": "x"}, "characters"),
    ({"kind": "text", "text": "That is what he…"}, "cut off"),
    ({"kind": "text", "text": "Eight hundred dollars. That is what he was"}, "beginning"),
    ({"kind": "quote", "text": "I regret nothing", "attribution": "Wayne"}, "exactly"),
    ({"kind": "compare", "items": [{"value": "10%", "label": "his share"}]}, "exactly 2"),
    ({"kind": "explosion"}, "unknown"), (None, "not a scene")])
def test_bad_scenes_are_refused_with_a_reason(scene, why):
    out, reason = onscreen.check(scene, LINE, FACT)
    assert out is None and why in reason


class Planner:
    """Plays the model: a first answer, then a corrected one."""

    def __init__(self, *answers):
        self.answers, self.prompts = list(answers), []

    def available(self, grounded=False):
        return True

    def generate(self, prompt, **kw):
        self.prompts.append(prompt)
        answer = self.answers.pop(0)

        class R:
            provider, model, tokens_out = "fake", "fake", 1

            @staticmethod
            def json():
                return answer
        return R


def test_a_bad_scene_gets_one_more_try_with_the_reason():
    beats = [{"id": i, "section": "", "text": LINE, "fact_ids": ["f1"]} for i in ("a", "b")]
    good = {"kind": "stat", "value": "$800", "label": "what Wayne was paid"}
    llm = Planner({"a": good, "b": {**good, "value": "$999"}}, {"b": {"kind": "text", "text": "Paid in full"}})
    shown, notes = onscreen.plan("T", beats, {"f1": {"claim": FACT}}, llm)
    assert shown["a"]["value"] == "$800" and shown["b"]["text"] == "Paid in full" and not notes
    assert "number that isn't in the line" in llm.prompts[1]
    shown, notes = onscreen.plan("T", beats, {"f1": {"claim": FACT}}, Planner({"a": good}, {}))
    assert set(shown) == {"a"} and len(notes) == 1


def test_a_studio_storyboard_carries_its_words_and_a_short_of_its_own(monkeypatch, tmp_path):
    facts = [{"id": f"f{i}", "claim": f"Fact {i} is about {i}0 ships.", "sources": ["s1"], "verification": {}} for i in range(1, 4)]
    run = run_dir("run_studio")
    (run / "research").mkdir(parents=True, exist_ok=True)
    (run / "script").mkdir(exist_ok=True)
    verified, script = run / "research" / "verified.json", run / "script" / "script.json"
    verified.write_text(json.dumps({"title": "T", "facts": facts, "sources": [{"id": "s1", "title": "S", "url": "https://example.org"}]}), encoding="utf-8")
    script.write_text(json.dumps({"title": "T", "sections": [
        {"title": "One", "beats": [{"fact_ids": ["f1"], "text": "There were 10 ships."}]},
        {"title": "The second part: everything that came after the first one", "beats": [{"fact_ids": ["f2"], "text": "There were 20 ships."}]}],
        "shorts": [{"title": "How many ships?", "hook": "Ten ships left.", "lines": ["Then 20 ships."], "payoff": "In the end, 30 ships.", "fact_ids": ["f1", "f2", "f3"]}]}),
        encoding="utf-8")
    stat = lambda n: {"kind": "stat", "value": str(n), "label": "ships at sea"}  # noqa: E731
    llm = Planner({"s0_0": stat(10), "s1_0": stat(20), "short_0": {"kind": "text", "text": "Ships leave"}, "short_1": stat(20), "short_2": stat(30)})
    monkeypatch.setattr(content, "LLMChain", lambda: llm)
    content.StoryboardAgent().execute(content.StoryboardIn(script_path=str(script), verified_path=str(verified), draw=False), "run_studio")
    assert len(llm.prompts) == 1
    story = studio_export.build_story(run, "hard-light", channel_name="Hard Light")
    main, short = [s for s in story["scenes"] if not s.get("short_only")], [s for s in story["scenes"] if s.get("short_only")]
    assert [s["kind"] for s in main] == ["stat", "chapter", "stat", "end"] and main[0]["value"] == "10"  # opens on the first line, no silent card
    assert main[1]["title"] == "The second part"
    assert [s["narration"] for s in short] == ["Ten ships left.", "Then 20 ships.", "In the end, 30 ships.", "The full story is on Hard Light."]
    assert all(s["sources"] for s in short[:-1]) and not any(s.get("short") for s in story["scenes"]) and story["short_title"] == "How many ships?"


def test_research_for_a_channel_explains_first_hand_sources(monkeypatch):
    from creator_os.providers import research
    prompts = []

    class Chain:
        def available(self, grounded=False):
            return True

        def generate(self, prompt, **kw):
            prompts.append(prompt)
            raise RuntimeError("stop here")
    monkeypatch.setattr(research, "LLMChain", Chain)
    for note in ("a minute-by-minute timeline", ""):
        with pytest.raises(RuntimeError):
            research.live_research("T", "A", note)
    assert "a minute-by-minute timeline" in prompts[0] and "first-hand" in prompts[0] and "first-hand" not in prompts[1]
    assert "news" not in content.RELIABLE  # the bar itself hasn't moved


def test_a_script_far_below_the_channels_length_is_not_accepted(c):
    assert orch.least_words({"params": {}}) == 250 and orch.least_words({"params": {"channel": {"words": {"min": 600}}}}) == 450
    long = {**HARD, "words": {"min": 2000, "max": 3000}}
    rid = c.post("/api/runs", json={"topic_slug": "mars-climate-orbiter-units", "stop_after": "script", "channel": long}, headers=H).json()["run_id"]
    assert orch.execute(rid, fresh=True)["status"] == "failed"
    with session() as s:
        assert "script too short" in s.get(Run, rid).error and "at least 1500" in s.get(Run, rid).error
        assert s.query(Topic).filter_by(run_id=rid).one().status != "produced"     # so it can be researched again


# --- Fatal Flaws on the same app --------------------------------------------------------------
def test_fatal_flaws_uploads_as_it_always_has_when_nothing_is_set(monkeypatch):
    for k in ("CREATOR_OS_BLOCKED_HANDLES", "CREATOR_OS_OWNER_ANSWERS"):
        monkeypatch.delenv(k)
    reset_settings()
    assert not client.is_blocked("@FatalFlawsDocs")
    status = client.build_body({"title": "T", "description": "D"}, "public", None)["status"]
    assert status == {"privacyStatus": "public", "embeddable": True, "license": "youtube", "selfDeclaredMadeForKids": False,
                      "containsSyntheticMedia": True}


def test_a_studio_channel_can_never_be_fatal_flaws_whatever_is_blocked(c, monkeypatch):
    monkeypatch.setenv("CREATOR_OS_BLOCKED_HANDLES", "")
    reset_settings()
    r = c.post("/api/runs", json={"topic_title": "T", "channel": {"name": "Fatal Flaws", "handle": "@fatalflawsdocs"}}, headers=H)
    assert r.status_code == 400


def test_one_heavy_job_at_a_time(monkeypatch):
    import threading
    import time

    from creator_os import heavy
    order = []

    def job(name):
        with heavy.heavy(name):
            order.append(f"{name} in")
            time.sleep(0.2)
            order.append(f"{name} out")
    a = threading.Thread(target=job, args=("a",))
    a.start()
    time.sleep(0.05)
    job("b")
    a.join()
    assert order == ["a in", "a out", "b in", "b out"] and not heavy.current
    assert {"voice", "render_scenes", "edit_video", "shorts"} <= orch.HEAVY_STEPS and "research" not in orch.HEAVY_STEPS
