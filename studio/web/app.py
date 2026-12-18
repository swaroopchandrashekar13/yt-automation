"""The Studio dashboard: one place to generate, review and approve videos."""
from __future__ import annotations

import re
import threading
from contextlib import asynccontextmanager
from pathlib import Path

import yaml
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import config, db, pipeline, portal_sync
from ..config import load_channels
from ..stages import compliance, voice
from ..story import load_story
from . import production_pages
from .guard import guard

HERE = Path(__file__).parent


@asynccontextmanager
async def lifespan(_app):
    pipeline.sync_projects()
    # a render that was running when the app stopped can't still be running
    db.execute("UPDATE jobs SET status='failed', error='Stopped when the app closed' WHERE status IN ('running','queued')")
    db.execute("UPDATE projects SET status='failed' WHERE status IN ('generating','queued')")
    # the production queue carries on from here: a story whose render was cut off is started again
    production_pages.runner = production_pages.production.Runner()
    production_pages.runner.start()
    # the dashboard also shows on the owner's portal when studio.env says where (see studio/portal_sync.py)
    portal = portal_sync.start(problem=lambda: production_pages.runner.problem)
    yield
    if portal:
        portal.stop()
    production_pages.runner.stop()


app = FastAPI(title="Studio", lifespan=lifespan)
app.middleware("http")(guard)
app.include_router(production_pages.router)
templates = Jinja2Templates(directory=HERE / "templates")
config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
app.mount("/fonts", StaticFiles(directory=config.ROOT / "brand" / "fonts"), name="fonts")
app.mount("/media", StaticFiles(directory=config.OUTPUT_DIR), name="media")

STATUS = {
    "idea": ("Idea", "muted"),
    "queued": ("Waiting to render", "info"),
    "generating": ("In production", "info"),
    "ready_for_review": ("Ready for review", "attention"),
    "changes_requested": ("Changes requested", "warn"),
    "approved": ("Approved", "good"),
    "rejected": ("Rejected", "muted"),
    "failed": ("Needs a fix", "bad"),
    "published": ("Published", "good"),
}


BUSY = ("queued", "generating")


def media_url(path: str | None) -> str | None:
    if not path:
        return None
    try:
        rel = Path(path).resolve().relative_to(config.OUTPUT_DIR.resolve())
    except ValueError:
        return None
    return "/media/" + rel.as_posix()


def project_view(p: dict) -> dict:
    job = db.latest_job(p["id"])
    label, tone = STATUS.get(p["status"], (p["status"], "muted"))
    short = pipeline.out_dir(p["id"]) / f"{p['id']}-short.mp4"
    position = pipeline.queue_position(job["id"]) if job else 0
    stage = pipeline.STAGE_NAMES.get((job or {}).get("stage") or "", "")
    if p["status"] == "queued":
        stage = "Next in line" if position <= 1 else f"Waiting: {position - 1} ahead"
    return {**p, "status_label": label, "tone": tone, "job": job, "busy": p["status"] in BUSY,
            "video_url": media_url(p["video_path"]), "thumb_url": media_url(p["thumb_path"]),
            "short_url": media_url(str(short)) if short.exists() and p["video_path"] else None,
            "queue_position": position, "stage_label": stage}


def ctx(request: Request, **extra) -> dict:
    channels = load_channels()
    return {"request": request, "channels": channels, "settings": db.get_settings(),
            "spend": db.month_spend(), **extra}




# --- pages -------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def front(request: Request, channel: str = ""):
    if channel:  # links from before the production page
        return RedirectResponse(f"/stories?channel={channel}" if channel in load_channels() else "/stories")
    return production_pages.front_page(request)


@app.get("/stories", response_class=HTMLResponse)
def dashboard(request: Request, channel: str = ""):
    pipeline.sync_projects()
    sql = "SELECT * FROM projects" + (" WHERE channel=?" if channel else "") + " ORDER BY updated_at DESC"
    projects = [project_view(p) for p in db.rows(sql, *([channel] if channel else []))]
    counts = {k: sum(1 for p in projects if p["status"] == k) for k in STATUS}
    return templates.TemplateResponse(request, "dashboard.html", ctx(request, projects=projects, counts=counts,
                                                             active=channel))


@app.get("/projects/{pid}", response_class=HTMLResponse)
def project_page(request: Request, pid: str):
    p = db.row("SELECT * FROM projects WHERE id=?", pid)
    if not p:
        raise HTTPException(404)
    story = load_story(Path(p["story_path"]))
    channel = load_channels()[story.channel]
    issues = [i.as_dict() for i in compliance.check(story, channel)]
    meta_path = pipeline.out_dir(pid) / "metadata.json"
    meta = yaml.safe_load(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else None
    reviews = db.rows("SELECT * FROM reviews WHERE project_id=? ORDER BY id DESC", pid)
    frames = sorted((pipeline.out_dir(pid) / "frames").glob("*-preview.jpg"))
    from ..youtube import auth as yt_auth, upload as yt_upload
    yt_state = yt_auth.status().get(channel.slug, {})
    uploads = [r for r in yt_upload.uploads(channel.slug) if r["project_id"] == pid]
    return templates.TemplateResponse(request, "project.html", ctx(
        request, p=project_view(p), story=story, channel=channel, issues=issues, meta=meta, reviews=reviews,
        yt_state=yt_state, uploads=uploads, upload_busy=pid in _uploading,
        frames=[media_url(str(f)) for f in frames], stages=pipeline.STAGES,
        short_ids=story.short_scenes() if channel.shorts.get("enabled", True) else []))


@app.get("/projects/{pid}/edit", response_class=HTMLResponse)
def edit_page(request: Request, pid: str):
    p = db.row("SELECT * FROM projects WHERE id=?", pid)
    if not p:
        raise HTTPException(404)
    return templates.TemplateResponse(request, "edit.html", ctx(request, p=project_view(p),
                                                        text=Path(p["story_path"]).read_text(encoding="utf-8")))


@app.get("/new", response_class=HTMLResponse)
def new_page(request: Request):
    return templates.TemplateResponse(request, "new.html", ctx(request))


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48] or "story"


@app.post("/new")
def create(channel: str = Form(...), title: str = Form(...), summary: str = Form(""),
           sources: str = Form("")):
    if channel not in load_channels():
        raise HTTPException(400, "Unknown channel")
    pid = slugify(title)
    folder = config.PROJECTS_DIR / pid
    n = 2
    while folder.exists():
        folder = config.PROJECTS_DIR / f"{pid}-{n}"
        n += 1
    folder.mkdir(parents=True)
    src_list = []
    for i, line in enumerate(l for l in sources.splitlines() if l.strip()):
        name, _, url = line.partition("|")
        src_list.append({"id": f"s{i + 1}", "title": name.strip(), "url": url.strip(), "accessed": ""})
    story = {
        "id": folder.name, "channel": channel, "title": title.strip(), "summary": summary.strip(),
        "ai_disclosure": True, "sources": src_list,
        "scenes": [
            {"kind": "title", "title": title.strip(), "subtitle": "", "narration": "", "fact": False, "sources": []},
            {"kind": "end", "narration": ""},
        ],
    }
    (folder / "story.yaml").write_text(yaml.safe_dump(story, sort_keys=False, allow_unicode=True), encoding="utf-8")
    pipeline.sync_projects()
    return RedirectResponse(f"/projects/{folder.name}/edit", status_code=303)


@app.get("/uploads", response_class=HTMLResponse)
def uploads_page(request: Request, channel: str = ""):
    from ..youtube import auth as yt_auth, quota, upload as yt_upload
    state = yt_auth.status()
    rows = yt_upload.uploads()
    by_channel = {slug: [r for r in rows if r["channel"] == slug] for slug in load_channels()}
    titles = {r["id"]: r["title"] for r in db.rows("SELECT id, title FROM projects")}
    return templates.TemplateResponse(request, "uploads.html", ctx(
        request, state=state, by_channel=by_channel, titles=titles, quota=quota.used_today(),
        client_file=yt_auth.client_secrets_file(), client_ok=yt_auth.client_secrets_file().exists(), active=channel,
        busy=sorted(_uploading)))


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    health = {slug: config.validate_channel(ch) for slug, ch in load_channels().items()}
    return templates.TemplateResponse(request, "settings.html", ctx(request, engines=voice.engine_status(),
                                                            models_dir=config.MODELS_DIR, health=health))


@app.post("/settings")
def save_settings(monthly_budget_usd: float = Form(0.0), burn_captions: str = Form(""),
                  make_shorts: str = Form(""), music_enabled: str = Form(""),
                  publish_enabled: str = Form(""), confirm_publish: str = Form(""),
                  auto_upload_private: str = Form(""), upload_by_hand: str = Form("")):
    db.set_setting("monthly_budget_usd", max(0.0, monthly_budget_usd))
    db.set_setting("burn_captions", bool(burn_captions))
    db.set_setting("make_shorts", bool(make_shorts))
    db.set_setting("music_enabled", bool(music_enabled))
    db.set_setting("auto_upload_private", bool(auto_upload_private))
    db.set_setting("upload_by_hand", bool(upload_by_hand))
    # turning publishing on needs the extra confirmation box ticked as well
    db.set_setting("publish_enabled", bool(publish_enabled and confirm_publish))
    return RedirectResponse("/settings?saved=1", status_code=303)


# --- API ---------------------------------------------------------------------

@app.get("/api/projects/{pid}/status")
def status(pid: str):
    p = db.row("SELECT * FROM projects WHERE id=?", pid)
    if not p:
        raise HTTPException(404)
    v = project_view(p)
    return {"status": v["status"], "status_label": v["status_label"], "tone": v["tone"], "busy": v["busy"],
            "job": v["job"], "stage_label": v["stage_label"], "video_url": v["video_url"],
            "short_url": v["short_url"], "queue_position": v["queue_position"]}


@app.post("/api/render-all")
def render_all(request: Request):
    """Queues every story on a channel (or all channels) that has no video waiting for review yet."""
    channel = request.query_params.get("channel", "")
    queued, skipped = [], []
    for p in db.rows("SELECT * FROM projects ORDER BY updated_at"):
        if channel and p["channel"] != channel:
            continue
        if p["status"] not in ("idea", "failed", "changes_requested"):
            continue
        try:
            issues = pipeline.check(p["id"])
        except Exception as exc:
            skipped.append({"id": p["id"], "reason": str(exc)})
            continue
        if any(i["level"] == "error" for i in issues):
            skipped.append({"id": p["id"], "reason": "has problems to fix"})
            continue
        pipeline.start_background(p["id"])
        queued.append(p["id"])
    return {"ok": True, "queued": queued, "skipped": skipped}


@app.post("/api/projects/{pid}/generate")
def generate(pid: str):
    if not db.row("SELECT id FROM projects WHERE id=?", pid):
        raise HTTPException(404)
    issues = pipeline.check(pid)
    if any(i["level"] == "error" for i in issues):
        return JSONResponse({"ok": False, "issues": issues}, status_code=422)
    return {"ok": True, "job": pipeline.start_background(pid)}


@app.post("/api/projects/{pid}/storyboard")
def storyboard(pid: str):
    try:
        frames = pipeline.storyboard(pid)
    except Exception as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=422)
    return {"ok": True, "frames": [media_url(str(f)) for f in frames]}


@app.post("/api/projects/{pid}/story")
async def save_story(pid: str, request: Request):
    p = db.row("SELECT * FROM projects WHERE id=?", pid)
    if not p:
        raise HTTPException(404)
    body = await request.json()
    text = body.get("text", "")
    try:
        data = yaml.safe_load(text)
        assert isinstance(data, dict), "The file should start with fields like id: and title:"
    except Exception as exc:
        return JSONResponse({"ok": False, "error": f"This isn't valid YAML yet: {exc}"}, status_code=422)
    path = Path(p["story_path"])
    if not body.get("dry_run"):
        path.write_text(text, encoding="utf-8")
    else:
        path = path.with_name(".check.yaml")
        path.write_text(text, encoding="utf-8")
    try:
        story = load_story(path)
        channel = load_channels()[story.channel]
        issues = [i.as_dict() for i in compliance.check(story, channel)]
    except Exception as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=422)
    finally:
        if body.get("dry_run"):
            path.unlink(missing_ok=True)
    if not body.get("dry_run"):
        pipeline.sync_projects()
    return {"ok": True, "issues": issues, "scenes": len(story.scenes), "words": story.word_count}


@app.post("/api/projects/{pid}/review")
async def review(pid: str, request: Request):
    p = db.row("SELECT * FROM projects WHERE id=?", pid)
    if not p:
        raise HTTPException(404)
    body = await request.json()
    decision, note = body.get("decision"), (body.get("note") or "").strip()
    if decision not in ("approve", "revise", "reject"):
        raise HTTPException(400)
    if decision == "approve" and p["status"] != "ready_for_review":
        return JSONResponse({"ok": False, "error": "Only a finished video can be approved."}, status_code=409)
    if decision == "revise" and not note:
        return JSONResponse({"ok": False, "error": "Say what to change."}, status_code=422)
    db.add_review(pid, decision, note)
    db.set_project(pid, status={"approve": "approved", "revise": "changes_requested", "reject": "rejected"}[decision])
    return {"ok": True}


_uploading: set[str] = set()
_upload_lock = threading.Lock()


@app.post("/api/projects/{pid}/upload")
def upload_private(pid: str):
    """Uploads the rendered video and Short to the story's channel as Private, in the background."""
    from ..youtube import auth as yt_auth
    p = db.row("SELECT * FROM projects WHERE id=?", pid)
    if not p:
        raise HTTPException(404)
    if p["status"] not in ("ready_for_review", "approved", "changes_requested", "published"):
        return JSONResponse({"ok": False, "error": "Render the video first."}, status_code=409)
    if not yt_auth.token_file(p["channel"]).exists():
        return JSONResponse({"ok": False, "error": f"Connect the channel first: python -m studio connect {p['channel']}"},
                            status_code=409)
    with _upload_lock:
        if pid in _uploading:
            return {"ok": True, "started": False}
        _uploading.add(pid)

    def run():
        from ..youtube import upload as yt_upload
        try:
            yt_upload.upload_project(pid, say=lambda m: None)
        except Exception:
            pass  # recorded in the upload log
        finally:
            _uploading.discard(pid)
    threading.Thread(target=run, daemon=True, name=f"upload-{pid}").start()
    return {"ok": True, "started": True}


@app.get("/api/uploads")
def uploads_json(channel: str = ""):
    from ..youtube import quota, upload as yt_upload
    return {"uploads": yt_upload.uploads(channel), "quota": quota.used_today(), "busy": sorted(_uploading)}


@app.post("/api/projects/{pid}/publish")
def publish(pid: str):
    p = db.row("SELECT * FROM projects WHERE id=?", pid)
    if not p:
        raise HTTPException(404)
    if not db.get_settings().get("publish_enabled"):
        return JSONResponse({"ok": False, "error": "Publishing is switched off in Settings."}, status_code=403)
    if p["status"] != "approved":
        return JSONResponse({"ok": False, "error": "Approve the video first."}, status_code=403)
    return JSONResponse({"ok": False, "error": "This studio only uploads as Private. Make a video public yourself in "
                                              "YouTube Studio when you're ready."}, status_code=501)
