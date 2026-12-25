"""export-story: a run or research pack becomes a studio story.yaml, sources intact."""
import json
from pathlib import Path

import pytest
import yaml

from creator_os import studio_export as ex

SEED = Path(__file__).resolve().parents[2] / "seed" / "knowledge"


def test_pack_exports_with_a_source_on_every_factual_scene(tmp_path):
    out = ex.export(SEED / "tacoma-narrows-flutter.json", "hard-light", tmp_path, channel_name="Hard Light")
    assert out == tmp_path / "tacoma-narrows-flutter" / "story.yaml"
    text = out.read_text(encoding="utf-8")
    assert text.startswith("# Exported from Creator OS")
    story = yaml.safe_load(text)
    assert story["channel"] == "hard-light" and story["ai_disclosure"] is True
    assert story["youtube"] == {"made_for_kids": None, "altered_content": None}  # the owner's answers
    ids = {s["id"] for s in story["sources"]}
    assert all(s.get("url") or s.get("note") for s in story["sources"])
    for sc in story["scenes"]:
        if sc.get("fact") or sc["kind"] in ex.SOURCE_KINDS:
            assert sc["sources"] and set(sc["sources"]) <= ids, sc
        if sc["kind"] == "milestones":
            assert 2 <= len(sc["items"]) <= 5
        if sc["kind"] == "compare":
            assert len(sc["items"]) == 2
    assert story["scenes"][-1]["kind"] == "end" and "Hard Light" in story["scenes"][-1]["narration"]
    with pytest.raises(ex.ExportError, match="already exists"):
        ex.export(SEED / "tacoma-narrows-flutter.json", "hard-light", tmp_path)


def test_unverified_or_unsourced_claims_are_dropped(tmp_path):
    run = tmp_path / "run1"
    d = json.loads((SEED / "mars-climate-orbiter-units.json").read_text(encoding="utf-8"))
    d["fact_check"] = {"method": "citation_audit"}
    keep = d["facts"][:3]
    d["facts"] = keep
    (run / "research").mkdir(parents=True)
    (run / "research" / "verified.json").write_text(json.dumps(d), encoding="utf-8")
    board = {"title": "T", "scenes": [
        {"id": "s0", "kind": "narration", "text": keep[0]["narration"], "fact_ids": [keep[0]["id"]], "visual": keep[0].get("visual")},
        {"id": "s1", "kind": "narration", "text": "A claim that failed the fact-check.", "fact_ids": ["gone"], "visual": None},
        {"id": "s2", "kind": "narration", "text": keep[1]["narration"], "fact_ids": [keep[1]["id"]],
         "visual": {"type": "big_stat", "value": 125, "label": "million dollars"}},
    ]}
    (run / "storyboard").mkdir()
    (run / "storyboard" / "storyboard.json").write_text(json.dumps(board), encoding="utf-8")
    story = ex.build_story(run, "the-unseen-years")
    texts = [s.get("narration") for s in story["scenes"]]
    assert "A claim that failed the fact-check." not in texts
    assert story["_header"]["dropped"] == ["A claim that failed the fact-check."]
    stat = next(s for s in story["scenes"] if s["kind"] == "stat")
    assert stat["value"] == "125" and stat["sources"]
    # a run id works too, from the data dir
    data = tmp_path / "data"
    (data / "media").mkdir(parents=True)
    run.rename(data / "media" / "run1")
    assert ex.build_story("run1", "the-unseen-years", data_dir=data)["scenes"]


def test_visual_without_source_falls_back_to_text():
    sc = ex.scene_from_visual({"type": "big_stat", "value": 5127, "label": "prototypes"}, "He built 5,127.", has_sources=False)
    assert sc["kind"] == "text"
    assert ex.scene_from_visual({"type": "flow", "steps": ["a", "b", "c"]}, "x", True) == {"kind": "list", "items": ["a", "b", "c"]}


def test_studio_channel_must_exist(tmp_path):
    (tmp_path / "channels").mkdir()
    (tmp_path / "channels" / "hard-light.yaml").write_text("slug: hard-light\nname: Hard Light\n", encoding="utf-8")
    assert ex.studio_channel(tmp_path, "hard-light")["name"] == "Hard Light"
    with pytest.raises(ex.ExportError, match="No studio channel named"):
        ex.studio_channel(tmp_path, "fatal-flaws")
