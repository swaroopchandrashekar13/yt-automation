"""What a studio video shows while each line is spoken (script-only runs).

The studio (yt-automation) draws its own scenes from a few words: a figure, a date, a comparison, a list.
The language model chooses them, one call for the whole script and one more for anything that fails the
checks. Nothing it returns is trusted: the fields must fit the studio's scenes, every number must be in
that line or in the facts it cites, and no text may be cut off."""
from __future__ import annotations

import json
import re

from .director import numbers_in, text_ok

SYSTEM = ("You choose the few words a documentary shows on screen while its narration is spoken. They add to the narration "
          "instead of repeating it, and every one of them is true, complete and supported by the line or its facts.")

PROMPT = """Choose what is on screen for each line of "{title}".

Lines (id [section]: narration) with the facts each one cites:
{beats}

Return ONLY JSON with exactly one entry per id: {{"<id>": SCENE, ...}}. SCENE is one of:
{{"kind": "stat", "value": "$800", "label": "what Wayne was paid for his share"}}          one figure that matters. value at most 14 characters, with its unit or currency; label at most 55
{{"kind": "date", "value": "12 April 1976", "label": "the share is given back"}}             a moment in time. Same limits
{{"kind": "compare", "title": "", "items": [{{"value": "$1,500", "label": "his risk if he stayed"}}, {{"value": "$800", "label": "his money if he left"}}]}}
                                                                                         exactly two things of the same sort set against each other. value at most 16, label at most 45
{{"kind": "milestones", "title": "", "items": [{{"value": "1977", "label": "Apple is incorporated"}}, ...]}}   2 to 4 steps in order of time or size. Same limits
{{"kind": "list", "title": "The three partners", "items": ["Steve Jobs", "Steve Wozniak", "Ronald Wayne"]}}    2 to 4 parallel things. Each at most 42 characters
{{"kind": "quote", "text": "...", "attribution": "who said it, and when"}}                     only words the line or its facts quote exactly
{{"kind": "text", "text": "Not yet a corporation"}}                                          a short complete statement, at most 60 characters

Rules:
- Read the line, find its one point, and show that. Never the line's first words, never a sentence cut short, never "...".
- Every text makes sense to someone who has the sound off. Labels say what a figure is: "parts bought on credit", not "the answer was credit".
- Numbers, names and dates only from that line or its facts, written the way the narration means them.
- Use figures, dates, comparisons and milestones where the line has them; "text" for at most a third of the lines. Not the same kind more than twice in a row.
- The first line's scene is also the thumbnail: the single most striking figure or phrase.
- "title" is an optional heading of at most 40 characters. Never name a website or an encyclopedia."""

AGAIN = """

Some of your scenes can't be used. Give new ones for these ids only, as the same kind of JSON:
{problems}"""

LIMITS = {"stat": (14, 55), "date": (14, 55), "compare": (16, 45), "milestones": (14, 40)}


def _squash(s: str) -> str:
    return re.sub(r"\W+", " ", s.lower()).strip()


def check(sc, narration: str, claims: str) -> tuple[dict | None, str]:
    """(the scene with only its own fields, "") or (None, why it can't be used)."""
    if not isinstance(sc, dict):
        return None, "not a scene"
    kind, known = sc.get("kind"), numbers_in(f"{narration} {claims}")
    s = lambda v: " ".join(str(v if v is not None else "").split())  # noqa: E731
    if kind in ("stat", "date"):
        out = {"kind": kind, "value": s(sc.get("value")), "label": s(sc.get("label"))}
        pairs = [(out["value"], out["label"])]
    elif kind in ("compare", "milestones"):
        items = sc.get("items")
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items) or not (2 <= len(items) <= (2 if kind == "compare" else 4)):
            return None, f"{kind} needs {'exactly 2' if kind == 'compare' else '2 to 4'} items with a value and a label"
        out = {"kind": kind, "title": s(sc.get("title")), "items": [{"value": s(i.get("value")), "label": s(i.get("label"))} for i in items]}
        pairs = [(i["value"], i["label"]) for i in out["items"]]
    elif kind == "list":
        items = [s(i) for i in sc.get("items") or [] if isinstance(i, str)] if isinstance(sc.get("items"), list) else []
        if not 2 <= len(items) <= 4 or max(map(len, items)) > 42 or not all(items):
            return None, "list needs 2 to 4 items of at most 42 characters"
        out, pairs = {"kind": kind, "title": s(sc.get("title")), "items": items}, []
    elif kind == "quote":
        out, pairs = {"kind": kind, "text": s(sc.get("text")), "attribution": s(sc.get("attribution"))}, []
        if not out["attribution"] or len(out["text"]) > 170 or _squash(out["text"]) not in _squash(f"{narration} {claims}") or not out["text"]:
            return None, "a quote must be words the line or its facts quote exactly, with who said them"
    elif kind == "text":
        out, pairs = {"kind": kind, "text": s(sc.get("text"))}, []
        if not out["text"] or len(out["text"]) > 60:
            return None, "text must be 1 to 60 characters"
        if len(out["text"].split()) > 3 and _squash(narration).startswith(_squash(out["text"])) and _squash(out["text"]) != _squash(re.split(r"[.!?]", narration)[0]):
            return None, "it is only the beginning of the line"
    else:
        return None, f"unknown kind {kind!r}"
    for value, label in pairs:
        most = LIMITS[kind]
        if not value or not label or len(value) > most[0] or len(label) > most[1]:
            return None, f"each value needs 1 to {most[0]} characters and each label 1 to {most[1]}"
    if len(out.get("title", "")) > 40:
        return None, "title must be at most 40 characters"
    texts = [v for k, v in out.items() if k != "kind" and isinstance(v, str) and v] + [t for p in pairs for t in p] + (out["items"] if kind == "list" else [])
    bad = [t for t in texts if not text_ok(t, known, 170)]
    if bad:
        extra = numbers_in(bad[0]) - known - {"1"}
        return None, (f"{bad[0]!r} has a number that isn't in the line or its facts" if extra else f"{bad[0]!r} is cut off or names a website")
    return out, ""


def plan(title: str, beats: list[dict], facts: dict[str, dict], llm, note=lambda **k: None) -> tuple[dict[str, dict], list[str]]:
    """beats: {"id", "section", "text", "fact_ids"}. Returns ({id: scene}, notes) for the ones that pass."""
    claims = {b["id"]: " ".join(facts[f]["claim"] for f in b.get("fact_ids") or [] if f in facts) for b in beats}
    lines = "\n".join(f"{b['id']} [{b.get('section') or 'Opening'}]: {b['text']}\n   facts: {claims[b['id']]}" for b in beats)
    prompt, left, good, notes = PROMPT.format(title=title, beats=lines), {b["id"]: b for b in beats}, {}, []
    for step in ("plan", "fix"):
        res = llm.generate(prompt, system=SYSTEM, complexity="smart", json_mode=True)
        note(provider=res.provider, model=res.model, step=f"onscreen_{step}", tokens_out=res.tokens_out)
        got = res.json()
        got = got if isinstance(got, dict) else {}
        problems = {}
        for bid, b in list(left.items()):
            sc, why = check(got.get(bid), b["text"], claims[bid])
            if sc:
                good[bid] = sc
                del left[bid]
            else:
                problems[bid] = why
        if not left:
            break
        prompt = PROMPT.format(title=title, beats=lines) + AGAIN.format(problems="\n".join(
            f"{bid}: {why}. You gave: {json.dumps(got.get(bid), ensure_ascii=False)}" for bid, why in problems.items()))
    notes += [f"{bid}: {why}" for bid, why in problems.items()] if left else []
    return good, notes
