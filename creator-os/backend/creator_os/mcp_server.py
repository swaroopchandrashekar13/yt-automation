"""MCP server: AI Creator OS as tools for the chat assistant you're signed in to.

Claude Desktop, Claude Code (VS Code or terminal) and the OpenAI Codex CLI / IDE
extension signed in with ChatGPT start this process (stdio). The model in the chat,
running on your own Claude or ChatGPT plan, does the language work:

* writes the script from the verified facts (start_video -> get_script_brief -> submit_script);
* answers any other language-model step the pipeline hands it, such as live research
  with web search, fact-checking verdicts and YouTube titles/tags
  (get_pending_llm_tasks -> answer_llm_task), when `assistant` is in CREATOR_OS_LLM_CHAIN.

Everything else (voice, rendering, QA, compliance) runs in the normal AI Creator OS
server, which must be running. This process is only a client of that server's API,
authenticated with the owner token from backend/.env.

Uploading and approving are deliberately NOT exposed: they happen only in the
dashboard, after the owner has watched the video.

Run: python -m creator_os.mcp_server   (from backend/, or with PYTHONPATH=backend)"""
from __future__ import annotations

import os
import time
from pathlib import Path

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

BACKEND = Path(__file__).resolve().parents[1]
MAX_WAIT_S = 45  # keep each tool call well under client timeouts
CLIENT = os.environ.get("CREATOR_OS_MCP_CLIENT", "mcp")  # shown in the dashboard as who answered

INSTRUCTIONS = """AI Creator OS makes YouTube explainer videos (one long video + Shorts) on this computer. You do the writing and
thinking on the user's own plan; the local server does research bookkeeping, voice, rendering, QA and compliance.

Making a video:
1. get_system_status to see what's connected and follow its recommendations. list_topics shows curated topics; any other
   topic works too (start_video with topic_title, researched live with web search). test_llm_provider checks a sign-in.
   start_video(llm_provider=...) picks which provider goes first for a run; the rest of the chain stays as fallback.
2. start_video(...) creates a run. It returns either the script brief (status awaiting_script) or pending
   LLM tasks (for example research or fact-checking a new topic).
3. LLM tasks: when get_run_status or start_video shows pending_llm_tasks, call get_pending_llm_tasks, do exactly what each
   task's instructions and prompt ask (use your web search when needs_web_search is true, and cite only real URLs you found),
   then answer_llm_task(task_id, answer). If reply_format is json, send only the JSON. If you can't do a task
   (for example no web search), call decline_llm_task so the pipeline falls back instead of waiting.
4. Script: write it from ONLY the verified facts in the brief, following its rules and script_format, then submit_script.
   If it returns errors, fix them and submit again.
5. Production takes several minutes. Follow it with get_run_status(run_id, wait_seconds=45), answering any LLM tasks
   that appear. If the quality review sends the script back, the status becomes awaiting_script again:
   call get_script_brief, address feedback_from_quality_review, and resubmit.
6. When the status is awaiting_approval, show the user get_video_package(run_id) and tell them to watch and approve the
   video in the dashboard. You cannot approve or upload."""

server = MCPServer(name="ai-creator-os", title="AI Creator OS", instructions=INSTRUCTIONS, version="0.3.0")


# ----------------------------------------------------------------------------- HTTP client
def _base_url() -> str:
    from creator_os.config import get_settings

    return get_settings().mcp_api_url.rstrip("/")


def _api() -> httpx.Client:
    from creator_os.config import get_settings

    token = get_settings().owner_token.get_secret_value()
    headers = {"X-Creator-OS-Client": CLIENT, **({"Authorization": f"Bearer {token}"} if token else {})}
    return httpx.Client(base_url=_base_url(), headers=headers, timeout=30)


RETRY_DELAYS = (0.5, 1.5, 3.0)  # a server that is restarting gets a few seconds before the tool gives up


class ServerUnreachable(ToolError):
    pass


def _call(method: str, path: str, **kw) -> dict | list:
    """One API call. A refused connection is retried for any method (the request never reached the server);
    timeouts and 502/503/504 are retried only for reads, so a write is never sent twice."""
    safe = method == "GET"
    for attempt in range(len(RETRY_DELAYS) + 1):
        last = attempt == len(RETRY_DELAYS)
        c = _api()
        try:
            r = c.request(method, path, **kw)
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            if last:
                raise ServerUnreachable(f"The AI Creator OS server is not reachable at {_base_url()} ({type(e).__name__}). Start it "
                                        "first: in backend/, activate the venv and run `uvicorn creator_os.api.main:app --port 8000`. "
                                        "If it runs elsewhere, set CREATOR_OS_MCP_API_URL.") from e
            time.sleep(RETRY_DELAYS[attempt])
            continue
        except httpx.TransportError as e:
            if safe and not last:
                time.sleep(RETRY_DELAYS[attempt])
                continue
            raise ToolError(f"The server did not answer {method} {path} ({type(e).__name__}). "
                            + ("Try again." if safe else "Check get_run_status before repeating it.")) from e
        finally:
            c.close()
        if safe and r.status_code in (502, 503, 504) and not last:
            time.sleep(RETRY_DELAYS[attempt])
            continue
        break
    if r.status_code == 401:
        raise ToolError("The server rejected the owner token. Check CREATOR_OS_OWNER_TOKEN in backend/.env matches the running server.")
    if r.status_code >= 400:
        try:
            body = r.json()
        except ValueError:
            body = {"detail": r.text[:300]}
        detail = body.get("detail", "") if isinstance(body, dict) else str(body)
        if not isinstance(detail, str):
            detail = str(detail)
        if r.status_code == 404:
            detail = (detail if detail and detail != "Not Found" else f"Nothing found at {path}.") + \
                " Check the id: list_runs shows recent runs and get_pending_llm_tasks shows waiting tasks."
        if isinstance(body, dict) and body.get("errors"):
            detail += " Fix these and call submit_script again:\n- " + "\n- ".join(body["errors"])
        raise ToolError(f"HTTP {r.status_code}: {detail}")
    return r.json()


NEXT_STEP = {
    "queued": "Waiting for the worker. Call get_run_status(run_id, wait_seconds=45).",
    "running": "Production is running. Call get_run_status(run_id, wait_seconds=45) to follow it.",
    "awaiting_script": "Call get_script_brief(run_id), write the script from the verified facts, then submit_script.",
    "awaiting_gpu": "AI video clips are being made on the rented GPU (this can take a while). Call get_run_status(run_id, "
                    "wait_seconds=45) to follow it; scenes whose clip fails use motion graphics.",
    "awaiting_approval": "Finished. Show the user get_video_package(run_id) and ask them to watch and approve the video and Shorts in the "
                         "dashboard (Review and publish page). Uploading happens only there.",
    "completed": "Run is complete.",
    "failed": "The run failed; see 'error'. resume_run(run_id) retries from the last completed step, or start a new run.",
    "paused": "The run is paused; resume_run(run_id) continues it.",
    "cancelled": "The run was cancelled.",
}
TASKS_WAITING = ("A pipeline step is waiting for you: call get_pending_llm_tasks(run_id), do each task, and answer it with "
                 "answer_llm_task (or decline_llm_task if you can't).")


def _summary(run: dict) -> dict:
    state = run.get("state") or {}
    tasks = run.get("pending_llm_tasks") or []
    out = {"run_id": run["id"], "status": run["status"], "current_step": run.get("current_step"), "error": run.get("error"),
           "topic": (state.get("topic") or {}).get("title"), "next_step": TASKS_WAITING if tasks else NEXT_STEP.get(run["status"], ""),
           "dashboard": f"{_base_url()}/#/"}
    if tasks:
        out["pending_llm_tasks"] = tasks
    if state.get("fact_check"):
        out["fact_check"] = {k: state["fact_check"].get(k) for k in ("method", "verified") if k in state["fact_check"]}
    if state.get("quality"):
        out["quality_review"] = {"passed": state["quality"].get("passed"), "issues": state["quality"].get("issues"),
                                 "metrics": state["quality"].get("metrics")}
    ai = state.get("ai_clips") or {}
    if ai.get("total"):
        out["ai_video"] = {k: ai.get(k) for k in ("used", "total", "fallbacks", "usd", "notes") if k in ai}
    if state.get("videos"):
        out["videos"] = state["videos"]
        out["dashboard"] = f"{_base_url()}/#/publishing"
    return out


def _settled(run: dict) -> bool:
    return run["status"] not in ("queued", "running", "awaiting_gpu") or bool(run.get("pending_llm_tasks"))


def _wait(run_id: str, seconds: float, until=_settled) -> dict:
    deadline = time.monotonic() + max(0.0, min(seconds, MAX_WAIT_S))
    while True:
        run = _call("GET", f"/api/runs/{run_id}")
        if until(run) or time.monotonic() >= deadline:
            return run
        time.sleep(2)


# ----------------------------------------------------------------------------- tools: overview
RO = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)


@server.tool(annotations=RO)
def get_system_status() -> dict:
    """What is set up right now: whether the server is running, which language-model provider would do plain writing and
    which would do web research (with the fallback order), whether YouTube is connected, the run queue, LLM tasks waiting for
    you, and recommendations for what to fix or how to start. Never fails: if the server is down it says how to start it."""
    try:
        ov = _call("GET", "/api/overview")
        prov = _call("GET", "/api/llm/providers")
    except ServerUnreachable as e:
        return {"server_reachable": False, "problem": str(e),
                "recommendations": ["Start the AI Creator OS server, then call get_system_status again."]}
    providers = [{k: p.get(k) for k in ("name", "available", "web_search", "billing")} for p in prov["providers"]]
    active = prov["active"]
    pending = (ov.get("assistant") or {}).get("pending_tasks", 0)
    rec = []
    if pending:
        rec.append(f"{pending} LLM task(s) are waiting for you: call get_pending_llm_tasks.")
    if not active.get("text"):
        rec.append("No language-model provider is usable, so the pipeline writes with its offline templates. Sign in to Claude Code "
                   "(`claude`) or Codex (`codex login`), or keep this chat connected with 'assistant' in CREATOR_OS_LLM_CHAIN.")
    if not active.get("web_search"):
        rec.append("No provider can search the web, so only curated topics (list_topics) can be researched. New topics "
                   "(topic_title) need Claude Code, Codex, Gemini or this chat ('assistant' in the chain).")
    elif active.get("web_search") == "assistant":
        rec.append("Web research for new topics will come to you as LLM tasks: keep answering get_pending_llm_tasks.")
    if not ov.get("youtube_connected"):
        rec.append("YouTube is not connected. Videos can still be made; connect it in the dashboard before approving uploads.")
    usable = [p["name"] for p in providers if p["available"]]
    return {"server_reachable": True, "llm_providers": providers, "llm_active": active,
            "fallback_order": usable, "can_research_new_topics": bool(active.get("web_search")),
            "youtube_connected": ov.get("youtube_connected"), "run_counts": ov.get("run_counts"),
            "current_run": ov.get("current_run"), "pending_llm_tasks": pending,
            "recommendations": rec or ["Ready. start_video(topic_title=...) or start_video(topic_slug=...) to begin."],
            "dashboard": f"{_base_url()}/#/"}


@server.tool(annotations=RO)
def list_topics(include_produced: bool = True, category: str = "", limit: int = 50) -> dict:
    """Curated video topics (each has a verified research pack), with category, angle and whether it was already produced.
    Filter with include_produced=false and/or category (case-insensitive substring). Any other topic can be started with
    start_video(topic_title=...)."""
    data = _call("GET", "/api/topics")
    rows = [{"slug": t["slug"], "title": t["title"], "category": t.get("category"), "angle": t.get("angle"), "status": t.get("status")}
            for t in data["candidates"]]
    if not include_produced:
        rows = [t for t in rows if t["status"] != "produced"]
    if category:
        rows = [t for t in rows if category.lower() in (t["category"] or "").lower()]
    return {"topics": rows[:max(1, min(limit, 200))], "total": len(rows),
            **({} if rows else {"note": "No curated topic matches. start_video(topic_title=...) researches any topic live."})}


def _latest_run(statuses: tuple[str, ...] = ()) -> str:
    runs = _call("GET", "/api/runs", params={"limit": 50})
    for r in runs:
        if not statuses or r["status"] in statuses:
            return r["id"]
    want = f" with status {' or '.join(statuses)}" if statuses else ""
    raise ToolError(f"There is no run{want}. Start one with start_video, or pass run_id (list_runs shows recent runs).")


# ----------------------------------------------------------------------------- tools: runs
class _NotAI(Exception):
    """The run will use motion graphics, so there is nothing about AI video to warn about."""


@server.tool(annotations=WRITE)
def start_video(topic_slug: str = "", topic_title: str = "", angle: str = "", niche: str = "", write_script_myself: bool = True,
                llm_provider: str = "", shorts: int = 0, visuals: str = "", video_profile: str = "", video_start_from: str = "",
                max_ai_clips: int = -1, wait_seconds: int = MAX_WAIT_S) -> dict:
    """Start producing a video. Pick ONE of: topic_slug from list_topics; topic_title (+ optional angle) for any new topic,
    which is researched live with web search; niche keyword; or nothing for the best unproduced curated topic.
    write_script_myself=true (default): you write the script (returns the brief when ready). false: the pipeline's own
    LLM chain writes it.
    llm_provider (optional): the provider to try first for this run's language steps, e.g. claude_code, codex, assistant
    (this chat), gemini. The rest of the configured chain stays as fallback. shorts: how many Shorts (1-5, default 2).
    visuals (optional): "motion_graphics" or "ai_video" (clips from an open-source video model on rented GPU; it can cost
    money). Leave it empty to use the server's default (CREATOR_OS_DEFAULT_VISUALS, motion_graphics unless the owner
    changed it); pass ai_video only when the user asks for it. video_profile: budget (cheapest: an hourly 24 GB GPU rented for
    the run and deleted when its clips are done, key scenes only), budget_wan, fast, standard or high (or a custom profile from
    the server's settings); empty = the server's default. video_start_from: auto, keyframe or text. max_ai_clips: how many
    clips get AI footage at most (0 = no limit; leave it out for the profile's own limit, 15 for budget); the rest use motion
    graphics. Any clip that fails uses motion graphics.
    wait_seconds (0-45): how long to wait for the first thing that needs you. Returns the brief, pending LLM tasks for you,
    or the run status to follow with get_run_status, plus any warnings about what is set up."""
    if topic_slug and topic_title:
        raise ToolError("Give either topic_slug or topic_title, not both.")
    if shorts and not 1 <= shorts <= 5:
        raise ToolError("shorts must be from 1 to 5 (or leave it out for 2).")
    warnings = []
    vis = {"": "", "default": "", "motion_graphics": "motion_graphics", "motion graphics": "motion_graphics", "graphics": "motion_graphics",
           "ai": "ai_video", "ai_video": "ai_video", "ai video": "ai_video", "video_model": "ai_video"}.get(visuals.strip().lower())
    if vis is None:
        raise ToolError("visuals must be motion_graphics or ai_video (or empty for the server's default).")
    start = video_start_from.strip().lower() or ""
    if start in ("image", "picture"):
        start = "keyframe"
    if start not in ("", "auto", "keyframe", "text"):
        raise ToolError("video_start_from must be auto, keyframe or text.")
    if max_ai_clips is not None and max_ai_clips > 500:
        raise ToolError("max_ai_clips must be from 0 (no limit) to 500, or left out for the profile's own limit.")
    if vis != "motion_graphics":
        try:
            vg = _call("GET", "/api/video-gen")
            if not vis and vg.get("default_visuals") != "ai_video":
                raise _NotAI
            if not vg.get("configured"):
                warnings.append(f"AI video is not set up ({vg.get('detail') or 'no GPU provider'}), so this run will wait up to "
                                "the configured time for a GPU and then use motion graphics.")
            elif not vg.get("paid_calls_enabled") and vg.get("provider") not in (None, "mock"):
                warnings.append("Paid calls are off on the server (CREATOR_OS_ALLOW_PAID_CALLS), so no GPU job will be sent and "
                                "the video will use motion graphics.")
            if video_profile and video_profile not in (vg.get("profiles") or {}):
                raise ToolError(f"Unknown video_profile {video_profile!r}; choose from {', '.join(vg.get('profiles') or {})}.")
            prof = (vg.get("profiles") or {}).get(video_profile or vg.get("default_profile") or "", {})
            lim = max_ai_clips if max_ai_clips is not None and max_ai_clips >= 0 else prof.get("max_clips") or 0
            if lim:
                warnings.append(f"Up to {lim} clips get AI footage (key scenes first); the rest of the video uses motion graphics.")
        except (ServerUnreachable, _NotAI):
            pass  # unreachable: the start below gives the real error
    try:
        prov = _call("GET", "/api/llm/providers")
    except ToolError:
        prov = None  # the start below gives the real error
    if prov is not None:
        by_name = {p["name"]: p for p in prov["providers"]}
        if llm_provider and llm_provider in by_name and not by_name[llm_provider]["available"]:
            warnings.append(f"{llm_provider} is not usable right now, so this run will use the next provider in the chain "
                            f"({prov['active'].get('text') or 'offline templates'}).")
        elif llm_provider and llm_provider not in by_name and llm_provider != "offline":
            warnings.append(f"{llm_provider} is not in CREATOR_OS_LLM_CHAIN; it will be tried first for this run only.")
        if topic_title and not prov["active"].get("web_search") and not (llm_provider in by_name and by_name[llm_provider]["web_search"]
                                                                          and by_name[llm_provider]["available"]):
            warnings.append("No provider can search the web right now, so research on this new topic will fail unless it "
                            "matches a curated topic. Sign in to Claude Code or Codex, or keep this chat connected.")
    body = {**({"script_source": "chat"} if write_script_myself else {}), **({"topic_slug": topic_slug} if topic_slug else {}),
            **({"topic_title": topic_title} if topic_title else {}), **({"topic_angle": angle} if angle else {}),
            **({"niche": niche} if niche else {}), **({"llm_provider": llm_provider} if llm_provider else {}),
            **({"shorts": shorts} if shorts else {}), **({"visuals": vis} if vis else {}),
            **({"video_profile": video_profile} if vis != "motion_graphics" and video_profile else {}),
            **({"video_start_from": start} if vis != "motion_graphics" and start else {}),
            **({"max_ai_clips": max_ai_clips} if vis != "motion_graphics" and max_ai_clips is not None and max_ai_clips >= 0 else {})}
    run_id = _call("POST", "/api/runs", json=body)["run_id"]
    run = _wait(run_id, wait_seconds)
    if run["status"] == "awaiting_script":
        out = {"run_id": run_id, "status": "awaiting_script", "brief": _call("GET", f"/api/runs/{run_id}/script-brief")}
    else:
        out = _summary(run)
    return {**out, **({"warnings": warnings} if warnings else {})}


@server.tool(annotations=RO)
def get_script_brief(run_id: str = "") -> dict:
    """Get the verified facts, rules, required JSON format and any quality-review feedback for a run that is
    waiting for its script (status awaiting_script). Without run_id, uses the latest run that is waiting for a script."""
    return _call("GET", f"/api/runs/{run_id or _latest_run(('awaiting_script',))}/script-brief")


def _as_script(script: dict | str) -> dict:
    if isinstance(script, dict):
        return script
    from creator_os.providers.llm import parse_json

    try:
        parsed = parse_json(script)
    except ValueError as e:
        raise ToolError(f"script is not valid JSON ({e}). Send the script object itself, following script_format.") from e
    if not isinstance(parsed, dict):
        raise ToolError("script must be a JSON object with title, sections and shorts.")
    return parsed


@server.tool(annotations=WRITE)
def submit_script(run_id: str, script: dict | str) -> dict:
    """Submit the script you wrote for a run in awaiting_script. `script` must follow script_format from the brief:
    {"title", "sections": [{"id", "title", "beats": [{"fact_ids": [...], "text": "..."}]}],
     "shorts": [{"title", "hook", "fact_ids": [...], "payoff"}]}. An object or a JSON string both work.
    The script is checked first; if anything is wrong, the error lists what to fix. On success production continues."""
    _call("POST", f"/api/runs/{run_id}/script", json={"script": _as_script(script)})
    return _summary(_wait(run_id, 5))


@server.tool(annotations=RO)
def get_run_status(run_id: str = "", wait_seconds: int = 0) -> dict:
    """Status of a run: current step, LLM tasks waiting for you, quality review, errors and what to do next.
    Without run_id, the latest run. With wait_seconds (max 45), waits while the run is queued or running and nothing
    needs you, so you can follow production without polling rapidly."""
    return _summary(_wait(run_id or _latest_run(), wait_seconds))


@server.tool(annotations=RO)
def list_runs(limit: int = 10, status: str = "") -> dict:
    """Most recent runs with status, current step and parameters. Filter with status (e.g. awaiting_script, running,
    awaiting_approval, failed)."""
    runs = _call("GET", "/api/runs", params={"limit": 50 if status else max(1, min(limit, 50))})
    if status:
        runs = [r for r in runs if r["status"] == status]
    return {"runs": [{"run_id": r["id"], "status": r["status"], "current_step": r.get("current_step"), "created_at": r.get("created_at"),
                      "params": {k: v for k, v in (r.get("params") or {}).items() if not k.startswith("_")}}
                     for r in runs[:max(1, min(limit, 50))]]}


@server.tool(annotations=RO)
def get_video_package(run_id: str = "") -> dict:
    """The finished videos of a run for the user to review: titles, descriptions, tags, durations, QA and compliance
    results, approval state, and where to watch and approve them (the dashboard). Without run_id, the latest run
    that has reached approval."""
    run_id = run_id or _latest_run(("awaiting_approval", "completed"))
    vids = [v for v in _call("GET", "/api/videos") if v.get("run_id") == run_id]
    if not vids:
        raise ToolError(f"Run {run_id} has no finished videos yet. Check get_run_status.")
    base = _base_url()
    out = []
    for v in sorted(vids, key=lambda v: (v["kind"] != "long", v.get("created_at") or "")):
        m = v.get("metadata") or {}
        out.append({"video_id": v["id"], "kind": v["kind"], "duration_s": v.get("duration_s"), "status": v.get("status"),
                    "approved": v.get("approved"), "title": m.get("title"), "description": m.get("description"), "tags": m.get("tags"),
                    "qa_passed": (v.get("qa") or {}).get("passed"), "compliance_passed": (v.get("compliance") or {}).get("passed")})
    return {"run_id": run_id, "videos": out, "review_and_approve_at": f"{base}/#/publishing",
            "note": "Only the owner can approve and upload, in the dashboard."}


@server.tool(annotations=WRITE)
def pause_run(run_id: str) -> dict:
    """Pause a run. A step waiting for an LLM answer stops at once; any other step finishes first."""
    r = _call("POST", f"/api/runs/{run_id}/pause")
    return {"run_id": run_id, "status": r["status"], "note": "If the run was running, it pauses before its next step."}


@server.tool(annotations=WRITE)
def resume_run(run_id: str) -> dict:
    """Resume a paused or failed run from its last completed step."""
    r = _call("POST", f"/api/runs/{run_id}/resume")
    return {"run_id": run_id, "status": r.get("status", "queued")}


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False))
def cancel_run(run_id: str) -> dict:
    """Cancel a run that is queued, running, paused, failed or waiting for a script or approval. Files are kept."""
    r = _call("POST", f"/api/runs/{run_id}/cancel")
    return {"run_id": run_id, "status": r["status"]}


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True))
def test_llm_provider(provider: str = "", include_paid: bool = False) -> dict:
    """Check that a language-model provider really answers (a one-word call), e.g. after signing in to Claude Code or Codex.
    Without provider, tests every usable provider in the chain. API-key providers (gemini, openrouter, bedrock) cost a
    tiny amount, so they are only tested when named or with include_paid=true. 'assistant' is this chat and 'offline'
    needs no test."""
    prov = _call("GET", "/api/llm/providers")
    if provider:
        names = [provider]
    else:
        names = [p["name"] for p in prov["providers"] if p["available"] and p["name"] not in ("assistant", "offline")
                 and (include_paid or p["billing"] == "your plan")]
    if not names:
        return {"results": [], "note": "No provider to test: none is set up" + ("" if include_paid else
                " on your plan (pass include_paid=true to test API-key providers)") + "."}
    results = []
    for n in names:
        try:
            results.append(_call("POST", "/api/llm/test", json={"provider": n}))
        except ToolError as e:
            results.append({"ok": False, "provider": n, "error": str(e)})
    return {"results": results, "working": [r["provider"] for r in results if r.get("ok")]}


# ----------------------------------------------------------------------------- tools: LLM tasks
@server.tool(annotations=RO)
def get_pending_llm_tasks(run_id: str = "", wait_seconds: int = 0) -> dict:
    """Language-model requests from pipeline steps that are waiting for you (research, fact-checking, SEO, scripts).
    Each has instructions, a prompt, reply_format (json or text), needs_web_search and when it expires. With wait_seconds
    (max 45), waits until one appears."""
    deadline = time.monotonic() + max(0.0, min(wait_seconds, MAX_WAIT_S))
    while True:
        tasks = _call("GET", "/api/llm-tasks", params={"status": "pending", **({"run_id": run_id} if run_id else {})})["tasks"]
        if tasks or time.monotonic() >= deadline:
            break
        time.sleep(2)
    return {"tasks": tasks, "how_to_answer": "Do what the prompt asks, then answer_llm_task(task_id, answer). For reply_format json, "
            "answer with the JSON only. Use web search when needs_web_search is true and cite only URLs you really found. If you "
            "can't do a task properly, decline_llm_task so the pipeline uses its next provider."
            if tasks else "Nothing is waiting for you right now."}


@server.tool(annotations=WRITE)
def answer_llm_task(task_id: str, answer: str | dict | list) -> dict:
    """Answer a pending LLM task. For reply_format json pass the JSON (object, or a string containing JSON, a ```json
    block is fine); otherwise plain text. If the JSON doesn't parse, the error says so and you can answer again."""
    r = _call("POST", f"/api/llm-tasks/{task_id}/answer", json={"answer": answer})
    return {**r, "next_step": "Thanks. Follow the run with get_run_status(run_id, wait_seconds=45)."}


@server.tool(annotations=WRITE)
def decline_llm_task(task_id: str, reason: str = "") -> dict:
    """Decline a pending LLM task you can't do properly (for example it needs web search and you have none).
    The pipeline then falls back to its next provider instead of waiting."""
    return _call("POST", f"/api/llm-tasks/{task_id}/decline", json={"reason": reason or "declined by the chat assistant"})


# ----------------------------------------------------------------------------- prompts
@server.prompt(title="Make a video")
def make_video(topic: str = "") -> str:
    """Produce a YouTube explainer and its Shorts with AI Creator OS."""
    what = f'about "{topic}"' if topic else "on the best unproduced curated topic"
    return (f"Use the AI Creator OS tools to make a video {what}. Start with get_system_status and list_topics. "
            "If the topic isn't a curated one, start it with topic_title. Answer every pending LLM task, write the script yourself "
            "from the verified facts only, follow production until it is awaiting approval, then show me get_video_package. "
            "Don't try to approve or upload; I do that in the dashboard.")


def main() -> None:
    os.chdir(BACKEND)  # backend/.env and the relative paths in it are resolved from here
    server.run("stdio")


if __name__ == "__main__":
    main()
