"""The visual director and the drawings it makes (media/diagram.py), with a stand-in language model."""
import json

import pytest
from PIL import Image

from creator_os.agents import content, director, production
from creator_os.agents.visuals import Chronology, plan_visuals, read
from creator_os.media import diagram, graphics

GROUND = {"id": "ground", "kind": "rect", "x": 0, "y": 640, "w": 1600, "h": 260, "fill": "rock"}
DAM = {"id": "dam", "kind": "poly", "points": [[480, 640], [760, 230], [860, 230], [1260, 640]], "fill": "earth"}
LAKE = {"id": "lake", "kind": "water", "points": [[0, 200], [700, 200], [560, 640], [0, 640]], "level": [520, 270]}


def spec(*extra, **kw):
    return diagram.clean({"backdrop": "dusk", "elements": [GROUND, DAM, LAKE, *extra], **kw})


def frame(sp, t=3.0, dur=6.0, size=(480, 270), **ctx):
    c = graphics.Ctx(*size, graphics.Theme(), vertical=size[1] > size[0], **ctx)
    img = graphics.background_frame(c, 0)
    graphics.draw_scene(img, sp, t, dur, c)
    return img.convert("RGB")


def test_every_kind_of_element_draws_and_moves():
    sp = spec({"kind": "crack", "points": [[600, 600], [900, 560]]}, {"kind": "particles", "points": [[600, 600], [1200, 640]]},
              {"kind": "burst", "cx": 900, "cy": 300, "at": 0.4}, {"kind": "person", "x": 1400, "y": 640},
              {"kind": "grid", "x": 1300, "y": 200, "w": 200, "h": 440, "missing": [[0, 4]], "missing_at": 0.5},
              {"kind": "line", "points": [[100, 100], [300, 180], [500, 100]], "arrow": True, "dashed": True, "smooth": True},
              {"kind": "ellipse", "cx": 200, "cy": 120, "rx": 40, "move": {"dx": 300, "rotate": 40}, "sway": {"amp": 5}},
              {"kind": "label", "text": "Silt core", "x": 980, "y": 180, "point_to": [810, 330]}, focus=[860, 480])
    assert len(sp["elements"]) == 11 and graphics.spec_problems(sp) == []
    a, b = frame(sp, 1.0), frame(sp, 5.0)
    assert a.tobytes() != b.tobytes()
    assert frame(sp, 3.0, size=(270, 480)).size == (270, 480)


def test_a_new_drawing_never_shows_the_one_before():
    """Settled elements are kept between frames; another scene must not pick them up."""
    one = frame(spec(), 5.9)
    other = diagram.clean({"backdrop": "space", "elements": [{"kind": "ellipse", "cx": 800, "cy": 450, "rx": 200 + i, "fill": "red"} for i in range(3)]})
    assert frame(other, 5.9).tobytes() != one.tobytes()
    assert frame(spec(), 5.9).tobytes() == one.tobytes()


def test_bad_elements_are_dropped_and_a_drawing_with_too_little_is_refused():
    sp = spec({"kind": "spaceship"}, {"kind": "poly", "points": [[1, 2]]}, "x", {"kind": "rect", "x": "a", "y": 1, "w": 2, "h": 3},
              {"kind": "label", "text": "x" * 90, "x": 1, "y": 1}, {"kind": "rect", "x": 1, "y": float("nan"), "w": 2, "h": 3})
    assert len(sp["elements"]) == 3
    assert diagram.clean({"elements": [GROUND, DAM]}) is None and diagram.clean(None) is None
    assert graphics.spec_problems({"type": "diagram", "elements": [GROUND]})


def test_labels_do_not_cover_each_other():
    els = diagram.clean({"elements": [GROUND, DAM, LAKE] + [{"kind": "label", "text": f"Part number {i}", "x": 800, "y": 400} for i in range(6)]})["elements"]
    boxes = [p["box"] for p in diagram.layout_labels(els, (0, 0, 1600, 900), 1.2, 1.0, [])]
    assert len(boxes) == 6
    assert not any(diagram._hits(a, b, 0) for i, a in enumerate(boxes) for b in boxes[i + 1:])


class FakeLLM:
    def __init__(self, plan, sets):
        self.plan, self.sets, self.calls = plan, sets, 0

    def generate(self, prompt, **kw):
        self.calls += 1
        sid = next((s for s in self.sets if f'Set "{s}"' in prompt), None)
        text = json.dumps(self.sets[sid] if sid else self.plan)
        return type("R", (), {"text": text, "provider": "fake", "model": "m", "tokens_out": 1, "json": lambda s: json.loads(text)})()


SCENES = [{"id": f"s0_{i}", "kind": "narration", "section": "", "visual": None, "text": t} for i, t in enumerate([
    "The dam failed on June 5, 1976 as its reservoir filled.", "Water rose three feet per day.", "The dam was finished in 1975.", "Nobody rebuilt it."])]
FACTS = [{"id": "f1", "claim": "The dam failed on June 5, 1976."}]


def test_director_shares_a_drawing_and_refuses_what_is_not_in_the_script():
    plan = {"sets": [{"id": "dam", "draw": "a dam"}], "beats": {
        "s0_0": {"type": "diagram", "set": "dam", "shows": "it breaks"}, "s0_1": {"type": "diagram", "set": "dam"},
        "s0_2": {"type": "big_stat", "value": 1812, "label": "Year the dam was finished"},  # a number nobody gave
        "s0_3": {"type": "title", "title": "Nobody rebuilt it"}}}
    drawing = {"backdrop": "day", "elements": [GROUND, DAM, LAKE], "beats": {
        "s0_0": {"add": [{"kind": "label", "text": "Built in 1812", "x": 300, "y": 300}, {"kind": "label", "text": "June 5, 1976", "x": 300, "y": 200}]},
        "s0_1": {"hide": ["lake"], "add": [{"kind": "line", "points": [[1, 1], [2, 200]]}, {"kind": "label", "text": "3 feet per day", "x": 300, "y": 300}]}}}
    llm = FakeLLM(plan, {"dam": drawing})
    out, notes = director.direct("Dam", SCENES, FACTS, llm)
    assert llm.calls == 2 and set(out) == {"s0_0", "s0_1", "s0_3"} and any("s0_2" in n for n in notes)
    labels = [e["text"] for k in ("s0_0", "s0_1") for e in out[k]["elements"] if e["kind"] == "label"]
    assert labels == ["June 5, 1976", "3 feet per day"]
    assert out["s0_0"]["join_next"] and out["s0_1"]["join_prev"] and not any(e.get("id") == "lake" for e in out["s0_1"]["elements"])
    assert out["s0_1"]["elements"][0]["enter"] == "none", "what was already there doesn't fade in again"
    assert all(graphics.spec_problems(s) == [] for s in out.values())


def test_director_survives_a_set_that_cannot_be_drawn():
    plan = {"sets": [{"id": "dam", "draw": "a dam"}], "beats": {s["id"]: {"type": "diagram", "set": "dam"} for s in SCENES}}
    out, notes = director.direct("Dam", SCENES, FACTS, FakeLLM(plan, {"dam": {"elements": [], "beats": {}}}))
    assert out == {} and "could not be drawn" in notes[0]


@pytest.mark.parametrize("text,ok", [("Team members did not realize that", False), ("The panel found…", False), ("Wikipedia says 1976", False),
                                     ("Water rose three feet per day", True), ("It rose 9 feet", False), ("The core washed out", True)])
def test_text_on_screen_is_complete_and_known(text, ok):
    assert director.text_ok(text, director.numbers_in("3 feet in 1976")) is ok


# --------------------------------------------------------------------------- what viewers complained about
def test_a_date_without_a_year_is_never_put_on_the_wrong_side():
    beats = ["Columbia lifted off on January 16, 2003 from Florida.", "Foam had struck another shuttle in October 2002.", "On February 1 Columbia was lost over Texas."]
    r = [read(b) for b in beats]
    c = Chronology(r)
    for i in range(3):
        if tl := c.timeline(i):
            dates = [e["date"] for e in tl[1]["events"]]
            assert "1 Feb" not in dates or dates.index("1 Feb") > dates.index("16 Jan 2003")


def test_title_cards_show_whole_sentences():
    s = "Today's rules require that a building must not suffer collapse out of proportion to its cause."
    spec_ = plan_visuals([{"text": s, "section": "New rules", "visual": None}])[0]
    assert s.rstrip(".") in json.dumps(spec_)


def test_shorts_reuse_the_drawings_and_cut_nothing():
    a, b, c = (spec({"kind": "person", "x": x, "y": 640}) for x in (1300, 1350, 1400))
    long = "Investigators opened the joints and found rubbish where there should have been solid concrete, among it old tin cans and screwed-up newspaper stuffed in by the builders."
    board = [{"text": "The hole swallowed two bulldozers.", "visual": {**a, "join_next": True}}, {"text": "Water rose.", "visual": b}, {"text": "The bulldozers sank in the hole.", "visual": c}]
    plan = {"title": "The Hole That Swallowed Two Bulldozers #Shorts", "hook": "A hole ate two bulldozers.", "payoff": "The drivers got away."}
    out = production.short_visuals(plan, ["f1", "f2"], {"f1": {"claim": "x"}, "f2": {"claim": long}}, {"f1": "The hole swallowed two bulldozers.", "f2": long}, board)
    assert [v["type"] for v in out] == ["diagram", "diagram", "title", "diagram"]
    assert out[0]["title"] == "The Hole That Swallowed Two Bulldozers" and "join_next" not in out[1]
    assert out[2]["title"] == long
    plain = production.short_visuals(plan, ["f1"], {"f1": {"claim": "x"}}, {}, [])
    assert [v["type"] for v in plain] == ["title"] * 3


def test_narration_may_not_name_wikipedia():
    script = {"sections": [{"title": f"S{i}", "beats": [{"fact_ids": ["f1"], "text": "Wikipedia says the dam fell. " * 20}]} for i in range(3)], "shorts": []}
    assert any("Wikipedia" in e for e in content.check_chat_script(script, {"facts": FACTS}))


def test_thumbnail_uses_the_drawing(tmp_path):
    out = tmp_path / "t.jpg"
    graphics.render_thumbnail(out, "Washed out from inside", spec(focus=[900, 400]), graphics.Theme())
    r, g_, b = Image.open(out).convert("RGB").resize((8, 8)).getpixel((6, 4))
    assert r > b, "the earth dam, not the blue background"


def test_millions_in_the_script_may_be_charted():
    assert director.data_spec({"type": "bars", "unit": "cubic feet per second", "items": [{"label": "Low estimate", "value": 1000000}, {"label": "High estimate", "value": 2300000}]},
                              director.numbers_in("more than 1 million to about 2.3 million cubic feet"), "")


def test_one_sentence_is_not_broken_into_fragments():
    s = "At its peak, the torrent rushing out is estimated at somewhere from more than 1 million to about 2.3 million cubic feet of water every second."
    from creator_os.agents.visuals import _reveal

    assert _reveal(read(s), "The Flood")[1]["lines"] == [s.rstrip(".")]


def test_long_captions_stay_inside_the_frame():
    c = graphics.Ctx(1080, 1920, graphics.Theme(), vertical=True)
    img = Image.new("RGBA", (1080, 1920), (0, 0, 0, 255))
    graphics.draw_captions(img, [(w, i, i + 1.0) for i, w in enumerate(("Extraordinarily", "overconfident", "superintendents", "miscalculated"))], 0.5, c)
    x0, _, x1, _ = img.convert("L").getbbox()
    assert x0 > 20 and x1 < 1060


def test_deaths_are_never_a_bullet_list():
    from creator_os.agents.visuals import _list_reveal

    assert _list_reveal(read("Four or five people were killed, according to differing accounts, and seventeen are reported to have been injured.")) is None
    assert _list_reveal(read("On board are Jim Lovell, Jack Swigert and Fred Haise."))["lines"] == ["Jim Lovell", "Jack Swigert", "Fred Haise"]
