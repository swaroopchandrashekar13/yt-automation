import pytest

from creator_os import episode, quick
from creator_os.agents.common import save_json
from creator_os.orchestrator.graph import least_words


def test_format_and_scope():
    p = {"episode_format": episode.QUICK}
    assert least_words({"params": p}) == 170
    assert episode.episode_format(dict(p, channel={"name": "Other"})) == episode.CLASSIC
    assert least_words({"params": {}}) == 250
    assert least_words({"params": {"episode_format": episode.ENGINEERS_CUT}}) == 1800


def test_director_cannot_supply_files(tmp_path):
    assert quick.shot({"shot": {"kind": "photo", "file": "../private"}}, "safe.mp4")["file"] == "safe.mp4"
    assert quick.shot({"shot": {"kind": "brake", "stage": "ask", "file": "../private"}}, "") == dict(kind="brake", stage="ask")
    with pytest.raises(ValueError):
        quick.relative(tmp_path, tmp_path.parent / "test.wav")


def test_citations():
    source = dict(id="s", url="https://example.org/report", title="Test source")
    db = dict(facts=[dict(id="f", verification=dict(sources=[source["url"]]))], sources=[source])
    result = {}
    assert quick.credits(db, ["f"], result) == "s"
    assert result["s"]["url"] == source["url"]
    with pytest.raises(ValueError):
        quick.credits(db, [], {})
    with pytest.raises(KeyError):
        quick.credits(db, ["unknown"], {})


@pytest.mark.parametrize("change,passed", [
    ({},True),({"preview":True},False),({"draft":True},False),({"seconds":59},False),
    ({"seconds":181},False),({"captions":"estimated"},False),({"black_starts":[0]},False)])
def test_release_checks(tmp_path, change, passed):
    report = dict(preview=False, draft=False, seconds=95, captions="speech",
                  decode="PASS", black_starts=[], warnings=[])
    save_json(tmp_path/"qa.json", report | change)
    result = dict(checks=[], passed=True)
    quick.check_cut(result, tmp_path/"review.mp4", "long")
    assert result["passed"] is passed


def test_scene_bridge(tmp_path, monkeypatch):
    monkeypatch.setattr(quick, "run_dir", lambda rid: tmp_path)
    monkeypatch.setattr(quick, "_asset", lambda *args, **kw: None)
    def render(root, name, plan):
        assert plan["scenes"][0]["kind"] == "choice"
        assert plan["scenes"][0]["audio"] == "take.wav"
        assert plan["scenes"][0]["source"] == "source"
        save_json(root/"timeline.json", {"scenes":[dict(section="Question", _start=0)]})
        return root, 95
    monkeypatch.setattr(quick, "render_plan", render)
    url = "https://example.org/report"
    script = dict(title="Film", sections=[dict(beats=[dict(text="What happened?", shot=dict(kind="choice",options=["A","B"]))])])
    state = dict(run_id="test", script=dict(script_path=save_json(tmp_path/"script.json",script)),
        storyboard=dict(storyboard_path=save_json(tmp_path/"board.json",dict(scenes=[
            dict(kind="chapter"),dict(id="s",kind="narration",section="Question",fact_ids=["f"],text="What happened?")]))),
        fact_check=dict(verified_path=save_json(tmp_path/"facts.json",dict(facts=[dict(id="f",verification=dict(sources=[url]))],
            sources=[dict(id="source",url=url)]))),
        clips=dict(clips=[str(tmp_path/"chapter.mp4"),str(tmp_path/"shot.mp4")]),
        voice=dict(manifest_path=save_json(tmp_path/"voice.json",dict(scenes=[dict(id="s",wav=str(tmp_path/"take.wav"))]))))
    assert quick.film(state)["chapters"] == [dict(start=0,title="Question")]


def test_short_bridge(tmp_path, monkeypatch):
    monkeypatch.setattr(quick,"_asset",lambda *args,**kw: None)
    monkeypatch.setattr(quick,"_brand",lambda: {})
    url="https://example.org/report"
    verified=save_json(tmp_path/"verified.json",dict(facts=[dict(id="f",verification=dict(sources=[url]))],
                                                  sources=[dict(id="source",url=url)]))
    def render(root,name,plan):
        assert [sc["audio"] for sc in plan["scenes"]] == ["voice/vo_000.wav","voice/vo_001.wav"]
        assert plan["format"] == "short"
        return root,21
    monkeypatch.setattr(quick,"render_plan",render)
    result=quick.short("test",tmp_path,dict(title="Why?",hook="Look.",payoff="It failed."),
                       ["Look.","It failed."],[dict(type="title",title="Test",subtitle="")]*2,["f"],verified)
    assert result["duration_s"] == 21


def test_local_api(monkeypatch):
    from creator_os.api import main
    captured = {}
    monkeypatch.setattr(main.worker, "enqueue", lambda params: captured.update(params) or "run")
    main.create_run({"episode_format": episode.QUICK})
    assert captured["visuals"] == "motion_graphics"
    assert captured["episode_format"] == episode.QUICK
    with pytest.raises(main.HTTPException):
        main.create_run({"episode_format": episode.QUICK, "visuals": "ai_video"})



def test_evidence_is_bound_to_content(tmp_path):
    import hashlib
    folder = tmp_path / "evidence"
    folder.mkdir()
    image = folder / "scan.png"
    image.write_bytes(b"original")
    sc = dict(id="s0_0", text="Look.", fact_ids=["f1"])
    record = dict(approved=True, line="Look.", fact_id="f1", file=image.name, license="CC0",
                  credit="Test archive", commercial_use=True, label="Test source", provenance="document",
                  sha256=hashlib.sha256(image.read_bytes()).hexdigest(), url="https://example.org/scan")
    sources = {}
    spec, key = quick.evidence(tmp_path, sc, record, sources)
    assert sources[key]["url"] == record["url"] and spec["file"] == "evidence/scan.png"
    for change in ({"approved":False}, {"line":"Different."}, {"commercial_use":False}, {"fact_id":"unknown"}):
        with pytest.raises(ValueError):
            quick.evidence(tmp_path, sc, record | change, {})
    image.write_bytes(b"changed")
    with pytest.raises(ValueError):
        quick.evidence(tmp_path, sc, record, {})



def test_quick_graph_stops_for_review(monkeypatch):
    """Use real research, script, director, registration and approval, with media doubles."""
    from creator_os.orchestrator import graph as graph_module
    from creator_os.agents import distribution, production
    from creator_os.agents.common import load_json, run_dir

    def voice(self, payload, rid):
        scenes = load_json(payload.storyboard_path)["scenes"]
        takes = [dict(id=sc["id"], wav=str(run_dir(rid)/"audio.wav")) for sc in scenes]
        path = save_json(run_dir(rid)/"voice.json", {"scenes":takes})
        return production.VoiceOut(manifest_path=path, total_s=117, provider="kokoro")

    def clips(self, payload, rid):
        scenes = load_json(payload.storyboard_path)["scenes"]
        return production.VideoGenOut(clips=[str(run_dir(rid)/"clip.mp4")]*len(scenes),
                                      total_s=117, provider="motion_graphics")

    def render(root, name, plan):
        seconds = 117 if name == "film" else 30
        out = root/(name+"-final")
        for i, row in enumerate(plan["scenes"]):
            row["_start"] = i*10
        save_json(out/"timeline.json",plan)
        save_json(out/"qa.json",dict(preview=False, draft=False, seconds=seconds, captions="speech",
                                     decode="PASS", black_starts=[], warnings=[]))
        return out, seconds

    def qa(self,payload,rid):
        if payload.kind == "long":
            assert payload.min_duration_s == 60
        return distribution.QAOut(passed=True, checks=[])

    monkeypatch.setattr(production.VoiceGenerationAgent,"execute",voice)
    monkeypatch.setattr(production.VideoGenerationAgent,"execute",clips)
    monkeypatch.setattr(production,"synthesize_lines",lambda *a,**k: {"duration":27})
    monkeypatch.setattr(quick,"render_plan",render)
    monkeypatch.setattr(distribution.VideoQAAgent,"execute",qa)
    rid = graph_module.create_run({"topic_slug":"mars-climate-orbiter-units","episode_format":episode.QUICK})
    result = graph_module.execute(rid,fresh=True)
    assert result["status"] == "awaiting_approval", result
    state = graph_module.run_state(rid)["values"]
    assert len(state["videos"]["shorts"]) == 2
    assert state["qa"]["passed"] and state["compliance"]["passed"]


def test_readable_scene_labels():
    assert quick.text("Lost in Translation: The Unit Error That Destroyed a Spacecraft", 32) == "Lost in Translation"
    assert quick.text("A short title", 32) == "A short title"
    assert quick.text("A title containing a very long additional clause", 32) == "A title containing a very long\u2026"
