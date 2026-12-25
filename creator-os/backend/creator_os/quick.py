"""Fatal Flaws Studio 1.1.0 adapter. Only the orchestrator chooses files."""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from .agents.common import load_json, run_dir, save_json, sentences
from .agents.production import _asset, _brand, _theme_dict
from .media import graphics

KIT = Path(__file__).parent / "filmkit" / "scripts" / "studio.py"
BRIEF = """
Quick Explainer: use 200-340 spoken words in 3-5 sections. Open on the incident,
ask a concrete question, explain one mechanism by analogy, then resolve the question.
One thought per beat, at most 410 characters. Give each beat a label (up to 32 characters).
Where supported, add a shot object to a beat. Use {"kind":"choice","options":["A","B"]}
for a real dilemma, {"kind":"brake","stage":"show"} for a cart and inertia analogy,
or {"kind":"timeline","events":[["time","event"],["time","event"]]} for a sequence.
Options at most 20 characters, event fields at most 14. Otherwise omit shot.
Each Short must open with what happened and deliver its own answer.
"""


def relative(root, path):
    return Path(path).resolve().relative_to(root.resolve()).as_posix()


def text(value, limit):
    value = " ".join(str(value).split())
    if len(value) <= limit:
        return value
    if limit == 32:
        title, sep, _ = value.partition(": ")
        if sep and 0 < len(title) <= limit:
            return title
    head = value[:limit].rsplit(" ", 1)[0][:limit-1]
    return head.rstrip(".,:;-") + "…"


def credits(verified, ids, sources):
    facts = {f["id"]: f for f in verified["facts"]}
    catalog = {s["url"]: s for s in verified["sources"]}
    urls = []
    for fid in ids:
        refs = facts[fid]["verification"]["sources"]
        if not refs:
            raise ValueError(f"No verified citation for {fid}")
        urls.extend(refs)
    if not urls:
        raise ValueError("Every scene must cite verified facts")
    for url in dict.fromkeys(urls):
        src = catalog[url]
        sources[src["id"]] = dict(url=url, label=text(src.get("publisher") or urlsplit(url).hostname, 52),
                                  credit=text(src.get("title") or url, 1200))
    return catalog[urls[0]]["id"]


def shot(beat, clip):
    spec = beat.get("shot") or {}
    kind = spec.get("kind") if isinstance(spec, dict) else None
    fields = {"choice": ("options",), "brake": ("stage",), "timeline": ("events",),
              "bars": ("names", "values"), "switch": (), "reverse": (), "compare": ()}
    if isinstance(kind, str) and kind in fields:
        return {"kind": kind, **{k: spec[k] for k in fields[kind]}}
    return dict(kind="clip", file=clip, fit="cover", provenance="original", clip_audio="mute")


def evidence(root, sc, record, sources):
    """Bind an editor-approved image to its narration and cited claim, never to a model path."""
    folder = root / "evidence"
    if (record.get("approved") is not True or record.get("line") != sc["text"]
            or record.get("fact_id") not in sc["fact_ids"]):
        raise ValueError("Evidence needs fresh editorial approval for " + sc["id"])
    path = (folder / record["file"]).resolve()
    if (not path.is_relative_to(folder.resolve()) or path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}
            or hashlib.sha256(path.read_bytes()).hexdigest() != record["sha256"]):
        raise ValueError("Evidence file is outside the project or has changed")
    if (not record.get("license") or not record.get("credit") or not record["url"].startswith("https://")
            or record.get("commercial_use") is not True or record["provenance"] not in ("archive", "document")):
        raise ValueError("Missing media credit, commercial rights or proof URL")
    key = "media-" + sc["id"]
    sources[key] = dict(label=record["label"], url=record["url"],
                        credit=record["credit"] + " / " + record["license"])
    media = dict(kind="photo", file=relative(root, path), provenance=record["provenance"],
                 motion=record.get("motion", "none" if record["provenance"] == "document" else "push"))
    if "excerpt" in record:
        media["excerpt"] = record["excerpt"]
    return media, key


def render_plan(root, name, plan, preview=False):
    # Keep the standalone renderer's imports isolated from the top-level studio package.
    path = save_json(root / f"{name}.json", plan)
    with tempfile.TemporaryDirectory(dir=root) as work:
        cut = Path(work) / "cut"
        cmd = [sys.executable, str(KIT), "render", path, str(cut)]
        proc = subprocess.run(cmd + (["--preview"] if preview else []), capture_output=True, timeout=3600)
        if proc.returncode:
            raise ValueError(proc.stderr.decode(errors="replace")[-1000:] or "Film render failed")
        report = load_json(cut / "qa.json")
        if report["decode"] != "PASS" or report["draft"] or report["preview"] != preview:
            raise ValueError("Unexpected render mode or decode failure")
        out = root / (name + ("-preview" if preview else "-final"))
        out.mkdir(exist_ok=True)
        for file in cut.iterdir():
            # New files inherit the destination ACL on Windows instead of a private temp ACL.
            staged = out / (file.name + ".partial")
            shutil.copyfile(file, staged)
            staged.replace(out / file.name)
    return out, report["seconds"]


def film(state):
    rid = state["run_id"]
    root = run_dir(rid)
    script = load_json(state["script"]["script_path"])
    board = load_json(state["storyboard"]["storyboard_path"])
    verified = load_json(state["fact_check"]["verified_path"])
    takes = {v["id"]: v for v in load_json(state["voice"]["manifest_path"])["scenes"]}
    if (state.get("ai_clips") or {}).get("used"):
        raise ValueError("Quick Explainer requires local visuals")
    beats = iter(b for section in script["sections"] for b in section["beats"])
    scenes, sources = [], {}
    ledger = root / "evidence" / "approved.json"
    approved = load_json(ledger) if ledger.is_file() else {}
    for sc, clip in zip(board["scenes"], state["clips"]["clips"], strict=True):
        if sc["kind"] != "narration":
            continue
        beat = next(beats)
        if beat["text"] != sc["text"] or beat.get("fact_ids", sc["fact_ids"]) != sc["fact_ids"]:
            raise ValueError("Storyboard and script differ")
        ids = sc["fact_ids"]
        source = credits(verified, ids, sources)
        if sc["id"] in approved:
            record = approved[sc["id"]]
            visual, source = evidence(root, sc, record, sources)
            _asset(rid, "image", root / visual["file"], "third_party",
                   dict(license=record["license"], commercial_use=True, proof_url=record["url"]),
                   credit=record["credit"], sha256=record["sha256"])
        else:
            visual = shot(beat, relative(root, clip))
        scenes.append(dict(**visual, fact_ids=ids,
                           source=source, section=sc["section"] or "Opening",
                           label=text(beat.get("label") or sc["section"] or script["title"], 32),
                           line=" ".join(sc["text"].split()), audio=relative(root, takes[sc["id"]]["wav"])))
    if next(beats, None) is not None:
        raise ValueError("Missing storyboard narration")
    plan = dict(title=text(script["title"], 110), series="Fatal Flaws", format="film",
                sources=sources, scenes=scenes, sound={"bed": "room", "bed_db": -24})
    out, duration = render_plan(root, "film", plan)
    chapters = []
    for row in load_json(out / "timeline.json")["scenes"]:
        if not chapters or chapters[-1]["title"] != row["section"]:
            chapters.append(dict(start=row["_start"], title=row["section"]))
    video = out / "review.mp4"
    _asset(rid, "video", video, "filmkit", graphics.LICENSE, duration=duration)
    return dict(video_path=str(video), captions_path=str(out / "captions.srt"),
                duration_s=duration, chapters=chapters)


def short(rid, root, plan, lines, specs, ids, verified_path):
    root.mkdir(parents=True, exist_ok=True)
    verified = load_json(verified_path)
    scenes, sources = [], {}
    source = credits(verified, ids, sources)
    theme = graphics.Theme(**_theme_dict(_brand()))
    for i, (line, spec) in enumerate(zip(lines, specs, strict=True)):
        ctx = graphics.Ctx(W=1920, H=1080, theme=theme, section="", seed=i+1)
        frame = graphics.background_frame(ctx, 0)
        graphics.draw_scene(frame, spec, 48, 60, ctx)
        file = f"panel-{i}.png"
        frame.convert("RGB").save(root / file)
        for sentence in sentences(line):
            scenes.append(dict(kind="photo", file=file, provenance="original", source=source,
                               label=text(plan["title"], 32), line=sentence, fact_ids=ids,
                               audio=f"voice/vo_{len(scenes):03d}.wav", motion="push" if i % 2 else "pull"))
    out, duration = render_plan(root, "part", dict(title=text(plan["title"], 110), series="Fatal Flaws",
                                format="short", sources=sources, scenes=scenes, sound={"bed": "pulse", "bed_db": -24}))
    video = out / "review.mp4"
    _asset(rid, "video", video, "filmkit", graphics.LICENSE, video_kind="short")
    return dict(path=str(video), captions_path=str(out / "captions.srt"), duration_s=duration,
                title=plan["title"], hook=plan["hook"], payoff=plan["payoff"], fact_ids=ids,
                standalone_check=dict(hook=True, payoff=True, facts=len(ids)))


def check_cut(result, path, kind):
    qa = load_json(Path(path).with_name("qa.json"))
    ok = (not qa["draft"] and not qa["preview"] and qa["decode"] == "PASS"
          and qa["captions"] == "speech" and not qa["black_starts"]
          and (kind != "long" or 60 <= qa["seconds"] <= 180))
    result["checks"].append(dict(check="filmkit", passed=ok, detail=" | ".join(qa["warnings"]) or "See qa.json"))
    result["passed"] &= ok
