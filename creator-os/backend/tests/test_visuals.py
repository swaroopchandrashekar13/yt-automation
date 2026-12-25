"""Storyboard visuals inferred from narration when the research facts carry no visual spec."""
import json

import numpy as np
import pytest

from creator_os.agents import content
from creator_os.agents.common import load_json
from creator_os.agents.visuals import infer_visual, plan_visuals, read
from creator_os.media import graphics
from creator_os.providers.research import load_seed_packs


def _storyboard(tmp_path, sections: list[tuple[str, list[str]]]) -> tuple[str, list[dict]]:
    """Run the storyboard agent on a script whose facts have no 'visual' (as with live research)."""
    fid = iter(range(1000))
    script = {"title": "Test", "sections": [{"title": t, "beats": [{"text": b, "fact_ids": [f"f{next(fid)}"]} for b in beats]} for t, beats in sections]}
    facts = [{"id": b["fact_ids"][0], "claim": b["text"]} for s in script["sections"] for b in s["beats"]]
    (tmp_path / "script.json").write_text(json.dumps(script))
    (tmp_path / "verified.json").write_text(json.dumps({"facts": facts}))
    out = content.StoryboardAgent().run({"script_path": str(tmp_path / "script.json"), "verified_path": str(tmp_path / "verified.json")}, "t-run")
    return str(tmp_path / "script.json"), load_json(out.storyboard_path)["scenes"]


def _assert_renders(spec: dict) -> None:
    """The scene draws visible content on its own, and the full draw_scene path (with chrome) runs."""
    ctx = graphics.Ctx(W=480, H=270, theme=graphics.Theme(), section="Section")
    base = graphics.background_frame(ctx, 0.0)
    frame = base.copy()
    graphics.SCENES[spec["type"]](frame, spec, 6.0, 8.0, ctx, 1.0)
    changed = np.any(np.asarray(frame) != np.asarray(base), axis=-1).mean()
    assert changed > 0.005, f"{spec['type']} drew almost nothing: {spec}"
    graphics.draw_scene(base.copy(), spec, 6.0, 8.0, ctx)


NUMBER_HEAVY = [
    ("The Tank", ["The tank held 300 pounds of oxygen.", "Its heater ran for 8 hours."]),
    ("The Heat", ["The wires reached 1,000 degrees.", "The insulation lasted 2 minutes."]),
    ("The Bang", ["The pressure hit 1,000 psi.", "Telemetry stopped for 1.8 seconds."]),
]
APOLLO_LIKE = [
    ("A Bang", ["Three astronauts are on their way to the Moon when they hear a loud bang. For 1.8 seconds, almost all the data disappears.",
                "This is Apollo 13, launched on April 11, 1970.",
                "The bang comes 55 hours, 54 minutes and 53 seconds into the flight."]),
    ("28 Volts Meets 65 Volts", ["But the switches were rated for the spacecraft's power: 28 volts DC. On the ground, the equipment supplied 65 volts.",
                                 "A 1965 revision had called for the heaters to run on that 65-volt ground supply."]),
    ("A Tank with a Past", ["It was later removed for modification. During that removal, it was dropped about two inches.",
                            "Then came the countdown demonstration test. Tank number one emptied normally. Tank number two only dropped to 92 percent of capacity."]),
    ("The Lifeboat Home", ["On April 17, 1970, Apollo 13 splashed down in the Pacific Ocean."]),
]


@pytest.mark.parametrize("sections", [NUMBER_HEAVY, APOLLO_LIKE], ids=["one-number-beats", "apollo-like"])
def test_short_number_heavy_script_gets_four_renderable_scene_types(tmp_path, sections):
    script_path, scenes = _storyboard(tmp_path, sections)
    types = [sc["visual"]["type"] for sc in scenes]
    assert len(set(types)) >= 4, types
    assert all(a != b for a, b in zip(types, types[1:])), f"two identical scene types in a row: {types}"
    assert any(t in graphics.THUMBNAIL_HEROES for t in types), "thumbnails need a hero visual"
    for sc in scenes:
        assert graphics.spec_problems(sc["visual"]) == [], sc["visual"]
        _assert_renders(sc["visual"])
    sb_path = str(tmp_path / "sb.json")
    (tmp_path / "sb.json").write_text(json.dumps({"scenes": scenes}))
    q = content.ContentQualityAgent().run({"script_path": script_path, "storyboard_path": sb_path}, "t-run")
    assert not any("visual variety" in i for i in q.issues), q.issues


def test_numbers_that_name_things_are_not_shown_as_stats():
    for text in ("This is Apollo 13, launched on April 11, 1970.", "Oxygen tank No. 2 was first installed for Apollo 10.",
                 "Tank number two failed. Bay number four lost its cover."):
        assert read(text).quantities == [], text
        assert infer_visual(text, "S")["type"] != "big_stat", text


def test_big_stat_shows_the_amount_with_its_unit():
    v = infer_visual("Three astronauts hear a loud bang. For 1.8 seconds, almost all the data disappears.", "S")
    assert v["type"] == "big_stat" and v["value"] == 1.8 and v["unit"] == "seconds"
    assert "1.8 seconds" in v["label"]
    assert [(q.value, q.unit.display) for q in read("Parts reached about 1,000 degrees Fahrenheit and dropped 92 percent.").quantities] == [(1000, "°F"), (92, "%")]
    assert graphics.fmt_num(1.8, 1.8) == "1.8" and graphics.fmt_num(4.45, 4.45) == "4.45" and graphics.fmt_num(1000, 1000) == "1,000"


def test_quote_is_attributed_to_its_speaker_not_the_section():
    v = infer_visual('Less than half a minute later, Jack Swigert calls home: "Okay, Houston, we\'ve had a problem here."', "A Bang")
    assert v == {"type": "quote", "text": "Okay, Houston, we've had a problem here.", "attribution": "Jack Swigert"}
    v = infer_visual('Then Lovell repeats the message: "Houston, we\'ve had a problem. We\'ve had a main B bus undervolt."', "A Bang")
    assert v["attribution"] == "Lovell" and v["text"].endswith("undervolt.")  # not cut at the full stop inside the quote
    assert infer_visual("To understand what went wrong, we have to go back to before the launch.", "A Bang")["type"] != "quote"


def test_compare_bars_and_flow():
    v = infer_visual("Tank number one emptied normally. Tank number two only dropped to 92 percent of capacity.", "S")
    assert v["type"] == "compare" and (v["left"]["title"], v["right"]["title"]) == ("Tank number one", "Tank number two")
    v = infer_visual("But the switches were rated for 28 volts. On the ground, the equipment supplied 65 volts.", "S")
    assert v["type"] == "compare" and (v["left"]["title"], v["right"]["title"]) == ("28 volts", "65 volts")
    v = infer_visual("Sales were 40 units in May, 75 units in June and 120 units in July.", "S")
    assert v["type"] == "bars" and [i["value"] for i in v["items"]] == [40, 75, 120]
    assert [i["label"] for i in v["items"]] == ["40 units in May", "75 units in June", "120 units in July"]
    v = infer_visual("The Review Board concluded that the tank failed because of combustion inside it.", "S")
    assert v == {"type": "flow", "steps": ["Combustion inside it", "The tank failed"]}  # cause first
    v = infer_visual("If the temperature reached 80 degrees, the switches opened and cut the power.", "S")
    assert v["type"] == "flow" and v["steps"][0].startswith("The temperature reached")


def test_ranges_differences_and_odds_are_read_for_what_they_are():
    assert all(q.in_range for q in read("Puffs appeared between about 0.7 and 2.5 seconds.").quantities)
    assert infer_visual("Puffs appeared from the joint between about 0.7 and 2.5 seconds.", "S")["type"] not in ("bars", "compare", "big_stat")
    v = infer_visual("At launch, the air was 36 degrees Fahrenheit, 15 degrees colder than for any previous launch. "
                     "The coldest joint was estimated at 28 degrees.", "S")  # 15 is a difference; 28 degrees is °F here
    assert v["type"] == "compare" and (v["left"]["title"], v["right"]["title"]) == ("36°F", "28°F")
    v = infer_visual("Managers claimed the probability of failure was 1 in 100,000. Engineers estimated about 1 in 300.", "S")
    assert v["type"] == "compare" and (v["left"]["title"], v["right"]["title"]) == ("1 in 100,000", "1 in 300")
    v = infer_visual("The share rose from 5 to 12 percent.", "S")
    assert v == {"type": "compare", "left": {"title": "Before", "lines": ["5%"]}, "right": {"title": "After", "lines": ["12%"]}}


def test_quote_speaker_from_a_pronoun_only_when_unambiguous():
    one = ('That July, Roger Boisjoly, an engineer at Thiokol, put his concern in writing. '
           'Failing to fix it, he warned, could bring "a catastrophe of the highest order."')
    assert infer_visual(one, "S")["attribution"] == "Roger Boisjoly"
    assert infer_visual(one.replace("an engineer at Thiokol", "who worked with Allan McDonald"), "S")["attribution"] == ""  # two people: no guess
    assert infer_visual('Roger Boisjoly sat down. Then he said "we should not launch in this cold."', "S")["attribution"] == "Roger Boisjoly"


def test_timeline_places_a_beat_among_the_scripts_dates():
    scenes = [{"text": t, "section": "S", "visual": None} for t in (
        "On April 17, 1970, Apollo 13 splashed down in the Pacific Ocean.",
        "This is Apollo 13, launched on April 11, 1970.",
        "The Board released its final report on June 15, 1970.")]
    specs = plan_visuals(scenes)
    tl = next(s for s in specs if s["type"] == "timeline")
    assert [e["date"] for e in tl["events"]] == ["11 Apr 1970", "17 Apr 1970", "15 Jun 1970"]
    assert [e["label"] for e in tl["events"]] == ["Apollo 13 launched", "Apollo 13 splashed down in the Pacific Ocean",
                                                  "The Board released its final report"]
    own = specs.index(tl)
    assert tl["events"][tl["highlight"]]["date"] == ["17 Apr 1970", "11 Apr 1970", "15 Jun 1970"][own]
    specs = plan_visuals([{"text": t, "section": "S", "visual": None} for t in (
        "The next day, January 28, 1986, the Space Shuttle lifted off from Kennedy Space Center.",
        "Discovery flew again on September 29, 1988.")])
    tl = next(s for s in specs if s["type"] == "timeline")
    assert tl["events"][0] == {"date": "28 Jan 1986", "label": "The Space Shuttle lifted off from Kennedy Space Center"}


def test_given_visuals_are_kept_and_unrenderable_ones_replaced(tmp_path):
    script = {"title": "T", "sections": [{"title": f"Part {k}", "beats": [
        {"text": "The pressure hit 1,000 psi.", "fact_ids": ["good"]},
        {"text": "The wires reached 900 degrees.", "fact_ids": ["bad"]}]} for k in range(3)]}
    good = {"type": "big_stat", "value": 1000, "label": "psi"}
    facts = [{"id": "good", "claim": "x", "visual": good}, {"id": "bad", "claim": "y", "visual": {"type": "map", "where": "here"}}]
    (tmp_path / "s.json").write_text(json.dumps(script))
    (tmp_path / "v.json").write_text(json.dumps({"facts": facts}))
    out = content.StoryboardAgent().run({"script_path": str(tmp_path / "s.json"), "verified_path": str(tmp_path / "v.json")}, "t-run")
    scenes = load_json(out.storyboard_path)["scenes"]
    assert [sc["visual"] for sc in scenes if sc.get("fact_ids") == ["good"]] == [good] * 3
    assert all(graphics.spec_problems(sc["visual"]) == [] for sc in scenes)


def test_spec_problems_accepts_every_seed_pack_visual_and_flags_broken_ones():
    specs = [f["visual"] for pack in load_seed_packs() for f in pack["facts"] if f.get("visual")]
    assert specs and all(graphics.spec_problems(s) == [] for s in specs)
    assert graphics.spec_problems({"type": "timeline", "events": [{"date": "1940", "label": "x"}]})
    assert graphics.spec_problems({"type": "big_stat", "value": "13", "label": "x"})
    assert graphics.spec_problems({"type": "compare", "left": {"title": "a"}})
    assert graphics.spec_problems({"type": "bars", "items": [{"label": "a", "value": -1}, {"label": "b", "value": 2}]})
    assert graphics.spec_problems({"type": "nope"}) and graphics.spec_problems(None)
