"""The Studio dashboard: one place to generate, review and approve videos."""
from __future__ import annotations

import re
from contextlib import asynccontextmanager
from pathlib import Path

import yaml
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import config, db, pipeline
from ..config import load_channels
from ..stages import compliance, voice
from ..story import load_story

HERE = Path(__file__).parent


@asynccontextmanager
async def lifespan(_app):
    pipeline.sync_projects()
    # a render that was running when the app stopped can't still be running
    db.execute("UPDATE jobs SET status='failed', error='Stopped when the app closed' WHERE status='running'")
    db.execute("UPDATE projects SET status='failed' WHERE status='generating'")
    yield


app = FastAPI(title="Studio", lifespan=lifespan)
templates = Jinja2Templates(directory=HERE / "templates")
config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
app.mount("/fonts", StaticFiles(directory=config.ROOT / "brand" / "fonts"), name="fonts")
app.mount("/media", StaticFiles(directory=config.OUTPUT_DIR), name="media")

STATUS = {
    "idea": ("Idea", "muted"),
    "generating": ("In production", "info"),
    "ready_for_review": ("Ready for review", "attention"),
    "changes_requested": ("Changes requested", "warn"),
    "approved": ("Approved", "good"),
    "rejected": ("Rejected", "muted"),
    "failed": ("Needs a fix", "bad"),
    "published": ("Published", "good"),
}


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
    return {**p, "status_label": label, "tone": tone, "job": job,
            "video_url": media_url(p["video_path"]), "thumb_url": media_url(p["thumb_path"]),
            "stage_label": pipeline.STAGE_NAMES.get((job or {}).get("stage") or "", "")}


def ctx(request: Request, **extra) -> dict:
    channels = load_channels()
    return {"request": request, "channels": channels, "settings": db.get_settings(),
            "spend": db.month_spend(), **extra}




# --- pages -------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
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
    meta = yaml.safe_load(meta_path.read_text()) if meta_path.exists() else None
    reviews = db.rows("SELECT * FROM reviews WHERE project_id=? ORDER BY id DESC", pid)
    frames = sorted((pipeline.out_dir(pid) / "frames").glob("*-preview.jpg"))
    return templates.TemplateResponse(request, "project.html", ctx(
        request, p=project_view(p), story=story, channel=channel, issues=issues, meta=meta, reviews=reviews,
        frames=[media_url(str(f)) for f in frames], stages=pipeline.STAGES))


@app.get("/projects/{pid}/edit", response_class=HTMLResponse)
def edit_page(request: Request, pid: str):
    p = db.row("SELECT * FROM projects WHERE id=?", pid)
    if not p:
        raise HTTPException(404)
    return templates.TemplateResponse(request, "edit.html", ctx(request, p=project_view(p),
                                                        text=Path(p["story_path"]).read_text()))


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
    (folder / "story.yaml").write_text(yaml.safe_dump(story, sort_keys=False, allow_unicode=True))
    pipeline.sync_projects()
    return RedirectResponse(f"/projects/{folder.name}/edit", status_code=303)


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    return templates.TemplateResponse(request, "settings.html", ctx(request, engines=voice.engine_status(),
                                                            models_dir=config.MODELS_DIR))


@app.post("/settings")
def save_settings(monthly_budget_usd: float = Form(0.0), burn_captions: str = Form(""),
                  publish_enabled: str = Form(""), confirm_publish: str = Form("")):
    db.set_setting("monthly_budget_usd", max(0.0, monthly_budget_usd))
    db.set_setting("burn_captions", bool(burn_captions))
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
    return {"status": v["status"], "status_label": v["status_label"], "tone": v["tone"],
            "job": v["job"], "stage_label": v["stage_label"], "video_url": v["video_url"]}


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
        path.write_text(text)
    else:
        path = path.with_name(".check.yaml")
        path.write_text(text)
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


@app.post("/api/projects/{pid}/publish")
def publish(pid: str):
    p = db.row("SELECT * FROM projects WHERE id=?", pid)
    if not p:
        raise HTTPException(404)
    if not db.get_settings().get("publish_enabled"):
        return JSONResponse({"ok": False, "error": "Publishing is switched off in Settings."}, status_code=403)
    if p["status"] != "approved":
        return JSONResponse({"ok": False, "error": "Approve the video first."}, status_code=403)
    return JSONResponse({"ok": False, "error": "YouTube isn't connected yet. Uploading arrives once you connect your channel."},
                        status_code=501)
