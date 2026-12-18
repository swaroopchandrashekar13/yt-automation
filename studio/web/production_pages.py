"""The front page: all four channels at a glance, one list of every video with its stage and YouTube links, and
everything else in sections that stay closed until opened.

The page is put together from small pieces of HTML. The numbers, the channel cards and the video rows are fetched
again every few seconds (the filters stay as you set them); a section's content is fetched when you open it."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates

from .. import config, creator_api, db, manual, overview, pipeline, production, published
from ..stages import voice
from ..story import load_story

router = APIRouter()
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
runner = production.Runner()

SECTIONS = [("errors", "Errors and holds"), ("next", "Up next"), ("scripts", "Scripts and sources"), ("uploads", "Uploads and YouTube quota"),
            ("costs", "Costs"), ("log", "Activity log"), ("settings", "Channels and settings")]


def look(slug: str, name: str, font: str) -> dict:
    """A channel on the dashboard: its name in its own title font, and one colour (light, dark) that tells it from the others."""
    light, dark = overview.COLOURS.get(slug, overview.FALLBACK_COLOUR)
    return {"name": name, "mark": light, "mark_dark": dark, "font": font}


def looks() -> dict:
    out = {slug: look(slug, ch.name, Path(ch.fonts["title"]).stem) for slug, ch in config.load_channels().items()}
    return {**out, "fatal-flaws": look("fatal-flaws", "Fatal Flaws", "Inter")}


def page_context(board: bool = False) -> dict:
    s = production.summary()
    ctx = {"looks": looks(), "s": s, "creator_url": creator_api.base_url(), "problem": runner.problem, "sections": SECTIONS}
    if board:
        ctx["o"] = overview.overview(summary=s)
    return ctx


def front_page(request: Request):
    published.refresh_soon()   # what's on each channel's YouTube page, looked at again every half hour
    return templates.TemplateResponse(request, "production.html", page_context(board=True))


@router.get("/api/production")
def production_json():
    return {**production.summary(), "problem": runner.problem}


@router.get("/api/overview")
def overview_json():
    """All four channels and every video, as the front page shows them. Read only."""
    return {**overview.overview(), "problem": runner.problem}


# --- pieces ---------------------------------------------------------------------------

def _errors() -> dict:
    return {}


def _next() -> dict:
    queued = {r["project_id"] for r in production.items("project_id IS NOT NULL")}
    return {"stories": [p for p in db.rows("SELECT id, channel, title, status FROM projects ORDER BY channel, title")
                        if p["id"] not in queued and p["status"] in ("idea", "failed", "changes_requested", "ready_for_review", "approved")]}


def _scripts() -> dict:
    pipeline.sync_projects()
    out = []
    for p in db.rows("SELECT id, channel, title, story_path, status FROM projects ORDER BY updated_at DESC, id"):
        try:
            story = load_story(Path(p["story_path"]))
        except Exception:  # noqa: BLE001 - a half-edited story is listed with its Edit link
            story = None
        out.append({**p, "story": story})
    return {"projects": out}


def _uploads() -> dict:
    from ..youtube import auth, quota, upload

    used = quota.used_today()
    titles = {r["id"]: r["title"] for r in db.rows("SELECT id, title FROM projects")}
    return {"quota": used, "state": auth.status(), "uploads": upload.uploads()[:40], "titles": titles,
            "client_ok": auth.client_secrets_file().exists(), "reset": production.stamp(production.quota_reset(production.utcnow()))}


def _costs() -> dict:
    try:
        creator, offline = creator_api.costs(), None
    except (creator_api.Unavailable, creator_api.Refused) as exc:
        creator, offline = None, str(exc)
    return {"creator": creator, "offline": offline, "studio_spend": db.month_spend(), "studio_budget": db.get_settings()["monthly_budget_usd"]}


def _log() -> dict:
    return {"activity": production.activity()}


def _settings() -> dict:
    chans = config.load_channels()
    alike = config.lookalikes(chans)
    return {"profiles": chans, "problems": {slug: config.validate_channel(ch) + alike.get(slug, []) for slug, ch in chans.items()},
            "paused": db.get_settings()["paused_channels"], "engines": voice.engine_status()}


EXTRA = {"errors": _errors, "next": _next, "scripts": _scripts, "uploads": _uploads, "costs": _costs, "log": _log, "settings": _settings}


@router.get("/panel/board", response_class=HTMLResponse)
def board(request: Request):
    published.refresh_soon()
    return templates.TemplateResponse(request, "panels/board.html", page_context(board=True))


@router.get("/panel/{name}", response_class=HTMLResponse)
def panel(request: Request, name: str):
    if name not in EXTRA:
        raise HTTPException(404)
    return templates.TemplateResponse(request, f"panels/{name}.html", {**page_context(), **EXTRA[name]()})


# --- actions ---------------------------------------------------------------------------

def _do(fn, *args):
    try:
        result = fn(*args)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=409)
    return {"ok": True, "id": result}


@router.post("/api/production/start")
def start():
    return _do(production.set_production, True)


@router.post("/api/production/stop")
def stop():
    return _do(production.set_production, False)


@router.post("/api/production/channels/{slug}/{action}")
def channel_action(slug: str, action: str):
    if action == "next":
        if not db.get_settings()["production_on"]:
            return JSONResponse({"ok": False, "error": "Start production first."}, status_code=409)
        return _do(production.make_next, slug)
    if action not in ("pause", "resume"):
        raise HTTPException(404)
    return _do(production.pause_channel, slug, action == "pause")


@router.post("/api/queue")
async def add(request: Request):
    body = await request.json()
    if body.get("project"):
        return _do(production.add_story, str(body["project"]))
    return _do(production.add_topic, str(body.get("channel") or ""), str(body.get("title") or ""), str(body.get("angle") or ""))


@router.post("/api/queue/{item_id}/{action}")
def item_action(item_id: int, action: str):
    actions = {"retry": production.retry, "reviewed": production.reviewed, "remove": production.remove}
    if action not in actions:
        raise HTTPException(404)
    return _do(actions[action], item_id)


@router.post("/api/hand-uploads")
async def hand_upload(request: Request):
    """Ticks a video as uploaded by hand, with the links pasted in. Kept in the studio only."""
    body = await request.json()
    return _do(lambda: manual.mark(body.get("key"), body.get("channel"), body.get("title"), body.get("video"),
                                   body.get("short"), body.get("privacy") or "public")["key"])


@router.post("/api/hand-uploads/{key}/undo")
def hand_upload_undo(key: str):
    return _do(manual.unmark, key)


@router.post("/api/youtube/look")
def youtube_look():
    """Reads each channel's YouTube page again now, in the background."""
    return {"ok": True, "started": published.refresh_soon(force=True)}
