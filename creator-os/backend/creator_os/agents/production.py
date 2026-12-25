"""Production agents: voice, image (key frames), video generation (scene
clips), video editing (assembly + mix + captions), Shorts and thumbnails."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from pydantic import BaseModel, Field

from .. import episode
from ..config import get_settings
from ..db import Asset, Channel, session
from ..media import graphics, render, sfx
from ..providers import music as music_provider
from ..providers.tts import LICENSES as TTS_LICENSES
from ..providers.tts import TTSChain, probe_duration
from .base import Agent, NonRetryable
from .common import load_json, run_dir, save_json, sentences

SENTENCE_GAP = 0.22
SCENE_TAIL = 0.55


def _theme_dict(brand: dict | None = None) -> dict:
    th = graphics.Theme.from_brand(brand)
    return {k: getattr(th, k) for k in ("bg_top", "bg_bottom", "text", "muted", "accent", "accent2", "danger", "panel", "brand_name")}


def _brand() -> dict:
    with session() as s:
        ch = s.query(Channel).first()
        return dict(ch.brand) if ch and ch.brand else {"name": "Creator OS"}


def _asset(run_id, kind, path, provider, license, **meta):
    with session() as s:
        s.add(Asset(run_id=run_id, kind=kind, path=str(path), provider=provider, license=license, meta=meta))


def synthesize_lines(texts: list[str], out_dir: Path, prefix: str, run_id: str) -> dict:
    """Synthesize each sentence separately -> exact sentence timings.
    Returns {"wav": path, "duration": s, "sentences": [{text,start,end}], "provider": name}."""
    lock = run_dir(run_id) / "editor.json"
    review = load_json(lock) if lock.exists() else {}
    tts = TTSChain()
    if review.get("voice") == "kokoro":
        tts.providers = [p for p in tts.providers if p.name == "kokoro"]
    out_dir.mkdir(parents=True, exist_ok=True)
    parts, t, provider = [], 0.0, None
    sent_list = [s for txt in texts for s in sentences(txt)]
    segs = []
    for i, snt in enumerate(sent_list):
        wav = out_dir / f"{prefix}_{i:03d}.wav"
        if review.get("voice") in ("recorded", "elevenlabs"):
            name = f"{prefix}_{i:03d}"
            wav = lock.parent / "mastered" / (name + ".wav")
            if not review.get("rights") or hashlib.sha256(wav.read_bytes()).hexdigest() != review["files"][name]:
                raise NonRetryable(f"Unapproved narration file {name}")
            dur, provider = probe_duration(wav), review["voice"]
        else:
            dur, provider = tts.synthesize(snt, wav)
        segs.append({"path": str(wav), "start": t})
        parts.append({"text": snt, "start": round(t, 3), "end": round(t + dur, 3)})
        t += dur + SENTENCE_GAP
    total = max(0.0, t - SENTENCE_GAP)
    out = out_dir / f"{prefix}.wav"
    render.build_narration_track(segs, total, out)
    return {"wav": str(out), "duration": total, "sentences": parts, "provider": provider}


# =========================================================================== Voice
class VoiceIn(BaseModel):
    storyboard_path: str


class VoiceOut(BaseModel):
    manifest_path: str
    total_s: float
    provider: str


class VoiceGenerationAgent(Agent[VoiceIn, VoiceOut]):
    name = "voice"
    responsibility = "Generate narration audio per scene with sentence-level timing."
    system_prompt = "Natural pacing, consistent voice across a channel."
    input_model, output_model = VoiceIn, VoiceOut
    permissions = frozenset({"tts"})
    timeout_s = 1800

    def execute(self, p: VoiceIn, run_id: str) -> VoiceOut:
        sb = load_json(p.storyboard_path)
        vdir = run_dir(run_id) / "voice"
        scenes, provider = [], None
        for sc in sb["scenes"]:
            if sc["kind"] == "narration" and sc["text"].strip():
                r = synthesize_lines([sc["text"]], vdir, sc["id"], run_id)
                provider = r["provider"]
                dur = max(sc["min_duration"], r["duration"] + SCENE_TAIL)
                scenes.append({"id": sc["id"], "wav": r["wav"], "speech_s": r["duration"], "duration": round(dur, 3), "sentences": r["sentences"]})
            else:
                scenes.append({"id": sc["id"], "wav": None, "speech_s": 0.0, "duration": sc["min_duration"], "sentences": []})
        total = sum(s["duration"] for s in scenes)
        path = save_json(vdir / "manifest.json", {"scenes": scenes, "total_s": total, "provider": provider})
        _asset(run_id, "audio", vdir, provider or "none", TTS_LICENSES.get(provider or "", {"license": "Owner confirmed usage rights", "commercial_use": True} if provider in ("recorded", "elevenlabs") else {}), scenes=len(scenes))
        return VoiceOut(manifest_path=path, total_s=round(total, 2), provider=provider or "none")


# =========================================================================== Image (key frames)
class ImageIn(BaseModel):
    storyboard_path: str


class ImageOut(BaseModel):
    keyframes: list[str]
    provider: str


class ImageGenerationAgent(Agent[ImageIn, ImageOut]):
    name = "image"
    responsibility = "Produce still key frames for every scene (review sheet, thumbnail source)."
    input_model, output_model = ImageIn, ImageOut
    permissions = frozenset({"image_gen"})

    def execute(self, p: ImageIn, run_id: str) -> ImageOut:
        sb = load_json(p.storyboard_path)
        st = get_settings()
        theme = graphics.Theme(**_theme_dict(_brand()))
        out_dir = run_dir(run_id) / "keyframes"
        out_dir.mkdir(parents=True, exist_ok=True)
        paths = []
        for i, sc in enumerate(sb["scenes"]):
            ctx = graphics.Ctx(W=960, H=540, theme=theme, section=sc.get("section", ""), seed=i + 1)
            img = graphics.background_frame(ctx, 0)
            graphics.draw_scene(img, sc["visual"], 30.0, 60.0, ctx)
            path = out_dir / f"{i:03d}_{sc['id']}.jpg"
            img.convert("RGB").save(path, quality=85)
            paths.append(str(path))
        _asset(run_id, "image", out_dir, "motion_graphics", graphics.LICENSE, frames=len(paths))
        _ = st
        return ImageOut(keyframes=paths, provider="motion_graphics")


# =========================================================================== Video generation (scene clips)
class VideoGenIn(BaseModel):
    storyboard_path: str
    voice_manifest_path: str
    ai_clips: dict[str, list[str]] = Field(default_factory=dict)  # scene id -> AI clips (optional)
    overlay: str = "auto"
    opening: dict[str, str] = Field(default_factory=dict)  # scene id -> HyperFrames clip (agents/opening.py)


class VideoGenOut(BaseModel):
    clips: list[str]
    total_s: float
    provider: str


class VideoGenerationAgent(Agent[VideoGenIn, VideoGenOut]):
    name = "video_generation"
    responsibility = "Render animated 16:9 scene clips for every storyboard scene."
    input_model, output_model = VideoGenIn, VideoGenOut
    permissions = frozenset({"render", "image_gen"})
    timeout_s = 3600
    max_attempts = 2

    def execute(self, p: VideoGenIn, run_id: str) -> VideoGenOut:
        st = get_settings()
        sb = load_json(p.storyboard_path)
        vm = {s["id"]: s for s in load_json(p.voice_manifest_path)["scenes"]}
        total = sum(vm[s["id"]]["duration"] for s in sb["scenes"])
        cdir = run_dir(run_id) / "clips"
        cdir.mkdir(parents=True, exist_ok=True)
        jobs, t = [], 0.0
        theme = _theme_dict(_brand())
        used_ai, used_open = 0, False
        for i, sc in enumerate(sb["scenes"]):
            dur = vm[sc["id"]]["duration"]
            job = {"W": st.long_width, "H": st.long_height, "fps": st.fps, "duration": dur, "theme": theme, "section": sc.get("section", ""),
                   "progress": (t / total, (t + dur) / total), "seed": 1, "spec": sc["visual"], "t_offset": t,
                   "out": str(cdir / f"{i:03d}_{sc['id']}.mp4")}
            if sc["id"] in p.opening and _attach_ai(job, [p.opening[sc["id"]]], "never", cdir / f"open_{i:03d}_{sc['id']}.mp4", self):
                used_open = True  # the animation replaces the scene's graphics; only the progress bar is drawn on it
            else:
                used_ai += _attach_ai(job, p.ai_clips.get(sc["id"]), p.overlay, cdir / f"ai_{i:03d}_{sc['id']}.mp4", self)
            jobs.append(job)
            t += dur
        clips = render.render_scenes(jobs, workers=st.render_workers)
        return VideoGenOut(clips=clips, total_s=round(total, 2), provider="+".join(["hyperframes"] * used_open + ["ai_video"] * bool(used_ai) + ["motion_graphics"]))


def _attach_ai(job: dict, paths: list[str] | None, overlay_mode: str, out: Path, agent) -> int:
    """Use AI footage as this scene's background when it exists. A clip that can't be
    conformed is dropped and the scene renders as motion graphics (never fails the run)."""
    paths = [x for x in (paths or []) if Path(x).exists()]
    if not paths:
        return 0
    try:
        render.conform_clip(paths, out, job["W"], job["H"], job["fps"], job["duration"])
    except Exception as e:  # noqa: BLE001
        agent.log.warning("AI clip unusable; scene uses motion graphics", extra={"data": {"out": str(out), "error": str(e)[:300]}})
        return 0
    vtype = job["spec"].get("type", "")
    job["bg_video"] = str(out)
    job["overlay"] = overlay_mode == "always" or (overlay_mode == "auto" and vtype in DATA_SCENES)
    return 1


DATA_SCENES = {"title", "chapter", "big_stat", "timeline", "compare", "flow", "bars", "quote", "text_reveal"}


# =========================================================================== Video editing (assembly)
class EditIn(BaseModel):
    storyboard_path: str
    voice_manifest_path: str
    clips: list[str]
    mood: str = "mystery"
    opened: list[str] = Field(default_factory=list)  # scenes replaced by a HyperFrames opening (their motion isn't in the spec)


class EditOut(BaseModel):
    video_path: str
    captions_path: str
    duration_s: float
    chapters: list[dict]


class VideoEditingAgent(Agent[EditIn, EditOut]):
    name = "video_editing"
    responsibility = "Assemble clips, narration and music; mix and normalise audio; write captions and chapters."
    input_model, output_model = EditIn, EditOut
    permissions = frozenset({"render"})
    timeout_s = 1800

    def execute(self, p: EditIn, run_id: str) -> EditOut:
        rd = run_dir(run_id)
        sb = load_json(p.storyboard_path)
        vm = load_json(p.voice_manifest_path)
        silent = render.concat_videos(p.clips, rd / "long_silent.mp4")
        segs, cues, chapters, t = [], [], [], 0.0
        sec_seen = None
        for sc, v in zip(sb["scenes"], vm["scenes"]):
            sec = sc.get("section") or "Introduction"
            if sec != sec_seen:
                chapters.append({"start": round(t, 2), "title": sec})
                sec_seen = sec
            if v["wav"]:
                segs.append({"path": v["wav"], "start": t})
                for snt in v["sentences"]:
                    cues += render.split_cue(snt["text"], t + snt["start"], t + snt["end"])
            t += v["duration"]
        narr = render.build_narration_track(segs, t, rd / "narration.wav")
        score = music_provider.generate(rd / "music.wav", t + 1, mood=p.mood)
        _asset(run_id, "music", score, "procedural_score", music_provider.LICENSE)
        events, at = [], 0.0
        for sc, v in zip(sb["scenes"], vm["scenes"]):
            events += sfx.scene_events(sc["visual"], at, v["duration"], opened=sc["id"] in p.opened)
            at += v["duration"]
        hits = sfx.build_track(events, t + 1, rd / "sfx.wav")
        _asset(run_id, "audio", hits, "procedural_sfx", sfx.LICENSE, events=len(events))
        out = render.mix_and_mux(silent, narr, score, rd / "long_form.mp4", sfx=hits)
        srt = render.write_srt(cues, rd / "long_form.en.srt")
        _asset(run_id, "subtitle", srt, "creator_os", {"license": "Original work generated by this system", "commercial_use": True})
        _asset(run_id, "video", out, "ffmpeg", graphics.LICENSE, duration=t)
        for tmp in (silent, narr, score, hits):  # large intermediates; the muxed file is the deliverable
            Path(tmp).unlink(missing_ok=True)
        return EditOut(video_path=str(out), captions_path=str(srt), duration_s=round(t, 2), chapters=chapters)


# =========================================================================== Shorts
class ShortsIn(BaseModel):
    quick: bool = False
    script_path: str
    verified_path: str
    count: int = 2
    max_seconds: float = 58.0
    ai_clips: dict[str, list[str]] = Field(default_factory=dict)  # "short<k>:hook|fact:<id>|payoff" -> AI clips
    overlay: str = "auto"
    storyboard_path: str | None = None  # its drawings are reused, cropped for the tall frame


class ShortsOut(BaseModel):
    shorts: list[dict]
    rejected: list[dict] = Field(default_factory=list)


class ShortsGenerationAgent(Agent[ShortsIn, ShortsOut]):
    name = "shorts"
    responsibility = "Create 2-4 standalone vertical Shorts with hooks, narration and burned-in captions."
    system_prompt = "A Short must make sense with no context: hook in the first second, one idea, a payoff."
    input_model, output_model = ShortsIn, ShortsOut
    permissions = frozenset({"render", "tts", "llm"})
    timeout_s = 3600
    max_attempts = 2

    def execute(self, p: ShortsIn, run_id: str) -> ShortsOut:
        st = get_settings()
        script = load_json(p.script_path)
        facts = {f["id"]: f for f in load_json(p.verified_path)["facts"]}
        beats = {fid: b["text"] for s in script["sections"] if s.get("part") != "sources"
                 for b in s["beats"] for fid in b.get("fact_ids", [])}
        theme = _theme_dict(_brand())
        board = [sc for sc in load_json(p.storyboard_path)["scenes"] if sc["kind"] == "narration"] if p.storyboard_path else []
        made, rejected = [], []
        plans = script.get("shorts", [])
        series = bool(plans) and all(pl.get("part") for pl in plans)  # the engineer's cut: Part 1, 2, 3 of one story
        max_s = min(p.max_seconds, episode.SHORT_MAX_SECONDS) if series else p.max_seconds
        for k, plan in enumerate(plans):
            if len(made) >= (len(plans) if series else p.count):
                break
            spoken = [str(x).strip() for x in plan.get("lines") or [] if str(x).strip()]  # written for the Short: short and in order
            ids, said = [], set()
            for f in plan["fact_ids"]:  # deduplicate only when reading the original beats aloud
                if f in facts and (spoken or (beats.get(f) or f) not in said):
                    ids.append(f)
                    said.add(beats.get(f) or f)
            if not plan.get("hook") or not plan.get("payoff") or not ids:
                rejected.append({"title": plan.get("title"), "reason": "missing hook, payoff or verified facts (not standalone)"})
                continue
            sdir = run_dir(run_id) / "shorts" / f"short_{k + 1}"
            # fit to length: drop trailing lines (or facts) until the Short fits
            recap = series and plan["part"] > 1 and plan.get("recap")
            tail = [episode.end_line(plan["part"], plan["of"])] if series else []
            while True:
                body = spoken or [beats.get(f) or facts[f].get("narration") or facts[f]["claim"] for f in ids]
                lines = [plan["hook"], *body, plan["payoff"]]
                if series:
                    lines = episode.spoken_lines({**plan, "lines": body})
                locked = (run_dir(run_id) / "editor.json").exists()
                vo = synthesize_lines(lines, sdir / "voice", f"short{k+1}" if locked else "vo", run_id)
                if locked and vo["duration"] + .8 > max_s:
                    raise NonRetryable("Reviewed Short exceeds length limit. Re-edit before rendering.")
                if vo["duration"] + 0.8 <= max_s or len(body) == 1:
                    break
                spoken, ids = (spoken[:-1], ids) if spoken else ([], ids[:-1])
            body_ids = [ids[min(i, len(ids) - 1)] for i in range(len(body))]  # which fact each spoken line shows
            if vo["duration"] + 0.8 > max_s:
                rejected.append({"title": plan["title"], "reason": f"too long ({vo['duration']:.0f}s) even with one fact"})
                if series:
                    break  # a missing part breaks the chain: stop here, the check below says why
                continue
            # one visual per narration line, timed to its sentences
            line_specs = short_visuals(plan, body_ids, facts, beats, board)
            if p.quick:
                from ..quick import short
                made.append(short(run_id, sdir, plan, lines, line_specs, ids, p.verified_path))
                continue
            names = ["hook", *(f"fact:{fid}" for fid in body_ids), "payoff"]
            if recap:
                line_specs.insert(2, _card(plan["recap"]))
                names.insert(2, "recap")
            if tail:
                line_specs.append(_card(tail[0]))
                names.append("end")
            sent_counts = [len(sentences(x)) for x in lines]
            idx, jobs, t0 = 0, [], 0.0
            total = vo["duration"] + 0.8
            for li, (spec, n, name) in enumerate(zip(line_specs, sent_counts, names, strict=True)):
                sents = vo["sentences"][idx : idx + n]
                idx += n
                start = 0.0 if li == 0 else t0
                end = (sents[-1]["end"] + SENTENCE_GAP) if li < len(lines) - 1 else total
                words = [(w, ws - start, we - start) for s in sents for (w, ws, we) in render.word_timings(s["text"], s["start"], s["end"])]
                label = episode.part_label(plan["part"], plan["of"]) if name == "recap" else ""
                job = {"W": st.short_width, "H": st.short_height, "fps": st.fps, "duration": round(end - start, 3), "theme": theme, "section": label,
                       "progress": (start / total, end / total), "seed": 2, "spec": spec, "t_offset": start, "words": words,
                       "out": str(sdir / f"clip_{li:02d}.mp4")}
                _attach_ai(job, p.ai_clips.get(f"short{k + 1}:{name}"), p.overlay, sdir / f"ai_{li:02d}.mp4", self)
                jobs.append(job)
                t0 = end
            clips = render.render_scenes(jobs, workers=st.render_workers)
            silent = render.concat_videos(clips, sdir / "silent.mp4")
            payoff_at = jobs[-1 - len(tail)]["progress"][0] * total  # where the payoff (or the cliffhanger) starts
            score = music_provider.generate(sdir / "music.wav", total + 1, mood="drive", seed=11 + k, hit_at=payoff_at)
            narr_pad = sdir / "narration.wav"
            render.build_narration_track([{"path": vo["wav"], "start": 0.0}], total, narr_pad)
            events = [(0.0, "impact", 0.8)]  # the first frame lands with a hit
            for job in jobs:
                events += sfx.scene_events(job["spec"], job["progress"][0] * total, job["duration"])
            hits = sfx.build_track(events, total + 1, sdir / "sfx.wav", seed=5 + k)
            out = render.mix_and_mux(silent, narr_pad, score, sdir / f"short_{k + 1}.mp4", music_db=-19, sfx=hits, sfx_db=-8)
            for tmp in (silent, narr_pad, score, hits):
                Path(tmp).unlink(missing_ok=True)
            cues = [c for s in vo["sentences"] for c in render.split_cue(s["text"], s["start"], s["end"], 42)]
            srt = render.write_srt(cues, sdir / f"short_{k + 1}.en.srt")
            _asset(run_id, "video", out, "ffmpeg", graphics.LICENSE, video_kind="short")
            made.append({"path": str(out), "captions_path": str(srt), "title": plan["title"], "hook": plan["hook"], "payoff": plan["payoff"],
                         "fact_ids": ids, "duration_s": round(total, 2), "standalone_check": {"hook": True, "payoff": True, "facts": len(ids)},
                         **({key: plan.get(key) for key in ("part", "of", "recap", "cliffhanger", "series", "hashtag", "story")} | {"end_line": tail[0]}
                            if series else {})})
        if series and len(made) < len(plans):
            raise NonRetryable(f"The Shorts series is missing part {len(made) + 1} of {len(plans)}, so it can't chain: {rejected}")
        if len(made) < min(2, p.count):
            raise NonRetryable(f"Only {len(made)} Shorts met the standalone-value bar: {rejected}")
        return ShortsOut(shorts=made, rejected=rejected)


def _card(text: str) -> dict:
    """A line on its own card: whole sentences, never cut."""
    first = (sentences(text) or [text])[0].strip()
    return {"type": "title", "title": text.strip() if len(text) <= 110 else first, "subtitle": ""}


def _visual_terms(text: str) -> set[str]:
    return {w[:6] for w in re.findall(r"[a-z]{4,}", text.lower())
            if w not in {"this", "that", "were", "with", "from", "they", "what", "when", "then", "part", "into", "about"}}


def short_visuals(plan: dict, ids: list[str], facts: dict, beats: dict, board: list[dict]) -> list[dict]:
    """One visual per line. Allow the opening to reuse a body drawing when it matches the hook better."""
    board = [sc for sc in board if sc.get("id") != "sources" and sc.get("section") != "Sources"]
    by_text = {sc["text"]: sc["visual"] for sc in board}
    lines = plan.get("lines") or []
    used = []
    body = []
    for index, f in enumerate(ids):
        line = lines[index] if index < len(lines) else beats.get(f) or facts[f]["claim"]
        candidates = [sc for sc in board if f in sc.get("fact_ids", [])]
        terms = _visual_terms(line)

        def relevance(scene):
            labels = " ".join(str(e.get("text", "")) for e in scene["visual"].get("elements", []))
            return (len(terms & _visual_terms(scene["text"] + " " + labels)), scene["visual"]["type"] == "diagram")

        spec = facts[f].get("visual") or by_text.get(beats.get(f, ""))
        if candidates and lines:
            spec = max(candidates, key=relevance)["visual"]
        used.append(spec)
        body.append({k: v for k, v in spec.items() if k not in ("join_prev", "join_next", "title" if spec["type"] == "diagram" else "")} if spec else _card(line))
    drawings = [sc["visual"] for sc in board if sc["visual"]["type"] == "diagram"]
    free = [d for d in drawings if d not in used]
    strip = lambda d: {k: v for k, v in d.items() if k not in ("join_prev", "join_next", "title")}  # noqa: E731
    texts = {id(sc["visual"]): _visual_terms(sc["text"]) for sc in board}

    def near(text, options):
        terms = _visual_terms(text)
        return max(options, key=lambda d: len(terms & texts[id(d)]), default=None)

    title = re.sub(r"\s*#\w+", "", plan["title"]).strip()
    if plan.get("part") and (match := episode.PART_TITLE.match(title)):
        title = match.group("q")
    prompt = f"{title} {plan['hook']}"
    hook = near(prompt, free + [d for d in drawings if d in used])
    if hook and not _visual_terms(prompt) & texts[id(hook)]:
        hook = next((d for d in used if d and d["type"] == "diagram"), None)
    end = near(plan["payoff"], [d for d in free if d is not hook])
    # An editor can pin storyboard scenes after reviewing the generated drawings.
    # Use scene IDs so trimming a trailing voice line never shifts the closing shot.
    shots = plan.get("scene_ids") or {}
    if shots:
        scenes = {sc["id"]: sc["visual"] for sc in board if sc.get("id")}
        hook = scenes.get(shots.get("hook"), hook)
        end = scenes.get(shots.get("payoff"), end)
        for i, scene_id in enumerate(shots.get("lines", [])[:len(body)]):
            if scene_id in scenes:
                visual = scenes[scene_id]
                body[i] = strip(visual) if visual["type"] == "diagram" else visual
    # the first frame decides the swipe: open in the middle of the action, already drawn, not fading in from black
    opening = {**strip(hook), "title": title, "join_prev": True, "t_shift": 0.45} if hook else _card(title)
    return [opening, *body, strip(end) if end else _card(plan["payoff"])]


# =========================================================================== Thumbnails
class ThumbIn(BaseModel):
    script_path: str
    storyboard_path: str
    shorts: list[dict] = Field(default_factory=list)


class ThumbOut(BaseModel):
    long_variants: list[str]
    headline: str


class ThumbnailGenerationAgent(Agent[ThumbIn, ThumbOut]):
    name = "thumbnail"
    responsibility = "Create high-contrast 1280x720 thumbnails (two variants for testing) that match the video honestly."
    system_prompt = "Short, legible, curiosity without misleading. The thumbnail must reflect what the video actually shows."
    input_model, output_model = ThumbIn, ThumbOut
    permissions = frozenset({"image_gen"})

    def execute(self, p: ThumbIn, run_id: str) -> ThumbOut:
        script = load_json(p.script_path)
        headline = script.get("thumbnail_text") or script.get("title") or "Untitled"
        if script.get("cover_art"):
            from PIL import Image
            root = (Path(__file__).resolve().parents[3] / "seed/documentaries").resolve()
            name = script["cover_art"]
            if not re.fullmatch(r"[a-z0-9-]+", name):
                raise ValueError("Invalid cover folder")
            dest = run_dir(run_id) / "thumbnails"
            dest.mkdir(exist_ok=True)
            out = []
            for variant in ("thumb_a.jpg", "thumb_b.jpg"):
                src = (root / name / variant).resolve()
                if not src.is_relative_to(root) or src.stat().st_size > 2_000_000:
                    raise ValueError("Check cover path or size")
                with Image.open(src) as cover:
                    if cover.size != (1280, 720) or cover.format != "JPEG":
                        raise ValueError("Expected 1280x720 JPEG")
                    cover.load()
                path = dest / variant
                path.write_bytes(src.read_bytes())
                _asset(run_id, "thumbnail", path, "custom_art",
                       {"license": "Original AI-assisted illustration", "commercial_use": True})
                out.append(str(path))
        else:
            out = render_thumbnail_variants(run_id, headline, p.storyboard_path, alternate=script.get("alternate", ""))
        return ThumbOut(long_variants=out, headline=headline)


def render_thumbnail_variants(run_id: str, headline: str, storyboard_path: str, record_assets: bool = True, alternate: str = "") -> list[str]:
    """Pair each headline with a relevant scene, preferring different drawings for the two variants."""
    sb = load_json(storyboard_path)
    theme = graphics.Theme(**_theme_dict(_brand()))
    pref = graphics.THUMBNAIL_HEROES
    by_type: dict[str, dict] = {}
    for sc in sb["scenes"]:
        by_type.setdefault(sc["visual"]["type"], sc["visual"])
    drawings = [sc for sc in sb["scenes"] if sc["visual"]["type"] == "diagram"]
    visual_scenes = [by_type[t] for t in pref if t in by_type and t != "diagram"]
    if "scale_lab" in by_type:
        heroes = [sc["visual"] for sc in sb["scenes"] if sc["visual"].get("mode") in ("arch", "scale")]
        visual_scenes = heroes or visual_scenes
        if not alternate:
            alternate = "THE MODEL GAP"
    picks = []
    used_set = None
    for text in (headline, alternate or headline):
        if drawings:
            terms = set(re.findall(r"[a-z0-9]{3,}", text.lower())) - {"the", "and", "was", "that", "this", "here"}

            def relevance(scene):
                words = re.findall(r"[a-z0-9]+", scene.get("text", "").lower())
                matches = len(terms.intersection(words))
                fresh = scene["visual"].get("set") != used_set
                return (matches, fresh) if alternate and alternate != headline else (fresh, matches)

            chosen = max(drawings, key=relevance)
            picks.append(chosen["visual"])
            used_set = chosen["visual"].get("set")
            drawings.remove(chosen)
        elif visual_scenes:
            picks.append(visual_scenes.pop(0))
        elif picks:
            picks.append(picks[0])
    if not picks:
        raise NonRetryable("No suitable hero visual for a thumbnail")
    out = []
    tdir = run_dir(run_id) / "thumbnails"
    tdir.mkdir(parents=True, exist_ok=True)
    for i, spec in enumerate(picks):
        path = tdir / f"thumb_{'ab'[i]}.jpg"
        graphics.render_thumbnail(path, alternate if i and alternate else headline, spec, theme)
        if path.stat().st_size > 2_000_000:
            raise NonRetryable("Thumbnail exceeds YouTube's 2 MB limit")
        out.append(str(path))
        if record_assets:
            _asset(run_id, "thumbnail", path, "motion_graphics", graphics.LICENSE)
    return out


_ = probe_duration
