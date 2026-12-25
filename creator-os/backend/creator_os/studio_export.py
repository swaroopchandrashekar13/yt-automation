"""Export a Creator OS story to the studio's story.yaml format (yt-automation).

Creator OS does the research, fact-checking and script; the studio renders and
uploads. This module turns one of these into a studio story:

* a run folder (data/media/<run_id>) after fact-checking, ideally after the
  storyboard step: uses research/verified.json and storyboard/storyboard.json,
* a run id (looked up in data_dir/media),
* a research pack or verified dossier (.json, e.g. seed/knowledge/*.json).

Only verified facts are carried over. A beat that cites a fact that didn't
survive fact-checking, or that has no usable source, is dropped, and every
remaining factual scene lists its sources. Made-for-kids and altered-content
answers are left unset: the owner gives them per video in the story file.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

SOURCE_KINDS = {"stat", "quote", "date", "compare", "milestones"}  # the studio requires a source on these


class ExportError(ValueError):
    pass


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def resolve(source: str | Path, data_dir: str | Path | None = None) -> dict:
    """Finds the dossier (and storyboard/script when there is a run) behind `source`."""
    p = Path(source)
    if not p.exists() and data_dir is not None:
        p = Path(data_dir) / "media" / str(source)
    if p.is_dir():
        verified = p / "research" / "verified.json"
        if not verified.exists():
            raise ExportError(f"{p} has no research/verified.json yet: run the pipeline past fact-checking first.")
        out = {"dossier": _load(verified), "verified": True, "origin": f"Creator OS run {p.name}"}
        if (p / "storyboard" / "storyboard.json").exists():
            out["storyboard"] = _load(p / "storyboard" / "storyboard.json")
        if (p / "script" / "script.json").exists():
            out["script"] = _load(p / "script" / "script.json")
        return out
    if p.is_file():
        d = _load(p)
        if not isinstance(d, dict) or "facts" not in d:
            raise ExportError(f"{p} isn't a Creator OS research pack (no facts).")
        return {"dossier": d, "verified": "fact_check" in d, "origin": f"Creator OS pack {p.name}"}
    raise ExportError(f"Couldn't find {source!r} as a run folder, run id or research pack.")


def _short(text: str, n: int) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= n else text[: n - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _headline(text: str, n: int = 70, words: int = 4) -> str:
    """On-screen words for a sentence that has no picture: whole if it's short, else up to its last natural break.
    Only when there is none does it end in "…"."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(text) <= n:
        return text
    stops = [m.start() for m in re.finditer(r"[,;:](?=\s)|\s[–—-](?=\s)", text[: n + 1]) if len(text[: m.start()].split()) >= words]
    return text[: stops[-1]].strip() if stops else _short(text, n)


def _num(v) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return f"{v:,}" if isinstance(v, int) and abs(v) >= 10000 else str(v)


def scene_from_visual(vis: dict | None, narration: str, has_sources: bool) -> dict:
    """Maps a Creator OS visual spec to a studio scene (kind plus its fields)."""
    vis = vis or {}
    t = vis.get("type")
    sc: dict = {}
    if t == "title":
        sc = {"kind": "title", "title": _short(vis.get("title"), 60), "subtitle": _short(vis.get("subtitle"), 80)}
    elif t == "big_stat":
        value = _num(vis.get("value", ""))
        unit = vis.get("unit") or ""
        sc = {"kind": "stat", "value": f"{value}{(' ' + unit) if unit and len(unit) <= 3 else ''}".strip(),
              "label": _short(vis.get("label"), 70)}
    elif t == "timeline":
        ev = [e for e in vis.get("events") or [] if e.get("date")]
        if len(ev) == 1:
            sc = {"kind": "date", "value": _short(ev[0]["date"], 14), "label": _short(ev[0].get("label"), 60)}
        elif ev:
            hi = int(vis.get("highlight") or 0)
            start = max(0, min(hi - 2, len(ev) - 5))
            sc = {"kind": "milestones", "items": [{"value": _short(e["date"], 14), "label": _short(e.get("label"), 40)}
                                                  for e in ev[start:start + 5]]}
            if len(sc["items"]) < 2:
                sc = {}
    elif t == "compare":
        sides = [vis.get("left") or {}, vis.get("right") or {}]
        if all(s.get("title") for s in sides):
            sc = {"kind": "compare", "items": [{"value": _short(s["title"], 24), "label": _short(" ".join(s.get("lines") or []), 60)}
                                               for s in sides]}
    elif t == "bars":
        items = vis.get("items") or []
        unit = vis.get("unit") or ""
        vals = [{"value": f"{_num(i.get('value'))}{(' ' + unit) if unit else ''}", "label": _short(i.get("label"), 40)} for i in items]
        if len(vals) == 2:
            sc = {"kind": "compare", "items": vals}
        elif 2 < len(vals):
            sc = {"kind": "milestones", "items": vals[:5]}
    elif t == "flow":
        steps = [_short(s, 50) for s in vis.get("steps") or [] if s]
        if len(steps) >= 2:
            sc = {"kind": "list", "items": steps[:5]}
    elif t == "quote" and vis.get("attribution"):
        sc = {"kind": "quote", "text": _short(vis.get("text"), 170), "attribution": _short(vis.get("attribution"), 60)}
    elif t == "text_reveal":
        lines = [_short(x, 60) for x in vis.get("lines") or [] if x]
        if len(lines) >= 2:
            sc = {"kind": "list", "title": _short(vis.get("headline"), 50), "items": lines[:5]}
        elif vis.get("headline"):
            sc = {"kind": "text", "text": _short(vis.get("headline"), 70)}
    elif t == "chapter":
        name = str(vis.get("title") or "")   # "Why it looked good: a board, an order and 30 days" becomes "Why it looked good"
        sc = {"kind": "chapter", "label": f"Part {vis.get('number', '')}".strip(), "title": _headline(re.sub(r"(?<=\w{3}):\s.*", "", name) if len(name) > 50 else name, 50, 2)}
    elif str(t).startswith("studio_") and isinstance(vis.get("scene"), dict):  # chosen for the studio (agents/onscreen.py)
        sc = {k: v for k, v in vis["scene"].items() if v not in ("", None)}
        vis = {}
    if not sc or (sc["kind"] in SOURCE_KINDS and not has_sources):
        headline = vis.get("headline") or vis.get("title") or (re.split(r"(?<=[.!?])\s", narration.strip())[0] if narration else "")
        sc = {"kind": "text", "text": _headline(headline)}
    return sc


def build_story(source: str | Path, channel: str, story_id: str | None = None, channel_name: str = "",
                data_dir: str | Path | None = None, accessed: str | None = None) -> dict:
    """Returns the studio story as a dict (write it with to_yaml)."""
    got = resolve(source, data_dir)
    d = got["dossier"]
    facts = {f["id"]: f for f in d.get("facts", [])}
    srcs = {s["id"]: s for s in d.get("sources", []) if s.get("url") or s.get("publisher")}
    accessed = accessed or date.today().isoformat()
    dropped: list[str] = []

    def cited(fact_ids: list[str]) -> tuple[list[str], bool]:
        ids, ok = [], True
        for fid in fact_ids:
            f = facts.get(fid)
            if not f:
                ok = False  # cites a claim that didn't survive fact-checking
                continue
            fs = [s for s in f.get("sources", []) if s in srcs]
            if not fs:
                ok = False
            ids += [s for s in fs if s not in ids]
        return ids, ok

    scenes: list[dict] = []
    beats: list[tuple[str, list[str], dict | None, str]] = []  # kind, fact_ids, visual, narration
    if got.get("storyboard"):
        for sc in got["storyboard"]["scenes"]:
            if sc.get("kind") == "chapter":
                beats.append(("chapter", [], sc.get("visual"), ""))
            else:
                beats.append(("beat", sc.get("fact_ids") or [], sc.get("visual"), sc.get("text", "")))
    else:
        order = [s["id"] for s in d.get("sections", [])] or [None]
        titles = {s["id"]: s.get("title", "") for s in d.get("sections", [])}
        part = 0
        for n, sec in enumerate(order):
            group = [f for f in d["facts"] if sec is None or f.get("section") == sec]
            if not group:
                continue
            if n > 0 and sec is not None:
                part += 1
                beats.append(("chapter", [], {"type": "chapter", "number": part, "title": titles.get(sec, "")}, ""))
            beats += [("beat", [f["id"]], f.get("visual"), f.get("narration") or f.get("claim", "")) for f in group]

    for kind, fids, vis, text in beats:
        if kind == "chapter":
            sc = scene_from_visual(vis, "", False)
            if sc["kind"] == "chapter":
                sc["narration"] = f"{sc['title']}." if sc.get("title") else ""
                scenes.append(sc)
            continue
        if not text.strip():
            continue
        sources, ok = cited(fids)
        if fids and not ok:
            dropped.append(_short(text, 80))
            continue
        sc = scene_from_visual(vis, text, bool(sources))
        sc["narration"] = text.strip()
        sc["_fids"] = list(fids)
        if fids:
            sc["fact"] = True
            sc["sources"] = sources
        scenes.append(sc)
    # drop chapters with nothing after them
    scenes = [s for i, s in enumerate(scenes) if s["kind"] != "chapter" or (i + 1 < len(scenes) and scenes[i + 1]["kind"] != "chapter")]
    if not any(s.get("fact") for s in scenes):
        raise ExportError("Nothing sourced was left to make a story from.")

    # the Short: written as one (hook, lines, payoff) when the run was for the studio; else the beats behind the first
    # Shorts plan, else the studio picks
    board = got.get("storyboard") or {}
    short_only = []
    for sc in (board.get("short") or {}).get("scenes") or []:
        fids = [f for f in sc.get("fact_ids") or [] if f in facts]
        said = set(re.findall(r"\d[\d,.]*\d|\d", sc["text"])) | {w for w in re.findall(r"[a-z]{4,}", sc["text"].lower())}
        # the Short lists its facts once for all its lines: credit each line to the facts it's closest to
        near = sorted(fids, key=lambda f: -len(said & (set(re.findall(r"\d[\d,.]*\d|\d", facts[f]["claim"])) | set(re.findall(r"[a-z]{4,}", facts[f]["claim"].lower())))))
        sources, _ = cited(near[:2])
        if not sources:
            short_only = []  # a line without a source: leave the whole Short to the studio
            break
        short_only.append({**scene_from_visual(sc.get("visual"), sc["text"], True), "narration": sc["text"], "fact": True, "sources": sources,
                           "short_only": True})
    plans = [] if short_only else (got.get("script") or {}).get("shorts") or d.get("shorts") or []
    if plans:
        want = set(plans[0].get("fact_ids") or plans[0].get("facts") or [])
        marked = 0
        for sc in scenes:
            if want & set(sc.get("_fids", [])):
                sc["short"] = True
                marked += 1
        if marked < 2:
            for sc in scenes:
                sc.pop("short", None)
    for sc in scenes:
        sc.pop("_fids", None)

    title = (got.get("script") or {}).get("title") or d.get("title") or d.get("working_title") or "Untitled"
    if not board.get("for_studio") and not any(s["kind"] == "title" for s in scenes[:3]):
        scenes.insert(0, {"kind": "title", "title": _short(title, 60), "subtitle": "", "narration": "",
                          **({"short": True} if any(s.get("short") for s in scenes) else {})})
    ending = (f"This is {channel_name}. " if channel_name else "") + "Every fact in this video is listed, with its source, in the description."
    scenes.append({"kind": "end", "narration": ending, **({"short": True} if any(s.get("short") for s in scenes) else {})})
    if short_only:
        scenes += [*short_only, {"kind": "end", "short_only": True, "narration": f"The full story is on {channel_name}." if channel_name else ""}]

    used = []
    for s in scenes:
        used += [x for x in s.get("sources", []) if x not in used]
    sources = []
    for sid in used:
        s = srcs[sid]
        t = s.get("title") or sid
        if s.get("publisher") and s["publisher"].lower() not in t.lower():
            t = f"{t}, {s['publisher']}"
        entry = {"id": sid, "title": t}
        if s.get("url"):
            entry["url"] = s["url"]
        else:
            entry["note"] = s.get("publisher", "")
        entry["accessed"] = s.get("accessed") or accessed
        sources.append(entry)

    sid = story_id or re.sub(r"[^a-z0-9]+", "-", (d.get("slug") or title).lower()).strip("-")[:60]
    return {
        "_header": {"origin": got["origin"], "verified": got["verified"], "dropped": dropped,
                    "fact_check": (d.get("fact_check") or {}).get("method", "not run")},
        "id": sid,
        "channel": channel,
        "title": title[:100],
        **({"short_title": board["short"]["title"][:90]} if short_only and board["short"].get("title") else {}),
        "summary": _short(d.get("summary") or d.get("angle") or "", 400),
        "ai_disclosure": True,
        "tags": [str(t) for t in (d.get("tags") or [])][:15],
        "youtube": {"made_for_kids": None, "altered_content": None},
        "sources": sources,
        "scenes": scenes,
    }


def to_yaml(story: dict) -> str:
    import yaml

    head = story.get("_header", {})
    body = {k: v for k, v in story.items() if k != "_header"}
    lines = [f"# Exported from {head.get('origin', 'Creator OS')} on {date.today().isoformat()}.",
             f"# Fact-check: {head.get('fact_check')}{'' if head.get('verified') else ' (this pack was not fact-checked in a run)'}.",
             "# Read it before rendering: every factual scene must be supported by the sources it lists.",
             "# youtube: made_for_kids and altered_content are your answers, per video. Left blank, uploads leave them unset."]
    for t in head.get("dropped") or []:
        lines.append(f"# Dropped (claim or source didn't pass the check): {t}")
    return "\n".join(lines) + "\n" + yaml.safe_dump(body, sort_keys=False, allow_unicode=True, width=110)


def studio_channel(studio_dir: str | Path, channel: str) -> dict:
    """The studio's profile for `channel` (channels/<slug>.yaml), so a typo is caught here."""
    import yaml

    found = {}
    for f in sorted((Path(studio_dir) / "channels").glob("*.yaml")):
        data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        found[data.get("slug")] = data
    if not found:
        raise ExportError(f"No studio channel profiles found in {Path(studio_dir) / 'channels'}.")
    if channel not in found:
        raise ExportError(f"No studio channel named {channel!r}. Choose one of: {', '.join(sorted(found))}.")
    return found[channel]


def export(source: str | Path, channel: str, out: str | Path, story_id: str | None = None, channel_name: str = "",
           data_dir: str | Path | None = None, overwrite: bool = False) -> Path:
    story = build_story(source, channel, story_id, channel_name, data_dir)
    out = Path(out)
    if out.is_dir() or not out.suffix:
        out = out / story["id"] / "story.yaml"
    if out.exists() and not overwrite:
        raise ExportError(f"{out} already exists; pick another --id or remove it first.")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(to_yaml(story), encoding="utf-8")
    return out
