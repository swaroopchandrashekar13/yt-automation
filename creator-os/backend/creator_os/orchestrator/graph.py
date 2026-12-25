"""CEO Orchestrator: the production workflow as a LangGraph state machine.

* Persistent state: every step is checkpointed in SQLite (SqliteSaver), so a
  crashed or paused run resumes from the last completed step.
* Control: before each step the orchestrator reads the run's control flag
  (pause / cancel) set from the dashboard.
* Quality gate: a failing script review loops back to the scriptwriter once
  with feedback, then fails the run.
* Approval gate: publishing is behind a LangGraph interrupt; the run waits in
  `awaiting_approval` until the owner approves in the dashboard (or CLI)."""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from .. import costs, episode
from ..agents import content, distribution, production
from ..agents.common import load_json, run_dir, save_json
from ..config import get_settings
from ..db import Run, Topic, Video, session, utcnow
from ..logging_setup import get_logger

log = get_logger("orchestrator")


class Cancelled(RuntimeError):
    pass


class Paused(RuntimeError):
    pass


class AwaitingScript(RuntimeError):
    """A run with params.script_source == "chat" stops here until a chat assistant
    (Claude Desktop via the MCP server) submits the script for this attempt."""


class AwaitingGPU(RuntimeError):
    """A run with params.visuals == "ai_video" waits here while its clip jobs run on the
    GPU. The worker is freed for other runs; its poller queues this run again."""


class State(TypedDict, total=False):
    run_id: str
    params: dict
    topic: dict
    research: dict
    fact_check: dict
    script: dict
    storyboard: dict
    quality: dict
    quality_attempts: int
    estimate: dict
    voice: dict
    keyframes: dict
    ai_clips: dict
    opening: dict
    clips: dict
    edit: dict
    shorts: dict
    thumbnails: dict
    seo: dict
    videos: dict  # {"long": video_id, "shorts": [ids]}
    qa: dict
    compliance: dict
    approval: dict
    publish: dict


def _gate(state: State, step: str) -> None:
    # The exception is raised after the session commits; raising inside it would roll the status back.
    with session() as s:
        r = s.get(Run, state["run_id"])
        control = r.control
        if control == "cancel":
            r.status, r.updated_at = "cancelled", utcnow()
        elif control == "pause":
            r.status, r.updated_at = "paused", utcnow()
        else:
            r.status, r.current_step, r.updated_at = "running", step, utcnow()
    if control == "cancel":
        raise Cancelled(step)
    if control == "pause":
        raise Paused(step)


def _stop_if_requested(state: State) -> None:
    with session() as s:
        control = s.get(Run, state["run_id"]).control
    if control in ("pause", "cancel"):
        _gate(state, "")


# Steps that use every core. Only one such job runs at a time in a process (see heavy.py).
HEAVY_STEPS = {"voice", "keyframes", "opening", "render_scenes", "edit_video", "shorts", "thumbnails", "video_qa"}


def node(step: str):
    def deco(fn):
        def wrapped(state: State) -> dict:
            _gate(state, step)
            log.info("step started", extra={"data": {"step": step, "run_id": state["run_id"]}})
            try:
                if step in HEAVY_STEPS:
                    from ..heavy import heavy

                    with heavy("creator-os", f"{step} for {state['run_id']}"):
                        return fn(state)
                return fn(state)
            except (Paused, Cancelled, AwaitingScript, AwaitingGPU):
                raise
            except Exception:
                _stop_if_requested(state)  # a pause/cancel pressed during the step wins over the step's error
                raise

        wrapped.__name__ = step
        return wrapped

    return deco


R = lambda s: s["run_id"]  # noqa: E731


@node("discover_topic")
def n_discover(s: State):
    p = s.get("params", {})
    out = content.TopicDiscoveryAgent().run({"niche": p.get("niche", ""), "preferred_slug": p.get("topic_slug"),
                                             "custom_title": p.get("topic_title", ""), "custom_angle": p.get("topic_angle", "")}, R(s))
    return {"topic": out.model_dump()}


@node("research")
def n_research(s: State):
    t = s["topic"]
    p = s.get("params", {})
    out = content.ResearchAgent().run({"topic_id": t["topic_id"], "slug": t["slug"], "title": t["title"], "angle": t["angle"],
                                       "channel": p.get("channel") or {}, "brief": episode.RESEARCH_BRIEF if episode.is_engineers_cut(p) else ""}, R(s))
    return {"research": out.model_dump()}


@node("fact_check")
def n_factcheck(s: State):
    return {"fact_check": content.FactCheckingAgent().run({"dossier_path": s["research"]["dossier_path"]}, R(s)).model_dump()}


def chat_script_path(run_id: str) -> Path:
    return run_dir(run_id) / "script" / "chat_submission.json"


def submit_chat_script(run_id: str, script: dict, attempt: int) -> None:
    """Store a chat-written script for this quality attempt and queue the run to continue."""
    save_json(chat_script_path(run_id), {"attempt": attempt, "script": script})
    with session() as db:
        r = db.get(Run, run_id)
        r.status, r.control, r.error, r.updated_at = "queued", "", None, utcnow()
        r.params = {**r.params, "_resume": True}


@node("write_script")
def n_script(s: State):
    fb = s.get("quality", {}).get("issues", []) if s.get("quality") else []
    provided = None
    if s.get("params", {}).get("script_source") == "chat":
        sub = chat_script_path(R(s))
        saved = load_json(str(sub)) if sub.exists() else {}
        if saved.get("attempt") != s.get("quality_attempts", 0):
            raise AwaitingScript("write_script")  # nothing submitted yet for this attempt
        provided = saved["script"]
    out = content.ScriptwritingAgent().run({"topic_id": s["topic"]["topic_id"], "verified_path": s["fact_check"]["verified_path"], "feedback": fb,
                                            "provided": provided, "channel": s.get("params", {}).get("channel") or {},
                                            "episode_format": episode.episode_format(s.get("params"))}, R(s))
    return {"script": out.model_dump()}


@node("storyboard")
def n_storyboard(s: State):
    out = content.StoryboardAgent().run({"script_path": s["script"]["script_path"], "verified_path": s["fact_check"]["verified_path"],
                                         "draw": not script_only(s)}, R(s))
    return {"storyboard": out.model_dump()}


@node("quality_gate")
def n_quality(s: State):
    out = content.ContentQualityAgent().run({"script_path": s["script"]["script_path"], "storyboard_path": s["storyboard"]["storyboard_path"],
                                            "min_words": least_words(s), "episode_format": episode.episode_format(s.get("params"))}, R(s))
    est = costs.estimate_video_cost(s["script"]["word_count"], n_shorts=shorts_count(s))
    if est["total_usd"] > 0:
        costs.check_paid_call(est["total_usd"])  # pauses the run (BudgetExceeded) if the budget can't cover it
    return {"quality": out.model_dump(), "quality_attempts": s.get("quality_attempts", 0) + 1, "estimate": est}


def script_only(s: State) -> bool:
    """A run with params.stop_after == "script" is for the studio (yt-automation): it ends with a checked script
    and storyboard, and the studio makes and uploads the video."""
    return s.get("params", {}).get("stop_after") == "script"


def shorts_count(s: State) -> int:
    """The engineer's cut makes its whole Shorts series (3 parts); other runs make the Shorts they asked for."""
    return 3 if episode.is_engineers_cut(s.get("params")) else s.get("params", {}).get("shorts", 2)


def least_words(s: State) -> int:
    """A studio channel's script may fall a quarter short of its shortest length, no more: less than that is thin research.
    The engineer's cut needs its full 12 minutes: that length is what earns watch hours."""
    if episode.episode_format(s.get("params")) == episode.QUICK:
        return 170
    if episode.is_engineers_cut(s.get("params")):
        return episode.WORDS[0]
    words = (s.get("params", {}).get("channel") or {}).get("words") or {}
    return max(250, int(words.get("min", 0) * 0.75))


def route_quality(s: State) -> str:
    if s["quality"]["passed"]:
        return "script_ready" if script_only(s) else "voice"
    if s.get("quality_attempts", 0) < 2 and s["script"]["provider"] != "offline_composer":
        return "write_script"
    return "quality_failed"


@node("quality_failed")
def n_quality_failed(s: State):
    raise RuntimeError("Script rejected by Content Quality: " + "; ".join(s["quality"]["issues"]))


@node("script_ready")
def n_script_ready(s: State):
    """The end of a script-only run. Its topic counts as made, so no channel gets the same story twice."""
    with session() as db:
        db.get(Topic, s["topic"]["topic_id"]).status = "produced"
    return {}


@node("voice")
def n_voice(s: State):
    return {"voice": production.VoiceGenerationAgent().run({"storyboard_path": s["storyboard"]["storyboard_path"]}, R(s)).model_dump()}


@node("keyframes")
def n_keyframes(s: State):
    return {"keyframes": production.ImageGenerationAgent().run({"storyboard_path": s["storyboard"]["storyboard_path"]}, R(s)).model_dump()}


def _ai_fallback(s: State, reason: str) -> dict:
    log.warning("AI video step fell back to motion graphics", extra={"data": {"run_id": R(s), "reason": reason[:500]}})
    return {"enabled": True, "clips": {}, "used": 0, "total": 0, "fallbacks": [], "notes": [reason[:500]], "usd": 0.0}


@node("ai_clips")
def n_ai_clips(s: State):
    """Opt-in only. Motion-graphics runs pass straight through and never load the GPU code."""
    p = s.get("params", {})
    if p.get("visuals") != "ai_video":
        return {"ai_clips": {"enabled": False}}
    try:
        from ..agents import ai_video

        out = ai_video.AIVideoAgent().run({"storyboard_path": s["storyboard"]["storyboard_path"], "voice_manifest_path": s["voice"]["manifest_path"],
                                           "script_path": s["script"]["script_path"], "verified_path": s["fact_check"]["verified_path"],
                                           "keyframes": s["keyframes"]["keyframes"], "profile": p.get("video_profile"),
                                           "start_from": p.get("video_start_from"), "shorts": shorts_count(s),
                                           "max_clips": p.get("max_ai_clips")}, R(s))
    except Exception as e:  # noqa: BLE001 - an AI-video problem must never break the run
        return {"ai_clips": _ai_fallback(s, f"AI video step failed, used motion graphics: {type(e).__name__}: {e}")}
    if not out.done:
        raise AwaitingGPU("ai_clips")
    return {"ai_clips": out.summary}


def _ai(s: State) -> dict:
    a = s.get("ai_clips") or {}
    return a if a.get("enabled") else {}


@node("opening")
def n_opening(s: State):
    """The hook scene animated with HyperFrames. Never fails the run: any problem keeps the scene's motion graphics."""
    try:
        if s.get("params", {}).get("episode_format") == "creator":
            return {"opening": {"enabled": False}}
        from ..agents.opening import OpeningAgent

        out = OpeningAgent().run({"storyboard_path": s["storyboard"]["storyboard_path"], "voice_manifest_path": s["voice"]["manifest_path"],
                                  "verified_path": s["fact_check"]["verified_path"]}, R(s))
        return {"opening": out.model_dump()}
    except (Paused, Cancelled):
        raise
    except Exception as e:  # noqa: BLE001
        log.warning("opening step failed; the scene keeps its motion graphics", extra={"data": {"run_id": R(s), "error": str(e)[:300]}})
        return {"opening": {"enabled": True, "clips": {}, "notes": [f"opening failed: {type(e).__name__}: {str(e)[:300]}"]}}


@node("render_scenes")
def n_clips(s: State):
    ai = _ai(s)
    out = production.VideoGenerationAgent().run({"storyboard_path": s["storyboard"]["storyboard_path"], "voice_manifest_path": s["voice"]["manifest_path"],
                                                 "opening": (s.get("opening") or {}).get("clips", {}),
                                                 "ai_clips": {k: v for k, v in ai.get("clips", {}).items() if not k.startswith("short")},
                                                 "overlay": get_settings().video_gen_overlay}, R(s))
    return {"clips": out.model_dump()}


@node("edit_video")
def n_edit(s: State):
    if episode.episode_format(s.get("params")) == episode.QUICK:
        from ..quick import film
        return {"edit": film(s)}
    out = production.VideoEditingAgent().run({"storyboard_path": s["storyboard"]["storyboard_path"], "voice_manifest_path": s["voice"]["manifest_path"],
                                              "clips": s["clips"]["clips"], "opened": list((s.get("opening") or {}).get("clips", {}))}, R(s))
    return {"edit": out.model_dump()}


@node("shorts")
def n_shorts(s: State):
    if s["params"].get("episode_format") == "creator" and not shorts_count(s):
        return {"shorts": {"shorts": []}}
    out = production.ShortsGenerationAgent().run({"quick": episode.episode_format(s.get("params")) == episode.QUICK, "script_path": s["script"]["script_path"], "verified_path": s["fact_check"]["verified_path"],
                                                  "count": shorts_count(s), "storyboard_path": s["storyboard"]["storyboard_path"],
                                                  "ai_clips": {k: v for k, v in _ai(s).get("clips", {}).items() if k.startswith("short")},
                                                  "overlay": get_settings().video_gen_overlay}, R(s))
    return {"shorts": out.model_dump()}


@node("thumbnails")
def n_thumbs(s: State):
    out = production.ThumbnailGenerationAgent().run({"script_path": s["script"]["script_path"], "storyboard_path": s["storyboard"]["storyboard_path"]}, R(s))
    return {"thumbnails": out.model_dump()}


@node("seo")
def n_seo(s: State):
    if s["params"].get("episode_format") == "creator":
        from ..documentary import metadata
        return metadata(s)
    out = distribution.SEOAgent().run({"script_path": s["script"]["script_path"], "chapters": s["edit"]["chapters"], "duration_s": s["edit"]["duration_s"],
                                       "shorts": s["shorts"]["shorts"], "ai_visuals": bool(_ai(s).get("used")),
                                       "storyboard_path": s["storyboard"]["storyboard_path"]}, R(s))
    return {"seo": out.model_dump()}


@node("register_videos")
def n_register(s: State):
    """Idempotent: re-running this step reuses the rows created earlier."""
    run_id, tid = R(s), s["topic"]["topic_id"]
    with session() as db:
        existing = {v.path: v for v in db.query(Video).filter_by(run_id=run_id)}
        long_v = existing.get(s["edit"]["video_path"]) or Video(run_id=run_id, topic_id=tid, kind="long", path=s["edit"]["video_path"])
        long_v.thumbnail_path = s["thumbnails"]["long_variants"][0]
        long_v.captions_path = s["edit"]["captions_path"]
        long_v.duration_s = s["edit"]["duration_s"]
        long_v.metadata_ = s["seo"]["long"]
        db.add(long_v)
        db.flush()
        short_ids = []
        for sh, meta in zip(s["shorts"]["shorts"], s["seo"]["shorts"]):
            v = existing.get(sh["path"]) or Video(run_id=run_id, topic_id=tid, kind="short", path=sh["path"])
            v.parent_id, v.captions_path, v.duration_s, v.metadata_ = long_v.id, sh["captions_path"], sh["duration_s"], meta
            db.add(v)
            db.flush()
            short_ids.append(v.id)
        topic = db.get(Topic, tid)
        topic.status = "produced"
        ids = {"long": long_v.id, "shorts": short_ids}
    for vid in [ids["long"], *ids["shorts"]]:
        costs.record("pipeline", "", {"note": "free providers"}, 0.0, run_id=run_id, video_id=vid)
    return {"videos": ids}


@node("video_qa")
def n_qa(s: State):
    results, all_ok = {}, True
    with session() as db:
        vids = [(v.id, v.path, v.captions_path, v.kind) for v in db.query(Video).filter(Video.id.in_([s["videos"]["long"], *s["videos"]["shorts"]]))]
    for vid, path, caps, kind in vids:
        least = episode.LONG_MIN_SECONDS if kind == "long" and episode.is_engineers_cut(s.get("params")) else 120
        quick = episode.episode_format(s.get("params")) == episode.QUICK
        if quick and kind == "long":
            least = 60
        out = distribution.VideoQAAgent().run({"video_path": path, "captions_path": caps, "kind": kind, "min_duration_s": least}, R(s))
        results[vid] = out.model_dump()
        if quick:
            from ..quick import check_cut
            check_cut(results[vid], path, kind)
        all_ok &= results[vid]["passed"]
        with session() as db:
            db.get(Video, vid).qa = results[vid]
    return {"qa": {"passed": all_ok, "results": results}}


@node("compliance")
def n_compliance(s: State):
    results, ok = {}, True
    with session() as db:
        vids = [(v.id, dict(v.metadata_)) for v in db.query(Video).filter(Video.id.in_([s["videos"]["long"], *s["videos"]["shorts"]]))]
    for vid, meta in vids:
        out = distribution.ComplianceAgent().run({"video_id": vid, "verified_path": s["fact_check"]["verified_path"], "metadata": meta}, R(s))
        results[vid] = out.model_dump()
        ok &= out.passed
    if not (ok and s["qa"]["passed"]):
        raise RuntimeError("Rejected: QA or compliance failed. Assets are preserved for review; see the Compliance page.")
    return {"compliance": {"passed": ok, "results": results}}


def _free_topic(run_id: str) -> None:
    """A rejected video never reached viewers, so its topic may be made again."""
    with session() as db:
        for t in db.query(Topic).filter_by(run_id=run_id, status="produced"):
            t.status = "candidate"


@node("await_approval")
def n_approval(s: State):
    with session() as db:
        r = db.get(Run, R(s))
        r.status = "awaiting_approval"
    decision = interrupt({"message": "Review the video, Shorts and metadata, then approve upload.", "videos": s["videos"]})
    if not decision or not decision.get("approved"):
        _free_topic(R(s))
        return {"approval": {"approved": False}}
    if "studio_route" in (s.get("params") or {}):
        raise ValueError("Portal runs need per-video approval")
    from ..release import validate_schedule
    ids = decision.get("video_ids") or [s["videos"]["long"], *s["videos"]["shorts"]]
    validate_schedule(R(s), ids, decision.get("schedule"), shared=decision.get("publish_at"),
                      privacy=decision.get("privacy", "private"), creator=s["params"].get("episode_format") == "creator")
    with session() as db:
        for vid in ids:
            db.get(Video, vid).approved = True
    return {"approval": decision}


def route_approval(s: State) -> str:
    return "publish" if s.get("approval", {}).get("approved") else END


@node("publish")
def n_publish(s: State):
    if "studio_route" in (s.get("params") or {}):
        raise ValueError("Portal runs need per-video approval")
    a = s["approval"]
    ids = a.get("video_ids") or [s["videos"]["long"], *s["videos"]["shorts"]]
    out = distribution.YouTubePublishingAgent().run({"video_ids": ids, "privacy": a.get("privacy", "private"), "publish_at": a.get("publish_at"),
                                                     "approved_by_owner": True, "schedule": a.get("schedule") or {}}, R(s))
    return {"publish": out.model_dump()}


def build_graph(checkpointer=None):
    g = StateGraph(State)
    for name, fn in [("discover_topic", n_discover), ("research", n_research), ("fact_check", n_factcheck), ("write_script", n_script),
                     ("storyboard", n_storyboard), ("quality_gate", n_quality), ("quality_failed", n_quality_failed), ("script_ready", n_script_ready), ("voice", n_voice),
                     ("keyframes", n_keyframes), ("ai_clips", n_ai_clips), ("opening", n_opening), ("render_scenes", n_clips), ("edit_video", n_edit), ("shorts", n_shorts),
                     ("thumbnails", n_thumbs), ("seo", n_seo), ("register_videos", n_register), ("video_qa", n_qa),
                     ("compliance", n_compliance), ("await_approval", n_approval), ("publish", n_publish)]:
        g.add_node(name, fn)
    from ..documentary import reviewed

    g.add_node("reviewed_cut", node("reviewed_cut")(reviewed))
    g.add_conditional_edges(START, lambda s: "reviewed_cut" if s["params"].get("episode_format") == "creator" else "discover_topic",
                            ["reviewed_cut", "discover_topic"])
    g.add_edge("reviewed_cut", "voice")
    for a, b in [("discover_topic", "research"), ("research", "fact_check"), ("fact_check", "write_script"), ("write_script", "storyboard"),
                 ("storyboard", "quality_gate"), ("voice", "keyframes"), ("keyframes", "ai_clips"), ("ai_clips", "opening"), ("opening", "render_scenes"), ("render_scenes", "edit_video"),
                 ("edit_video", "shorts"), ("shorts", "thumbnails"), ("thumbnails", "seo"), ("seo", "register_videos"),
                 ("register_videos", "video_qa"), ("video_qa", "compliance"), ("compliance", "await_approval"), ("publish", END)]:
        g.add_edge(a, b)
    g.add_conditional_edges("quality_gate", route_quality, ["voice", "write_script", "quality_failed", "script_ready"])
    g.add_edge("quality_failed", END)
    g.add_edge("script_ready", END)
    g.add_conditional_edges("await_approval", route_approval, ["publish", END])
    return g.compile(checkpointer=checkpointer)


# --------------------------------------------------------------------------- runner
_lock = threading.Lock()
_graph = None


def graph():
    global _graph
    with _lock:
        if _graph is None:
            conn = sqlite3.connect(str(get_settings().checkpoint_path), check_same_thread=False)
            _graph = build_graph(SqliteSaver(conn))
        return _graph


def create_run(params: dict | None = None) -> str:
    from ..config import apply_default_visuals, apply_episode_format

    with session() as s:
        r = Run(params=apply_episode_format(apply_default_visuals(params or {})), status="queued")
        s.add(r)
        s.flush()
        return r.id


def _config(run_id: str) -> dict:
    return {"configurable": {"thread_id": run_id}, "recursion_limit": 60}


def execute(run_id: str, resume: Any = None, fresh: bool = False) -> dict:
    """Run (or resume) a workflow until it finishes, pauses, fails or waits for approval."""
    g = graph()
    with session() as s:
        r = s.get(Run, run_id)
        params = r.params
        r.control = ""
        r.error = None
        r.status = "running"
    try:
        if fresh:
            inp: Any = {"run_id": run_id, "params": params}
        elif resume is not None:
            inp = Command(resume=resume)
        elif g.get_state(_config(run_id)).values:
            inp = None  # continue from the last checkpoint
        else:
            inp = {"run_id": run_id, "params": params}  # nothing checkpointed yet: start from the beginning
        g.invoke(inp, _config(run_id))
        snap = g.get_state(_config(run_id))
        status = "awaiting_approval" if snap.next and "await_approval" in snap.next else "completed"
        with session() as s:
            r = s.get(Run, run_id)
            if not snap.next and snap.values.get("approval", {}).get("approved") is False:
                status = "cancelled"  # rejected: its script doesn't count as published material
                r.current_step = "rejected"
            r.status, r.updated_at = status, utcnow()
            if status == "completed":
                r.current_step = "done"
        return {"run_id": run_id, "status": status}
    except Paused:
        return {"run_id": run_id, "status": "paused"}
    except AwaitingScript:
        with session() as s:
            r = s.get(Run, run_id)
            r.status, r.updated_at = "awaiting_script", utcnow()
        return {"run_id": run_id, "status": "awaiting_script"}
    except AwaitingGPU:
        with session() as s:
            r = s.get(Run, run_id)
            ctl, r.control = r.control, ""  # a pause/cancel pressed during this pass is kept, not lost on the next pass
            r.status, r.updated_at = {"pause": "paused", "cancel": "cancelled"}.get(ctl, "awaiting_gpu"), utcnow()
            status = r.status
        if status == "cancelled":
            cancel_gpu_jobs(run_id)
        return {"run_id": run_id, "status": status}
    except Cancelled:
        cancel_gpu_jobs(run_id)
        return {"run_id": run_id, "status": "cancelled"}
    except (costs.BudgetExceeded, costs.PaidCallsDisabled) as e:
        with session() as s:
            r = s.get(Run, run_id)
            r.status, r.error = "paused", f"Budget guard: {e}"
        return {"run_id": run_id, "status": "paused", "error": str(e)}
    except Exception as e:
        from ..usage_limit import is_usage_limit, resume_after

        if is_usage_limit(str(e)):  # the plan's limit: wait for the reset and carry on, instead of failing
            when = resume_after(str(e))
            log.warning("run paused until the plan's usage limit resets", extra={"data": {"run_id": run_id, "resume_after": when.isoformat()}})
            with session() as s:
                r = s.get(Run, run_id)
                r.status, r.updated_at = "paused", utcnow()
                r.error = f"Usage limit reached; it resumes by itself after {when.isoformat(timespec='minutes')} UTC. ({str(e)[:300]})"
                r.params = {**(r.params or {}), "_resume_after": when.isoformat()}
            return {"run_id": run_id, "status": "paused", "error": str(e)}
        log.exception("run failed")
        with session() as s:
            r = s.get(Run, run_id)
            r.status, r.error, r.updated_at = "failed", f"{type(e).__name__}: {e}"[:4000], utcnow()
        return {"run_id": run_id, "status": "failed", "error": str(e)}


def cancel_gpu_jobs(run_id: str) -> int:
    """Best effort: stop paying for clip jobs of a cancelled run. Never raises."""
    try:
        from ..agents.ai_video import cancel_run, manifest_path

        return cancel_run(run_id) if manifest_path(run_id).exists() else 0
    except Exception as e:  # noqa: BLE001
        log.warning("could not cancel GPU jobs", extra={"data": {"run_id": run_id, "error": str(e)}})
        return 0


def start_async(run_id: str, **kw) -> threading.Thread:
    t = threading.Thread(target=execute, args=(run_id,), kwargs=kw, daemon=True, name=f"run-{run_id}")
    t.start()
    return t


def run_state(run_id: str) -> dict:
    snap = graph().get_state(_config(run_id))
    return {"values": snap.values, "next": list(snap.next or [])}
