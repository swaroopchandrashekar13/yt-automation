"""Laptop endpoints for one owner. The portal never receives paths or OAuth material."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from ..db import Publication, Run, Video, session
from ..providers.studio_route import Route, safe_settings
from ..youtube import client

router = APIRouter(prefix="/api/studio")
_lock = threading.Lock()


class Brief(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    topic: str = Field(min_length=3, max_length=150)
    angle: str = Field("", max_length=300)
    channel: Literal["the-unseen-years", "fortune-and-folly", "hard-light", "fatal-flaws"]
    profile: dict | None = None
    routing: Route


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    made_for_kids: StrictBool
    altered_content: StrictBool
    expires: int


@router.post("/runs")
def start(brief: Brief):
    from .main import create_run

    if not safe_settings():
        raise HTTPException(409, "Disable paid calls and extra CLI flags. Enable subscription-only mode.")
    params = {"topic_title": brief.topic, "topic_angle": brief.angle, "client_ref": f"portal-{brief.id}",
              "visuals": "motion_graphics"}
    if brief.channel != "fatal-flaws":
        if not brief.profile:
            raise HTTPException(400, "Studio channel profile required")
        params.update(channel=brief.profile, stop_after="script")
    with _lock:
        return create_run(params, brief.routing.model_dump())


def _channel():
    yt = client.youtube()
    info = client.guard_channel(yt)
    if info.get("handle", "").lower().lstrip("@") != "fatalflawsdocs" or not re.fullmatch(r"UC[\w-]{22}", info["id"]):
        raise HTTPException(409, "Connect Fatal Flaws in Creator OS.")
    return yt, info["id"]


def _package(v, channel_id, directory=None):
    paths, hashes = {}, {}
    for kind, path in (("video", v.path), ("thumbnail", v.thumbnail_path), ("captions", v.captions_path)):
        if not path:
            continue
        if directory:
            path = shutil.copyfile(path, Path(directory) / (kind + Path(path).suffix))
        paths[kind] = str(path)
        with open(path, "rb") as media:
            hashes[kind] = hashlib.file_digest(media, "sha256").hexdigest()
    data = [v.id, channel_id, "private", hashes, v.metadata_]
    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return {"key": v.id, "title": v.metadata_["title"][:200], "channel_id": channel_id, "format": v.kind,
            "digest": digest}, paths


def _videos(db, run_id):
    run = db.get(Run, run_id)
    if not run or "studio_route" not in run.params or run.params.get("channel") or run.status not in ("awaiting_approval", "completed"):
        raise HTTPException(409, "No reviewable Fatal Flaws run")
    videos = db.query(Video).filter_by(run_id=run_id).order_by(Video.created_at).all()
    if not videos or not all(v.qa.get("passed") and v.compliance.get("passed") for v in videos):
        raise HTTPException(409, "Every video must pass QA and compliance.")
    return videos


@router.get("/runs/{run_id}/packages")
def packages(run_id: str):
    with session() as db:
        videos = _videos(db, run_id)
        _, destination = _channel()
        out = []
        for v in videos:
            package, _ = _package(v, destination)
            pub = db.query(Publication).filter_by(video_id=v.id, status="uploaded").first()
            package["youtube_id"] = pub.youtube_video_id if pub else None
            out.append(package)
        return out


@router.post("/runs/{run_id}/upload")
def upload(run_id: str, approval: Approval):
    with _lock, tempfile.TemporaryDirectory(prefix="approved-") as temp:
        with session() as db:
            videos = _videos(db, run_id)
            v = next((v for v in videos if v.id == approval.key), None)
            if not v or v.approved:
                raise HTTPException(409, "Unknown or already claimed video")
            yt, destination = _channel()
            package, paths = _package(v, destination, temp)
            if package["digest"] != approval.digest or not time.time() < approval.expires <= time.time()+905:
                raise HTTPException(409, "Package changed or approval expired")
            meta = dict(v.metadata_, made_for_kids=approval.made_for_kids, altered_content=approval.altered_content)
            v.approved = True  # committed before external I/O, never auto-repeat an uncertain upload
        result = client.upload_video(approval.key, paths["video"], meta, "private", thumbnail=paths.get("thumbnail"),
                                     captions=paths.get("captions"), yt=yt)
        with session() as db:
            db.get(Video, approval.key).status = "uploaded"
            if all(v.status == "uploaded" for v in _videos(db, run_id)):
                db.get(Run, run_id).status = "completed"
        return {"youtube_id": result["youtube_video_id"]}
