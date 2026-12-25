"""The visual director: decides what the viewer sees while each beat is spoken.

Two steps with the language model. First a plan: which beats are shown on a drawing of the real
thing (a dam cut open, a tower, a wing), which as a chart or timeline, and which few as words.
Then one call per drawing ("set"), made in parallel, that draws it and says what changes in each
beat. Scenes on the same set share the drawing, so the viewer stays in one place and watches
something happen to it.

Nothing it returns is trusted: every spec must render, every number on screen must be in the
verified facts or the script, and text must be complete. A beat left without a usable picture gets
the one `visuals.plan_visuals` reads from its narration, so a run never fails here."""
from __future__ import annotations

import contextvars
import re
from concurrent.futures import ThreadPoolExecutor

from ..logging_setup import get_logger
from ..media import diagram
from ..media.graphics import spec_problems
from .visuals import WORD_VALUES

log = get_logger("director")

MAX_SETS = 5
PLAN_TYPES = ("diagram", "big_stat", "timeline", "bars", "compare", "flow", "quote", "text_reveal", "title")

SYSTEM = ("You are the art director of a documentary channel about engineering failures. You show the thing itself: how it was "
          "built, where it was weak, how it failed. You never decorate and never put on screen what is not in the script or facts.")

PLAN_PROMPT = """Plan the pictures for this narrated video: "{title}".

Beats (id [section]: narration):
{beats}

Verified facts (for wording and numbers):
{facts}

Return ONLY JSON:
{{"sets": [{{"id": "dam_section", "draw": "what the drawing shows: view (side view, cross-section, front, map from above), parts, where each part is, setting"}}],
 "beats": {{"s0_0": {{"type": "diagram", "set": "dam_section", "shows": "what is visible in this beat and what moves or changes while it is spoken"}},
           "s1_0": {{"type": "timeline", "events": [{{"date": "1964", "label": "Congress authorizes the dam"}}], "highlight": 0}}}}}}

Rules:
- Give every beat id exactly one entry. At least two thirds of the beats must be "diagram"; the very first beat must be, and it shows the failure itself.
- 3 to {max_sets} sets. Draw the real subject of the video, each from a different view: the whole object in its place, a cross-section or close-up of
  the part that failed, a wide view of the consequences, a map or a room when the story goes there. No two sets may look alike. Use each set for 2 to 7 beats.
- Use a data picture only where the beat's point IS the data: timeline (2-4 events, dates as spoken, in order, label = a complete short clause),
  big_stat (value: number, unit, label), bars (2-4 items: label, value; unit such as "feet per day"), compare (left/right: title, lines), flow (steps: 2-4 short complete clauses),
  quote (text, attribution: only words the narration or facts quote exactly), text_reveal (headline, lines), title (title).
- At most 2 beats may be title, quote or text_reveal together. Use at least 3 different types of data picture across the video if the material allows.
- Every text on screen is complete and makes sense alone: no cut-off sentences, no "That started", no trailing "...". At most 60 characters.
- Numbers, dates and names only from the beats and facts above. Never name a website or encyclopedia on screen.
- Deaths are treated with respect: never show bodies or people being hurt."""

SET_PROMPT = """Draw one set for the narrated video "{title}", and what happens on it in each beat.

Set "{set_id}": {draw}

Beats on this set (id, seconds, narration, what should be visible):
{beats}

Canvas: 1600 wide, 900 high; x to the right, y DOWN (y=0 top, y=900 bottom). Return ONLY JSON:
{{"backdrop": "dusk", "elements": [ELEMENT, ...],
 "beats": {{"<beat id>": {{"hide": ["ids of base elements not visible in this beat"], "change": {{"<base element id>": {{"fields": "to override"}}}}, "add": [ELEMENT, ...],
                          "focus": [x, y], "camera": [x, y, width, height]}}}}}}

"elements" is the base drawing, the same in every beat: the ground, the structure, its parts, in painting order (first = furthest back). Give each an "id".
Each beat then adds what is special to it: labels, arrows, water, cracks, movement.

ELEMENT kinds (coordinates in canvas units):
- {{"kind":"poly","points":[[x,y],...],"fill":MATERIAL,"stroke":COLOUR,"width":4}}   any shape; build real silhouettes from 6-30 points
- {{"kind":"rect","x":..,"y":..,"w":..,"h":..,"radius":0,"fill":MATERIAL}}   {{"kind":"ellipse","cx":..,"cy":..,"rx":..,"ry":..,"fill":MATERIAL}}
- {{"kind":"line","points":[...],"color":COLOUR,"width":6,"arrow":true,"dashed":false,"smooth":false}}
- {{"kind":"water","points":[...],"level":[from_y,to_y]}}   a body of water; "level" makes its surface rise or fall during the beat
- {{"kind":"crack","points":[...],"color":"black","width":6}}   grows along the points
- {{"kind":"particles","points":[...],"color":"accent2","count":40,"size":6,"spread":14,"speed":0.5}}   things streaming along a path: water, grout, gas, hot air, debris
- {{"kind":"burst","cx":..,"cy":..,"r":120,"color":"fire"}}   an explosion or impact
- {{"kind":"grid","x":..,"y":..,"w":..,"h":..,"rows":22,"cols":6,"fill":"concrete","cell":"glass","missing":[[row,col],...],"missing_at":0.5}}   a building front with windows; missing cells fall away at that time
- {{"kind":"person","x":..,"y":feet,"h":60}}   a figure for scale
- {{"kind":"label","text":"Silt core","x":..,"y":..,"point_to":[x,y],"size":"small|medium|large","color":COLOUR}}
MATERIAL: {materials}
COLOUR: accent (amber, the thing that matters), accent2 (light blue), danger (red), text (white), muted, black, or any material.
Any element may have: "at" (0-1, when in the beat it enters), "until" (0-1), "enter": none|fade|draw|rise|drop|grow, "opacity",
"move": {{"dx":..,"dy":..,"rotate":degrees,"pivot":[x,y],"start":0.3,"end":0.9,"ease":"in"}}, "sway": {{"amp":8,"hz":0.6}}.
BACKDROP: {backdrops}.

Rules:
- Make it recognisable and solid: 10 to 30 base elements, correct proportions, parts that touch (a wall stands ON the ground, water lies AGAINST the dam), detail such
  as seams, windows, beams, layers, trees, vehicles built from shapes. The subject fills most of the picture; keep the top 100 units clear of important detail.
- Something must visibly happen in every beat, timed to the narration with "at": a part appears, water rises, a crack grows, a piece falls, gas streams in, an arrow points.
- Show what the beat says and no more. If the narration says something broke, show it breaking; keep it broken in later beats with "change"/"hide" (beats are in story order).
- 1 to 4 labels a beat, at most 34 characters each, placed beside what they name, not on top of it, with "point_to" touching it. Each label names one part or states one fact
  on its own; never split a sentence over two labels, and never copy the narration.
- Numbers only if the narration says them. If a size or position is not given, draw it plausibly and don't label it.
- "focus" is the most important spot: vertical Shorts show only the 790 units around it. Use "camera" (16:9, width 700-1300) when the beat is about a detail, else leave it out.
- Never draw bodies, blood or people being hurt."""


# --------------------------------------------------------------------------- checks
_DIGITS = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str) -> set[str]:
    """Every number in a text, spelled-out ones too ('three feet' holds 3)."""
    out = {f"{float(n.replace(',', '')):g}" for n in _DIGITS.findall(text)}
    for n, m in re.findall(r"(\d[\d,]*(?:\.\d+)?)\s+(thousand|million|billion)\b", text, re.I):  # a chart needs 2300000 for "2.3 million"
        out.add(f"{float(n.replace(',', '')) * {'thousand': 1e3, 'million': 1e6, 'billion': 1e9}[m.lower()]:g}")
    for w in re.findall(r"[a-z]+(?:-[a-z]+)?", text.lower()):
        parts = w.split("-")
        if all(p in WORD_VALUES for p in parts):
            out.add(f"{float(sum(WORD_VALUES[p] for p in parts)):g}")
    if re.search(r"\b(?:one|once|single|first)\b", text, re.I):
        out.add("1")
    if re.search(r"\bhalf\b", text, re.I):
        out |= {"0.5", "50"}
    return out


def _texts(v) -> list[str]:
    if isinstance(v, str):
        return [v]
    if isinstance(v, dict):
        return [t for x in v.values() for t in _texts(x)]
    return [t for x in v for t in _texts(x)] if isinstance(v, list) else []


CUT = re.compile(r"(?:…|\.\.\.)\s*$|\b(?:the|a|an|of|to|and|or|with|that|which|from|for|in|on|by|as|than|not|is|was|were|are)\s*$", re.I)
SOURCE_NAMES = re.compile(r"\bwikipedia\b|\bwww\.|\.com\b", re.I)


def text_ok(text: str, known: set[str], limit: int = 90) -> bool:
    return len(text) <= limit and not CUT.search(text) and not SOURCE_NAMES.search(text) and numbers_in(text) <= known | {"1"}


def data_spec(p: dict, known: set[str], narration: str) -> dict | None:
    """A chart, timeline or text scene from the plan, if it renders and says only what is known."""
    keep = {"big_stat": ("value", "unit", "label", "sub"), "timeline": ("events", "highlight"), "bars": ("items", "unit"),
            "compare": ("left", "right"), "flow": ("steps",), "quote": ("text", "attribution"), "text_reveal": ("headline", "lines"), "title": ("title", "subtitle")}
    t = p.get("type")
    if t not in keep:
        return None
    spec = {"type": t, **{k: p[k] for k in keep[t] if p.get(k) not in (None, "")}}
    if t == "timeline" and isinstance(spec.get("highlight", 0), bool | float | str):
        spec.pop("highlight")
    if spec_problems(spec):
        return None
    vals = [spec.get("value")] + [i.get("value") for i in spec.get("items") or []]
    if any(f"{float(v):g}" not in known for v in vals if v is not None):
        return None
    if not all(text_ok(x, known, 190 if t == "quote" else 110) for k, v in spec.items() if k != "type" for x in _texts(v)):
        return None
    if t == "quote":
        squash = lambda s: re.sub(r"\W+", " ", s.lower()).strip()  # noqa: E731
        if squash(spec["text"]) not in squash(narration):
            return None  # only words somebody really said
    if len(spec.get("events") or spec.get("items") or []) > 4:
        return None  # more don't fit the frame
    return spec


def compile_scene(drawn: dict, beat: dict, known: set[str], first: bool) -> dict | None:
    """One beat on a set: the base drawing with this beat's changes."""
    hide = {h for h in beat.get("hide") or [] if isinstance(h, str)}
    change = beat.get("change") if isinstance(beat.get("change"), dict) else {}
    els = []
    for e in drawn.get("elements") or []:
        if not isinstance(e, dict) or e.get("id") in hide:
            continue
        own = change.get(e.get("id"))
        e = {**e, **own} if isinstance(own, dict) else dict(e)
        if not first and not isinstance(own, dict):
            e.update(enter="none", at=0)  # already there from the beat before
        els.append(e)
    els += [e for e in beat.get("add") or [] if isinstance(e, dict)]
    els = [e for e in els if e.get("kind") != "label" or text_ok(str(e.get("text") or ""), known, 60)]
    els.sort(key=lambda e: e.get("kind") == "label")  # labels are always on top
    return diagram.clean({"backdrop": drawn.get("backdrop"), "elements": els, "focus": beat.get("focus"), "camera": beat.get("camera")})


# --------------------------------------------------------------------------- directing
def _seconds(text: str) -> int:
    return max(3, round(len(text.split()) / 2.5))


def direct(title: str, scenes: list[dict], facts: list[dict], llm, note=lambda **k: None) -> tuple[dict[str, dict], list[str]]:
    """Pictures for the narration scenes that have none: ({scene id: spec}, notes). `scenes` are storyboard scenes."""
    todo = [s for s in scenes if s["kind"] == "narration" and not s.get("visual")]
    if not todo:
        return {}, []
    known = set().union(*[numbers_in(s["text"]) for s in scenes], *[numbers_in(f["claim"]) for f in facts])
    story = " ".join(s["text"] for s in scenes) + " " + " ".join(f["claim"] for f in facts)
    res = llm.generate(PLAN_PROMPT.format(title=title, max_sets=MAX_SETS, facts="\n".join("- " + f["claim"] for f in facts),
                                          beats="\n".join(f"{s['id']} [{s.get('section') or 'Opening'}]: {s['text']}" for s in todo)),
                       system=SYSTEM, complexity="smart", json_mode=True)
    note(provider=res.provider, model=res.model, step="plan", tokens_out=res.tokens_out)
    plan = res.json()
    beats = plan.get("beats") if isinstance(plan, dict) and isinstance(plan.get("beats"), dict) else {}
    sets = {s["id"]: s for s in (plan.get("sets") or [] if isinstance(plan, dict) else []) if isinstance(s, dict) and isinstance(s.get("id"), str) and s.get("draw")}
    out: dict[str, dict] = {}
    notes: list[str] = []
    on_set: dict[str, list[dict]] = {}
    for s in todo:
        p = beats.get(s["id"]) if isinstance(beats.get(s["id"]), dict) else {}
        if p.get("type") == "diagram" and p.get("set") in sets:
            on_set.setdefault(p["set"], []).append({**s, "shows": str(p.get("shows") or "")[:600]})
        elif spec := data_spec(p, known, story):
            out[s["id"]] = spec
        else:
            notes.append(f"{s['id']}: planned {p.get('type') or 'nothing'} not usable")

    def draw(sid: str) -> dict:
        mine = on_set[sid]
        prompt = SET_PROMPT.format(
            title=title, set_id=sid, draw=str(sets[sid]["draw"])[:1500], materials=", ".join(diagram.MATERIALS), backdrops=", ".join(diagram.BACKDROPS),
            beats="\n".join(f"- {s['id']} ({_seconds(s['text'])} s): \"{s['text']}\" | visible: {s['shows']}" for s in mine))
        for attempt in (1, 2):
            try:
                r = llm.generate(prompt, system=SYSTEM, complexity="smart", json_mode=True)
                note(provider=r.provider, model=r.model, step=f"draw {sid}", tokens_out=r.tokens_out)
                d = r.json()
                if isinstance(d, dict) and isinstance(d.get("beats"), dict) and diagram.clean(d):
                    return d
                err = "the drawing had too few usable parts"
            except Exception as e:  # noqa: BLE001 - one set that fails must not cost the others
                err = f"{type(e).__name__}: {e}"
            log.warning("set could not be drawn", extra={"data": {"set": sid, "attempt": attempt, "error": err[:300]}})
        notes.append(f"set {sid} could not be drawn: {err[:200]}")
        return {}

    ids = list(on_set)[:MAX_SETS + 1]
    with ThreadPoolExecutor(max_workers=3) as ex:
        futures = {sid: ex.submit(contextvars.copy_context().run, draw, sid) for sid in ids}
        drawn = {sid: f.result() for sid, f in futures.items()}
    for sid, d in drawn.items():
        for k, s in enumerate(on_set[sid]):
            b = d["beats"].get(s["id"]) if d else None
            if spec := (compile_scene(d, b if isinstance(b, dict) else {}, known, k == 0) if d else None):
                out[s["id"]] = {**spec, "set": sid}
    for a, b in zip(scenes, scenes[1:]):  # the same set in two scenes running: no fade between them
        x, y = out.get(a["id"]), out.get(b["id"])
        if x and y and x.get("set") and x.get("set") == y.get("set"):
            x["join_next"] = y["join_prev"] = True
    log.info("visuals directed", extra={"data": {"beats": len(todo), "drawn": sum(v["type"] == "diagram" for v in out.values()), "sets": len(drawn), "notes": notes}})
    return out, notes
