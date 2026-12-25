"""FastAPI service: control plane for the dashboard.

Auth: every /api route requires `Authorization: Bearer <CREATOR_OS_OWNER_TOKEN>`
(or ?token= for media URLs used by <video>/<img> tags). If no owner token is
configured, the API only accepts requests from localhost."""
from __future__ import annotations

import hmac
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.orm import object_session

from .. import costs, secrets_store
from ..agents.registry import AGENTS
from ..config import get_settings
from ..db import AgentRun, ComplianceReport, Publication, Run, Topic, Video, init_db, session
from ..logging_setup import setup_logging
from ..providers.llm import LLMChain
from ..providers.tts import TTSChain
from ..worker import get_schedule, reload_scheduler, set_schedule, worker

ALLOWED_SECRETS = {"elevenlabs_api_key", "gemini_api_key", "openrouter_api_key", "youtube_api_key", "runpod_api_key", "video_worker_token"}
PUBLIC = {"/api/health", "/api/youtube/oauth/callback", "/api/gemini/oauth/callback"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    init_db()
    worker.start()
    reload_scheduler()
    yield
    worker.stop()


app = FastAPI(title="AI Creator OS", version="0.1.0", lifespan=lifespan)


@app.middleware("http")
async def auth(request: Request, call_next):
    path = request.url.path
    if path.startswith(("/api", "/media")) and path not in PUBLIC:
        token = get_settings().owner_token.get_secret_value()
        if token:
            given = request.headers.get("authorization", "").removeprefix("Bearer ").strip() or request.query_params.get("token", "")
            if not hmac.compare_digest(given, token):
                return JSONResponse({"detail": "unauthorized"}, status_code=401)
        elif request.client and request.client.host not in ("127.0.0.1", "::1", "localhost", "testclient"):
            return JSONResponse({"detail": "Set CREATOR_OS_OWNER_TOKEN to allow remote access"}, status_code=401)
        if client := request.headers.get("x-creator-os-client"):
            # The MCP server sends this: a chat assistant is connected and can take LLM tasks.
            from ..providers.assistant import touch_presence

            touch_presence(client)
    return await call_next(request)


def _run_title(r: Run) -> str | None:
    """A name people recognise: the long video's title, else the chosen topic."""
    s = object_session(r)
    if s is not None:
        v = s.query(Video).filter_by(run_id=r.id, kind="long").first()
        if v and (v.metadata_ or {}).get("title"):
            return v.metadata_["title"]
        t = s.query(Topic).filter_by(run_id=r.id).first()
        if t:
            return t.title
    p = r.params or {}
    return p.get("topic_title") or (p["topic_slug"].replace("-", " ").capitalize() if p.get("topic_slug") else None)


def _run_dict(r: Run) -> dict:
    return {"id": r.id, "title": _run_title(r), "status": r.status, "current_step": r.current_step, "params": r.params, "error": r.error,
            "created_at": r.created_at, "updated_at": r.updated_at, "cost_usd": costs.run_cost(r.id)}


def _video_dict(v: Video) -> dict:
    return {"id": v.id, "run_id": v.run_id, "kind": v.kind, "parent_id": v.parent_id, "duration_s": v.duration_s, "status": v.status,
            "approved": v.approved, "metadata": v.metadata_, "qa": v.qa, "compliance": v.compliance, "created_at": v.created_at,
            "file_url": f"/media/videos/{v.id}/file", "thumbnail_url": f"/media/videos/{v.id}/thumbnail" if v.thumbnail_path else None,
            "captions_url": f"/media/videos/{v.id}/captions" if v.captions_path else None,
            "captions_vtt_url": f"/media/videos/{v.id}/captions.vtt" if v.captions_path else None}


# ------------------------------------------------------------------ health / overview
@app.get("/api/health")
def health():
    return {"ok": True, "worker_running": worker.current, "time": datetime.utcnow().isoformat()}


@app.get("/api/overview")
def overview():
    from ..youtube.client import is_connected

    with session() as s:
        runs = [_run_dict(r) for r in s.query(Run).order_by(Run.created_at.desc()).limit(10)]
        counts = {st: s.query(Run).filter_by(status=st).count() for st in ("queued", "running", "paused", "awaiting_approval", "awaiting_gpu", "completed", "failed")}
        videos = s.query(Video).count()
        uploaded = s.query(Publication).filter_by(status="uploaded").count()
    from ..providers.assistant import list_tasks, presence

    llm = LLMChain()
    return {"runs": runs, "run_counts": counts, "videos": videos, "uploaded": uploaded, "costs": costs.summary(),
            "llm_active": {"text": llm.active(), "web_search": llm.active(grounded=True)},
            "assistant": {**presence(), "pending_tasks": len(list_tasks("pending"))},
            "providers": {"llm": [{"name": p.name, "available": p.available() or p.name == "offline"} for p in llm.providers],
                          "tts": [{"name": p.name, "available": p.available()} for p in TTSChain().providers],
                          "images": [{"name": "motion_graphics", "available": True}],
                          "video": _video_gen_providers()},
            "youtube_connected": is_connected(), "current_run": worker.current, "schedule_enabled": get_schedule().get("enabled", False)}


# ------------------------------------------------------------------ runs
@app.get("/api/runs")
def list_runs(limit: int = 50):
    with session() as s:
        return [_run_dict(r) for r in s.query(Run).order_by(Run.created_at.desc()).limit(limit)]


STUDIO_NEVER = {"fatalflawsdocs"}  # a studio channel brief may never be Fatal Flaws: its videos are made here, its own way
CHANNEL_TEXT = ("slug", "name", "handle", "about", "tone", "opening", "structure", "ending", "research")


def _studio_channel(raw) -> dict:
    """The studio channel a run writes for: its name, script brief and length. Only known fields are kept."""
    if not isinstance(raw, dict) or not str(raw.get("name") or "").strip():
        raise HTTPException(400, "channel must be an object with at least a name")
    if str(raw.get("handle") or "").strip().lstrip("@").lower() in STUDIO_NEVER:
        raise HTTPException(400, f"{raw['handle']} is a channel this system must never touch")
    out = {k: " ".join(str(raw[k]).split())[:1200] for k in CHANNEL_TEXT if raw.get(k)}
    if raw.get("words"):
        try:
            lo, hi = int(raw["words"]["min"]), int(raw["words"]["max"])
        except (TypeError, KeyError, ValueError) as e:
            raise HTTPException(400, "channel.words needs whole numbers min and max") from e
        if not 250 <= lo <= hi <= 6000:
            raise HTTPException(400, "channel.words: min must be at least 250 and max at most 6000")
        out["words"] = {"min": lo, "max": hi}
    return out


from .studio import router as studio_router  # noqa: E402

app.include_router(studio_router)


@app.post("/api/runs")
def start_run(body: dict = Body(default={})):
    return create_run(body)


def create_run(body: dict, route: dict | None = None):
    params = {k: body.get(k) for k in ("topic_slug", "niche", "shorts", "script_source", "topic_title", "topic_angle") if body.get(k)}
    if route is not None:
        params.update(studio_route=route, visuals="motion_graphics")
    elif str(body.get("client_ref", "")).startswith("portal-"):
        raise HTTPException(400, "Reserved client reference")
    if body.get("client_ref"):  # the studio's queue: asking twice for the same story returns the run it already has
        ref = params["client_ref"] = str(body["client_ref"])[:100]
        with session() as s:
            for r in s.query(Run).filter(Run.status != "cancelled").order_by(Run.created_at.desc()):
                if (r.params or {}).get("client_ref") == ref:
                    return {"run_id": r.id, "existing": True}
    if body.get("stop_after"):
        if body["stop_after"] != "script":
            raise HTTPException(400, "stop_after must be 'script' or omitted")
        params["stop_after"] = "script"
    if body.get("channel"):
        params["channel"] = _studio_channel(body["channel"])
    if body.get("episode_format"):  # this app's own channel only; studio runs keep their channel's format
        if body["episode_format"] not in ("engineers_cut", "classic", "quick_explainer"):
            raise HTTPException(400, "episode_format must be 'engineers_cut', 'classic' or 'quick_explainer'")
        if not params.get("channel"):
            params["episode_format"] = body["episode_format"]
    if params.get("script_source") not in (None, "chat"):
        raise HTTPException(400, "script_source must be 'chat' or omitted")
    for k, n in (("topic_title", 150), ("topic_angle", 300)):
        if k in params and (not isinstance(params[k], str) or len(params[k]) > n):
            raise HTTPException(400, f"{k} must be text of at most {n} characters")
    if "shorts" in body:
        if not isinstance(body["shorts"], int) or isinstance(body["shorts"], bool) or not 1 <= body["shorts"] <= 5:
            raise HTTPException(400, "shorts must be a whole number from 1 to 5")
        params["shorts"] = body["shorts"]
    if body.get("llm_provider"):
        from ..providers.llm import chain_with_preference

        try:
            params["llm_chain"] = chain_with_preference(body["llm_provider"])
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
    from ..config import default_visuals
    from ..episode import QUICK

    if not params.get("channel") and params.get("episode_format", get_settings().episode_format) == QUICK:
        if body.get("visuals") == "ai_video":
            raise HTTPException(400, "Quick Explainer uses local visuals")
        params["visuals"] = "motion_graphics"
    visuals = body.get("visuals") or params.get("visuals") or default_visuals()  # CREATOR_OS_DEFAULT_VISUALS when the run doesn't choose
    if visuals not in ("motion_graphics", "ai_video"):
        raise HTTPException(400, "visuals must be 'motion_graphics' or 'ai_video'")
    if body.get("visuals") == "motion_graphics" and default_visuals() == "ai_video":
        params["visuals"] = "motion_graphics"  # an explicit choice beats the default
    est = costs.estimate_video_cost(900, n_shorts=params.get("shorts", 2))
    if visuals == "ai_video":  # opt-in only; the default run never touches the GPU code
        from ..agents.ai_video import rough_clip_count
        from ..providers import video_gen

        profile = body.get("video_profile") or None
        try:
            video_gen.get_profile(profile)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        start_from = body.get("video_start_from") or None
        if start_from not in (None, "auto", "keyframe", "text"):
            raise HTTPException(400, "video_start_from must be 'auto', 'keyframe' or 'text'")
        max_clips = body.get("max_ai_clips")
        if max_clips not in (None, ""):
            try:
                max_clips = int(max_clips)
            except (TypeError, ValueError):
                max_clips = -1
            if not 0 <= max_clips <= 500:
                raise HTTPException(400, "max_ai_clips must be a whole number from 0 (no limit) to 500")
            params["max_ai_clips"] = max_clips
        params["visuals"] = "ai_video"
        if profile:
            params["video_profile"] = profile
        if start_from:
            params["video_start_from"] = start_from
        n = rough_clip_count(900, params.get("shorts", 2), profile, params.get("max_ai_clips"))
        est["ai_video"] = {**costs.estimate_ai_video_cost(n, profile), "provider": video_gen.describe(),
                           "clips_without_limit": rough_clip_count(900, params.get("shorts", 2), profile, limited=False)}
    return {"run_id": worker.enqueue(params), "estimate": est}


def _awaiting_script_state(run_id: str) -> dict:
    from ..orchestrator.graph import run_state

    with session() as s:
        r = s.get(Run, run_id)
        if not r:
            raise HTTPException(404)
        if r.status != "awaiting_script":
            raise HTTPException(409, f"Run is not waiting for a script (status: {r.status}).")
    return run_state(run_id)["values"]


@app.get("/api/runs/{run_id}/script-brief")
def script_brief(run_id: str):
    """Verified facts, rules and format for a chat-written script (Claude Desktop via MCP)."""
    from ..agents.content import chat_script_brief

    v = _awaiting_script_state(run_id)
    feedback = v["quality"].get("issues", []) if v.get("quality") else []
    from ..episode import episode_format

    return {"run_id": run_id, **chat_script_brief(v["fact_check"]["verified_path"], feedback, v.get("quality_attempts", 0),
                                                  episode_format(v.get("params")))}


@app.post("/api/runs/{run_id}/script")
def submit_script(run_id: str, body: dict = Body(...)):
    """Accept a chat-written script, check it, and queue the run to continue."""
    from ..agents.common import load_json
    from ..agents.content import check_chat_script
    from ..orchestrator.graph import submit_chat_script

    v = _awaiting_script_state(run_id)
    script = body.get("script")
    from ..episode import episode_format

    errors = check_chat_script(script, load_json(v["fact_check"]["verified_path"]), episode_format(v.get("params")))
    if errors:
        return JSONResponse({"detail": "Script needs changes before it can be produced.", "errors": errors}, status_code=422)
    submit_chat_script(run_id, script, v.get("quality_attempts", 0))
    return {"run_id": run_id, "status": "queued"}


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    from ..orchestrator.graph import run_state

    with session() as s:
        r = s.get(Run, run_id)
        if not r:
            raise HTTPException(404)
        agents = [{"id": a.id, "agent": a.agent, "status": a.status, "attempt": a.attempt, "duration_s": a.duration_s, "error": a.error,
                   "started_at": a.started_at, "output": a.output, "provider_calls": a.provider_calls}
                  for a in s.query(AgentRun).filter_by(run_id=run_id).order_by(AgentRun.started_at)]
        out = _run_dict(r)
    try:
        st = run_state(run_id)
        out["next"] = st["next"]
        out["state"] = {k: v for k, v in st["values"].items() if k in ("topic", "quality", "estimate", "fact_check", "videos", "publish", "approval", "ai_clips")}
    except Exception:
        out["next"] = []
    out["agents"] = agents
    from ..providers.assistant import list_tasks

    out["pending_llm_tasks"] = [{k: t[k] for k in ("task_id", "agent", "purpose", "needs_web_search", "reply_format")}
                                for t in list_tasks("pending", run_id=run_id)]
    return out


def _set_control(run_id: str, control: str):
    cancel_jobs = False
    with session() as s:
        r = s.get(Run, run_id)
        if not r:
            raise HTTPException(404)
        if control == "cancel" and r.status in ("queued", "paused", "failed", "awaiting_approval", "awaiting_script", "awaiting_gpu"):
            r.status = "cancelled"
            cancel_jobs = True
        elif control == "pause" and r.status in ("queued", "awaiting_gpu"):
            r.status = "paused"  # GPU jobs already running finish; on resume they are collected, not resubmitted
        else:
            r.control = control
        out = _run_dict(r)
    if cancel_jobs:
        from ..orchestrator.graph import cancel_gpu_jobs

        cancel_gpu_jobs(run_id)  # stops clips still on the GPU; best effort, never raises
    return out


@app.post("/api/runs/{run_id}/pause")
def pause(run_id: str):
    return _set_control(run_id, "pause")


@app.post("/api/runs/{run_id}/cancel")
def cancel(run_id: str):
    return _set_control(run_id, "cancel")


@app.post("/api/runs/{run_id}/resume")
def resume(run_id: str):
    with session() as s:
        r = s.get(Run, run_id)
        if not r or r.status not in ("paused", "failed"):
            raise HTTPException(400, "Only paused or failed runs can be resumed")
        r.status, r.control, r.params = "queued", "", {**r.params, "_resume": True}
    return {"run_id": run_id, "status": "queued"}


@app.post("/api/runs/{run_id}/approve")
def approve(run_id: str, body: dict = Body(default={})):
    """Owner approval for upload. Runs synchronously in a background thread."""
    from ..orchestrator.graph import start_async
    from ..youtube.client import is_connected

    if not is_connected():
        raise HTTPException(400, "Connect YouTube first (Settings).")
    with session() as s:
        r = s.get(Run, run_id)
        if r and "studio_route" in (r.params or {}):
            raise HTTPException(409, "Review and approve each video in the portal.")
        if not r or r.status != "awaiting_approval":
            raise HTTPException(400, "Run is not awaiting approval")
        creator = r.params.get("episode_format") == "creator"
        available = [v.id for v in s.query(Video).filter_by(run_id=run_id)]
    from ..release import validate_schedule
    ids = body.get("video_ids") or available
    privacy = body.get("privacy", "private")
    try:
        validate_schedule(run_id, ids, body.get("schedule"), shared=body.get("publish_at"), privacy=privacy, creator=creator)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from exc
    decision = {"approved": True, "privacy": privacy, "publish_at": body.get("publish_at"),
                "video_ids": body.get("video_ids"), "schedule": body.get("schedule") or {}}
    start_async(run_id, resume=decision)
    return {"run_id": run_id, "status": "publishing", "decision": decision}


@app.put("/api/videos/{vid}/metadata")
def edit_video_metadata(vid: str, body: dict = Body(...)):
    """Owner edits before approval: title, summary (first paragraph of the description), tags and,
    for the long video, which thumbnail variant to upload. Chapters, sources and the AI disclosure
    are kept verbatim, and Compliance is re-run on the result."""
    from ..agents.common import run_dir
    from ..agents.distribution import SENSATIONAL, ComplianceAgent, _fit_tags
    from ..orchestrator.graph import run_state

    with session() as s:
        v = s.get(Video, vid)
        if not v:
            raise HTTPException(404)
        r = s.get(Run, v.run_id)
        if (r and r.status != "awaiting_approval") or v.approved:
            raise HTTPException(409, "Metadata can only be edited while the run is awaiting approval.")
        meta, kind, run_id, thumb = dict(v.metadata_), v.kind, v.run_id, v.thumbnail_path
    old_title, errors = meta.get("title", ""), []
    bad_chars = lambda t: "<" in t or ">" in t  # noqa: E731  (YouTube rejects angle brackets)

    if "title" in body:
        title = " ".join(str(body["title"] or "").split())
        if kind == "short" and "#shorts" not in title.lower():
            title = f"{title} #Shorts"
        if not title or len(title) > 100:
            errors.append(f"title must be 1-100 characters (has {len(title)})")
        elif bad_chars(title):
            errors.append("title must not contain < or >")
        elif SENSATIONAL.search(title):
            errors.append(f"title uses sensational wording that Compliance blocks: '{SENSATIONAL.search(title).group(0)}'")
        meta["title"] = title
    if "summary" in body:
        summary = str(body["summary"] or "").strip()
        rest = meta.get("description", "")
        rest = rest[rest.index("\n\n"):] if "\n\n" in rest else ""
        if not summary or len(summary) > 1500 or bad_chars(summary):
            errors.append("summary must be 1-1500 characters without < or >")
        meta["description"] = summary + rest
    if "tags" in body:
        tags = body["tags"]
        if not isinstance(tags, list) or not all(isinstance(t, str) and not bad_chars(t) for t in tags):
            errors.append("tags must be a list of strings without < or >")
        else:
            meta["tags"] = _fit_tags(tags)
    if "thumbnail" in body:
        name = Path(str(body["thumbnail"])).name
        candidate = run_dir(run_id) / "thumbnails" / name
        if kind != "long":
            errors.append("only the long video has a custom thumbnail")
        elif not candidate.is_file():
            errors.append(f"unknown thumbnail '{name}'; choose one of {sorted(p.name for p in (run_dir(run_id) / 'thumbnails').glob('*.jpg'))}")
        else:
            thumb = str(candidate)
    if errors:
        return JSONResponse({"detail": "Metadata not changed.", "errors": errors}, status_code=422)

    with session() as s:
        v = s.get(Video, vid)
        v.metadata_, v.thumbnail_path = meta, thumb
        if kind == "long" and meta["title"] != old_title:  # keep "From our full video: ..." in the Shorts current
            for sh in s.query(Video).filter_by(parent_id=vid):
                m = dict(sh.metadata_)
                m["description"] = m.get("description", "").replace(f"From our full video: {old_title}", f"From our full video: {meta['title']}")
                sh.metadata_ = m
    verified = run_state(run_id)["values"]["fact_check"]["verified_path"]
    report = ComplianceAgent().run({"video_id": vid, "verified_path": verified, "metadata": meta}, run_id)
    return {"video_id": vid, "metadata": meta, "thumbnail": Path(thumb).name if thumb else None, "compliance": report.model_dump()}


@app.post("/api/runs/{run_id}/refresh-seo")
def refresh_seo(run_id: str):
    """Re-package a finished run with the current SEO rules (title, description, hashtags, tags, thumbnail text and
    thumbnails, Shorts titles) while it waits for approval, then re-run Compliance on every video."""
    from ..agents.distribution import ComplianceAgent, SEOAgent
    from ..orchestrator.graph import run_state

    with session() as s:
        r = s.get(Run, run_id)
        if not r:
            raise HTTPException(404)
        if r.status != "awaiting_approval" or any(v.approved for v in s.query(Video).filter_by(run_id=run_id)):
            raise HTTPException(409, "Only a run waiting for approval, with no approved video, can be re-packaged.")
    st = run_state(run_id)["values"]
    ai = st.get("ai_clips") or {}
    out = SEOAgent().run({"script_path": st["script"]["script_path"], "chapters": st["edit"]["chapters"], "duration_s": st["edit"]["duration_s"],
                          "shorts": st["shorts"]["shorts"], "ai_visuals": bool(ai.get("enabled") and ai.get("used")),
                          "storyboard_path": st["storyboard"]["storyboard_path"]}, run_id)
    ids = st["videos"]
    pairs = [(ids["long"], out.long), *zip(ids["shorts"], out.shorts)]
    with session() as s:
        for vid, meta in pairs:
            s.get(Video, vid).metadata_ = meta
    verified = st["fact_check"]["verified_path"]
    results = {}
    for vid, meta in pairs:
        rep = ComplianceAgent().run({"video_id": vid, "verified_path": verified, "metadata": meta}, run_id)
        results[vid] = {"title": meta["title"], "compliance_passed": rep.passed}
    return {"run_id": run_id, "videos": results, "thumbnail_text": out.long.get("thumbnail_text"), "hashtags": out.long.get("hashtags")}


@app.post("/api/runs/{run_id}/reject")
def reject(run_id: str):
    from ..orchestrator.graph import execute

    return execute(run_id, resume={"approved": False})


# ------------------------------------------------------------------ catalogue
@app.get("/api/agents")
def agents():
    return AGENTS


@app.get("/api/agent-runs")
def agent_runs(limit: int = 100, agent: str | None = None):
    with session() as s:
        q = s.query(AgentRun).order_by(AgentRun.started_at.desc())
        if agent:
            q = q.filter_by(agent=agent)
        return [{"id": a.id, "run_id": a.run_id, "agent": a.agent, "status": a.status, "attempt": a.attempt, "duration_s": a.duration_s,
                 "error": a.error, "started_at": a.started_at} for a in q.limit(limit)]


@app.get("/api/topics")
def topics():
    from ..agents.content import WEIGHTS
    from ..providers.research import load_seed_packs

    with session() as s:
        rows = {t.slug: {"id": t.id, "status": t.status, "score": t.score, "run_id": t.run_id} for t in s.query(Topic)}
    return {"weights": WEIGHTS, "candidates": [{"slug": p["slug"], "title": p["title"], "category": p.get("category"), "format": p.get("format"),
                                                "angle": p.get("angle"), "signals": p.get("signals"), **rows.get(p["slug"], {"status": "candidate"})}
                                               for p in load_seed_packs()]}


@app.get("/api/videos")
def videos():
    with session() as s:
        return [_video_dict(v) for v in s.query(Video).order_by(Video.created_at.desc())]


@app.get("/api/runs/{run_id}/script")
def script(run_id: str):
    from ..agents.common import run_dir, load_json

    p = run_dir(run_id) / "script" / "script.json"
    if not p.exists():
        raise HTTPException(404)
    data = load_json(p)
    v = run_dir(run_id) / "research" / "verified.json"
    data["fact_check"] = load_json(v).get("fact_check") if v.exists() else None
    return data


def _file(path: str | None, media_type: str | None = None):
    if not path or not Path(path).exists():
        raise HTTPException(404)
    return FileResponse(path, media_type=media_type)


@app.get("/media/videos/{vid}/file")
def video_file(vid: str):
    with session() as s:
        v = s.get(Video, vid)
        return _file(v.path if v else None, "video/mp4")


@app.get("/media/videos/{vid}/thumbnail")
def video_thumb(vid: str):
    with session() as s:
        v = s.get(Video, vid)
        return _file(v.thumbnail_path if v else None, "image/jpeg")


@app.get("/media/videos/{vid}/captions")
def video_caps(vid: str):
    with session() as s:
        v = s.get(Video, vid)
        return _file(v.captions_path if v else None, "text/plain")


@app.get("/media/videos/{vid}/captions.vtt")
def video_vtt(vid: str):
    """WebVTT for the dashboard's <track> (browsers don't read SRT)."""
    from fastapi.responses import PlainTextResponse

    with session() as s:
        v = s.get(Video, vid)
        p = v.captions_path if v else None
    if not p or not Path(p).exists():
        raise HTTPException(404)
    srt = Path(p).read_text(encoding="utf-8")
    vtt = "WEBVTT\n\n" + "\n".join(line.replace(",", ".") if "-->" in line else line for line in srt.splitlines())
    return PlainTextResponse(vtt, media_type="text/vtt")


@app.get("/api/costs")
def cost_summary(days: int = 30):
    return costs.summary(days)


@app.get("/api/compliance")
def compliance():
    with session() as s:
        return [{"id": c.id, "run_id": c.run_id, "video_id": c.video_id, "passed": c.passed, "checks": c.checks, "created_at": c.created_at}
                for c in s.execute(select(ComplianceReport).order_by(ComplianceReport.created_at.desc()).limit(100)).scalars()]


@app.get("/api/growth")
def growth_report():
    """Local snapshots only. Refresh with creator-os analytics."""
    from ..agents.distribution import GrowthIn, GrowthOptimizationAgent

    return GrowthOptimizationAgent().execute(GrowthIn(), "dashboard").model_dump()


@app.get("/api/publications")
def publications():
    with session() as s:
        rows = s.query(Publication, Video).outerjoin(Video, Video.id == Publication.video_id).order_by(Publication.updated_at.desc())
        return [{"id": p.id, "video_id": p.video_id, "youtube_video_id": p.youtube_video_id, "privacy": p.privacy, "publish_at": p.publish_at,
                 "status": p.status, "attempts": p.attempts, "error": p.error, "updated_at": p.updated_at,
                 "title": (v.metadata_ or {}).get("title") if v else None, "kind": v.kind if v else None, "run_id": v.run_id if v else None}
                for p, v in rows]


# ------------------------------------------------------------------ settings
@app.get("/api/settings")
def get_settings_view():
    st = get_settings()
    try:
        stored = secrets_store.names()
    except Exception:
        stored = []
    return {"llm_chain": st.llm_chain, "tts_chain": st.tts_chain, "image_chain": st.image_chain, "allow_paid_calls": st.allow_paid_calls,
            "daily_budget_usd": st.daily_budget_usd, "monthly_budget_usd": st.monthly_budget_usd, "calibration_uploads": st.calibration_uploads,
            "calibration_privacy": st.calibration_privacy, "public_publishing_enabled": st.public_publishing_enabled,
            "secrets_configured": sorted(n for n in stored if n in ALLOWED_SECRETS),
            "env_secrets": {"elevenlabs_api_key": bool(st.elevenlabs_api_key.get_secret_value()), "gemini_api_key": bool(st.gemini_api_key.get_secret_value()), "openrouter_api_key": bool(st.openrouter_api_key.get_secret_value())},
            "encryption_ready": bool(st.encryption_key.get_secret_value()),
            "video_gen": _video_gen_settings(st),
            "note": "Budgets and paid-call permission are set in the server environment so that the dashboard cannot raise them silently."}


def _video_gen_settings(st) -> dict:
    from ..providers import video_gen

    d = video_gen.describe()
    d["env_secrets"] = {"runpod_api_key": bool(st.runpod_api_key.get_secret_value()),
                        "video_worker_token": bool(st.video_worker_token.get_secret_value())}
    return d


@app.put("/api/secrets/{name}")
def put_secret(name: str, body: dict = Body(...)):
    if name not in ALLOWED_SECRETS:
        raise HTTPException(400, "Unknown secret")
    value = (body.get("value") or "").strip()
    if not value:
        secrets_store.delete(name)
        return {"name": name, "configured": False}
    secrets_store.put(name, value)
    return {"name": name, "configured": True}  # the value is never returned


def _video_gen_providers() -> list[dict]:
    from ..providers import video_gen

    d = video_gen.describe()
    return [{"name": "ai_video", "provider": d["provider"], "available": d["configured"], "opt_in": True}]


@app.get("/api/video-gen")
def video_gen_status():
    """Optional AI video: provider, whether it is set up, profiles and limits. Never returns a key."""
    from ..providers import video_gen

    return {**video_gen.describe(), "spent_this_month_usd": round(costs.gpu_spent_this_month(), 2)}


@app.post("/api/video-gen/test")
def video_gen_test():
    """Checks the configured provider is reachable (a health call; it starts no machine and runs no job)."""
    from ..providers import video_gen

    try:
        p = video_gen.get_provider(profile=get_settings().video_gen_default_profile)
        ok, why = p.configured()
        if not ok:
            return {"ok": False, "detail": why}
        h = p.health()
        result = {"ok": bool(h.get("ok")), "detail": h.get("detail", "")}
        # Profiles on their own endpoint (e.g. "high" on an 80 GB card) are checked too.
        extra = sorted({pr["endpoint_id"] for pr in video_gen.profiles().values() if pr.get("endpoint_id")} - {getattr(p, "endpoint", "")})
        for ep in extra:
            try:
                eh = video_gen.get_provider(endpoint=ep).health()
                result["detail"] += f" · endpoint {ep}: {eh.get('detail', 'ok')}"
            except video_gen.VideoGenError as e:
                result.update(ok=False, detail=result["detail"] + f" · endpoint {ep}: {e}")
        return result
    except video_gen.ComputeUnavailable as e:
        return {"ok": False, "detail": str(e)}
    except Exception as e:  # noqa: BLE001 - report, never 500
        return {"ok": False, "detail": f"{type(e).__name__}: {str(e)[:200]}"}


@app.get("/api/schedule")
def schedule():
    return get_schedule()


@app.put("/api/schedule")
def put_schedule(body: dict = Body(...)):
    from apscheduler.triggers.cron import CronTrigger

    for name, job in body.get("jobs", {}).items():
        try:
            CronTrigger.from_crontab(job["cron"])
        except Exception as e:
            raise HTTPException(400, f"Invalid cron for {name}: {e}")
    return set_schedule(body)


# ------------------------------------------------------------------ YouTube
@app.get("/api/youtube/status")
def yt_status():
    from ..youtube import client

    if not client.is_connected():
        return {"connected": False, "client_secrets_present": get_settings().youtube_client_secrets_file.exists()}
    try:
        return {"connected": True, "channel": client.channel_info()}
    except Exception as e:
        return {"connected": True, "error": str(e)}


@app.post("/api/youtube/connect")
def yt_connect():
    from ..youtube import client

    try:
        url, _ = client.authorization_url()
    except client.NotConnected as e:
        raise HTTPException(400, str(e))
    return {"authorization_url": url}


@app.get("/api/youtube/oauth/callback")
def yt_callback(request: Request):
    from ..youtube import client

    # Rebuild the URL from the configured redirect URI so it also works behind an HTTPS reverse proxy.
    try:
        client.finish_authorization(f"{get_settings().youtube_redirect_uri}?{request.url.query}")
    except Exception as e:
        return RedirectResponse(f"/#/settings?youtube_error={type(e).__name__}")
    return RedirectResponse("/#/settings?youtube=connected")


@app.post("/api/youtube/disconnect")
def yt_disconnect():
    from ..youtube import client

    client.disconnect()
    return {"connected": False}


# ------------------------------------------------------------------ Gemini (Google sign-in)
@app.get("/api/gemini/status")
def gemini_status():
    from ..providers import gemini_oauth
    from ..providers.llm import GeminiProvider

    return {**gemini_oauth.status(), "active_auth": GeminiProvider().auth_mode()}


@app.post("/api/gemini/connect")
def gemini_connect():
    from ..providers import gemini_oauth

    try:
        return {"authorization_url": gemini_oauth.authorization_url()}
    except gemini_oauth.NotConnected as e:
        raise HTTPException(400, str(e))


@app.get("/api/gemini/oauth/callback")
def gemini_callback(request: Request):
    from ..providers import gemini_oauth

    try:
        gemini_oauth.finish_authorization(f"{get_settings().gemini_redirect}?{request.url.query}")
    except Exception as e:
        return RedirectResponse(f"/#/settings?gemini_error={type(e).__name__}")
    return RedirectResponse("/#/settings?gemini=connected")


@app.post("/api/gemini/disconnect")
def gemini_disconnect():
    from ..providers import gemini_oauth

    gemini_oauth.disconnect()
    return {"connected": False}


@app.post("/api/gemini/test")
def gemini_test():
    """One tiny generateContent call with whichever Gemini auth is active."""
    from ..providers.llm import GeminiProvider

    p = GeminiProvider()
    mode = p.auth_mode()
    if not mode:
        raise HTTPException(400, "Gemini is not set up: connect with Google or add an API key.")
    try:
        res = p.generate("Reply with the single word OK.")
    except Exception as e:
        return {"ok": False, "auth": mode, "error": str(e)[:500]}
    return {"ok": True, "auth": mode, "model": res.model, "reply": res.text.strip()[:80]}


# ------------------------------------------------------------------ LLM providers and chat-assistant tasks
@app.get("/api/llm/providers")
def llm_providers():
    """Each provider in CREATOR_OS_LLM_CHAIN, whether it's usable now and how it bills."""
    from ..providers.assistant import presence
    from ..providers.llm import SUBSCRIPTION_PROVIDERS

    st = get_settings()
    chain = LLMChain()
    out = []
    for p in chain.providers:
        row = {"name": p.name, "available": p.available(), "web_search": p.supports_grounding,
               "billing": "your plan" if p.name in SUBSCRIPTION_PROVIDERS and (st.subscription_only or p.name == "assistant") else
                          "none (offline)" if p.name == "offline" else "API key / cloud account"}
        if hasattr(p, "command"):
            row["command"] = p.command()
        if p.name == "assistant":
            row["presence"] = presence()
        out.append(row)
    return {"chain": st.llm_chain, "providers": out, "active": {"text": chain.active(), "web_search": chain.active(grounded=True)},
            "subscription_only": st.subscription_only}


@app.post("/api/llm/test")
def llm_test(body: dict = Body(default={})):
    """One tiny call through a named provider (claude_code, codex, gemini, ...)."""
    from ..providers.llm import PROVIDERS

    name = body.get("provider", "")
    if name not in PROVIDERS or name in ("offline", "assistant"):
        raise HTTPException(400, f"provider must be one of {sorted(set(PROVIDERS) - {'offline', 'assistant'})}")
    p = PROVIDERS[name]()
    if not p.available():
        return {"ok": False, "provider": name, "error": "not set up (CLI not installed, or no key/sign-in)"}
    try:
        res = p.generate("Reply with the single word OK.")
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "provider": name, "error": str(e)[:500]}
    return {"ok": True, "provider": name, "model": res.model, "reply": res.text.strip()[:80]}


@app.get("/api/llm-tasks")
def llm_tasks(status: str = "pending", run_id: str | None = None, limit: int = 20):
    from ..providers.assistant import list_tasks

    return {"tasks": list_tasks(status or None, run_id, max(1, min(limit, 100)))}


@app.post("/api/llm-tasks/{task_id}/answer")
def llm_task_answer(task_id: str, request: Request, body: dict = Body(...)):
    import json as _json

    from ..providers import assistant

    ans = body.get("answer")
    text = ans if isinstance(ans, str) else _json.dumps(ans, ensure_ascii=False) if ans is not None else ""
    try:
        return assistant.answer_task(task_id, text, request.headers.get("x-creator-os-client", "api"))
    except KeyError:
        raise HTTPException(404, "No such task")
    except assistant.TaskStateError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.post("/api/llm-tasks/{task_id}/decline")
def llm_task_decline(task_id: str, request: Request, body: dict = Body(default={})):
    from ..providers import assistant

    try:
        return assistant.decline_task(task_id, str(body.get("reason") or "declined"), request.headers.get("x-creator-os-client", "api"))
    except KeyError:
        raise HTTPException(404, "No such task")
    except assistant.TaskStateError as e:
        raise HTTPException(409, str(e))


# ------------------------------------------------------------------ dashboard
_dist = Path(__file__).resolve().parents[3] / "dashboard" / "dist"
if _dist.exists():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="dashboard")
