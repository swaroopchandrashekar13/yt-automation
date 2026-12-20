"""One laptop executes a bounded queue of owner requests on outbound sync.

A job survives restarts. Only send the presentation fields to the portal.
An uncertain insert is never retried automatically, even after restart.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path
from uuid import UUID

from . import config, creator_api, db, pipeline, production
from .stages import voice
from .youtube import auth, quota, upload

log = logging.getLogger(__name__)
_lock = threading.Lock()
_FF = "fatal-flaws"


class Hold(Exception):
    """Safe, owner-facing guidance with no local paths, tokens or raw provider errors."""


def _read(job):
    key = str(UUID(job["id"]))
    row = db.row("SELECT record FROM portal_jobs WHERE id=?", key)
    if row:
        data = json.loads(row["record"])
        if data["channel"] != job["channel"] or data["topic"] != job["topic"]:
            raise ValueError("The request changed")
        return data
    return {"id": key, "channel": job["channel"], "topic": job["topic"], "packages": []}


def _save(data, state, stage):
    data.update(state=state, stage=stage[:180])
    db.execute("INSERT INTO portal_jobs(id,record) VALUES(?,?) ON CONFLICT(id) DO UPDATE SET record=excluded.record",
               data["id"], json.dumps(data))


def reports():
    rows = db.rows("SELECT record FROM portal_jobs WHERE json_extract(record,'$.sent') IS NULL ORDER BY rowid DESC LIMIT 50")
    return [{k: r[k] for k in ("id", "state", "stage", "project", "packages") if k in r}
            for r in (json.loads(row["record"]) for row in rows)]


def _manifest(pid, f, channel, destination):
    body = upload.build_body(f["meta"], channel)
    hashes = {k: upload.sha256(f[k]) for k in ("video", "thumbnail", "captions") if f.get(k)}
    f["sha"] = hashes["video"]
    fingerprint = [pid, channel.slug, destination, f["format"], hashes, body, f["meta"]]
    digest = hashlib.sha256(json.dumps(fingerprint, sort_keys=True).encode()).hexdigest()
    return {"key": f["format"], "title": body["snippet"]["title"], "channel_id": destination,
            "format": "long" if f["format"] == "main" else "short", "digest": digest,
            "youtube_id": upload._done(pid, f).get("youtube_video_id")}


def _files(pid):
    root = (config.OUTPUT_DIR / pid).resolve()
    files = upload._files(pid)
    if not files or any(not f[k].resolve().is_relative_to(root) for f in files
                        for k in ("video", "thumbnail", "captions") if f.get(k)):
        raise Hold("Check the rendered files on your laptop.")
    return files


def _packages(data):
    if data["channel"] == _FF:
        return creator_api.call("GET", f"/api/studio/runs/{data['run']}/packages", timeout=300)
    ch = production._channel(data["channel"])
    identity = auth.status()[ch.slug].get("identity") or {}
    if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", identity.get("id", "")):
        raise Hold(f"Connect {ch.handle} in the laptop studio, then return here to approve.")
    return [_manifest(data["project"], f, ch, identity["id"]) for f in _files(data["project"])]


def _claim(data, package, grant):
    if not time.time() < grant["expires"] <= time.time()+905 or grant["digest"] != package["digest"]:
        raise Hold("Review again. This approval expired or the package changed.")
    if any(type(grant.get(k)) is not bool for k in ("altered_content", "made_for_kids")):
        raise Hold("Confirm both audience and disclosure.")
    with db.connect() as con:
        claimed = con.execute("INSERT OR IGNORE INTO portal_claims VALUES(?,?,?,?)",
                              (data["id"], package["key"], package["digest"], db.now())).rowcount
    if not claimed:
        raise Hold("A previous attempt may have succeeded. Check YouTube Studio before taking any action.")


def _send(data, package, grant):
    if data["channel"] == _FF:
        _claim(data, package, grant)
        reply = creator_api.call("POST", f"/api/studio/runs/{data['run']}/upload",
                                 {"key": package["key"], **grant}, timeout=7200)
        return reply["youtube_id"]

    pid = data["project"]
    ch = production._channel(data["channel"])
    with upload._one_at_a_time, tempfile.TemporaryDirectory(prefix="studio-approved-") as directory:
        yt = auth.client(ch.slug)
        identity = auth.whoami(yt)
        auth.check_identity(ch, identity)
        if identity["id"] != package["channel_id"]:
            raise Hold("The connected YouTube channel changed. Review the destination.")
        f = next(f for f in _files(pid) if f["format"] == package["key"])
        # Copy and hash the exact bytes handed to the uploader, including sidecars.
        for k in ("video", "thumbnail", "captions"):
            if f.get(k):
                f[k] = Path(shutil.copyfile(f[k], Path(directory) / (k + f[k].suffix)))
        current = _manifest(pid, f, ch, identity["id"])
        if current != package or current.get("youtube_id"):
            raise Hold("The rendered package changed. Review it again.")
        quota.ensure(1, quota.upload_cost(bool(f["thumbnail"]), bool(f["captions"])))
        _claim(data, current, grant)
        f["meta"].update(made_for_kids=grant["made_for_kids"], altered_content=grant["altered_content"])
        return upload._upload_one(yt, pid, ch, identity, f, time.sleep, log.info)["youtube_video_id"]


def _review(job, data):
    packages = _packages(data)
    if not packages:
        raise Hold("Waiting for final video files.")
    data["packages"] = packages
    for p in packages:
        if p.get("youtube_id"):
            continue
        if db.row("SELECT 1 FROM portal_claims WHERE job_id=? AND package=?", data["id"], p["key"]):
            raise Hold("Upload outcome uncertain. Check YouTube Studio. Automatic retries are disabled.")
        grant = job.get("approvals", {}).get(p["key"])
        if grant and grant.get("digest") == p["digest"] and grant.get("expires", 0) > time.time():
            _save(data, "uploading", "Sending one approved video as Private")
            p["youtube_id"] = _send(data, p, grant)
            break
    if all(p.get("youtube_id") for p in packages):
        _save(data, "complete", "Private on YouTube. Release manually in Studio.")
    else:
        _save(data, "review", "Review each file and approve separately")


def _advance(job, data):
    ff = data["channel"] == _FF
    channel = None if ff else production._channel(data["channel"])
    if data.get("finished"):
        if (data.get("state") == "review" and not job.get("approvals")
                and time.time()-data.get("refreshed", 0) < 300):
            return
        data["refreshed"] = time.time()
        return _review(job, data)
    if not data.get("run"):
        fields = {k: job[k] for k in ("id", "topic", "angle", "channel", "routing")}
        if channel:
            fields["profile"] = production.channel_brief(channel)
        response = creator_api.call("POST", "/api/studio/runs", fields)
        data["run"] = response["run_id"]
        if ff:
            data["project"] = data["run"]
        return _save(data, "writing", "Queued in Creator OS")
    if not data.get("render"):
        run = creator_api.run(data["run"])
        status = run["status"]
        if status in ("failed", "cancelled", "paused", "awaiting_script"):
            raise Hold(f"Creator OS is {status.replace('_', ' ')}. Review the run on your laptop.")
        if ff and status == "awaiting_approval":
            data["finished"] = True
            return _review(job, data)
        if status != "completed" or ff:
            step = run.get("current_step") or status
            state = "rendering" if step in ("voice", "render_scenes", "edit_video", "shorts", "video_qa", "compliance") else "writing"
            return _save(data, state, "Creator OS · " + step.replace("_", " ").capitalize())
        if channel.voice.get("engine", "kokoro") == "kokoro" and voice.pick_engine("kokoro") != "kokoro":
            raise Hold("Install the Kokoro voice on the laptop before rendering.")
        project = "portal-" + UUID(data["id"]).hex
        data["project"] = production._import({"portal_project": project, "run_id": data["run"],
                                               "channel": channel.slug}, channel)
        if any(i["level"] == "error" for i in pipeline.check(project)):
            raise Hold("Check the imported story on the laptop before rendering.")
        data["render"] = pipeline.start_background(project)
        return _save(data, "rendering", "Narration and visuals")
    latest = db.latest_job(data["project"])
    if not latest or latest["status"] == "failed":
        raise Hold("Inspect the render log on your laptop and rerender the project.")
    if latest["status"] != "done":
        return _save(data, "rendering", (latest["stage"] or "Rendering").capitalize())
    data["finished"] = True
    _review(job, data)


def advance(commands):
    with _lock:
        jobs = commands["jobs"]
        active = {str(UUID(j["id"])) for j in jobs}
        # A full reply acknowledges completed reports and removes cancelled work.
        for report in reports():
            if report["id"] not in active:
                db.execute("UPDATE portal_jobs SET record=json_set(record,'$.sent',1) WHERE id=?", report["id"])
        if commands.get("paused") is not False:
            return
        started = False
        for job in reversed(jobs):
            data = _read(job)
            if data.get("state") == "complete":
                continue
            if not data.get("run"):
                if started:
                    continue
                started = True
            try:
                _advance(job, data)
            except Hold as exc:
                _save(data, "blocked", str(exc))
            except creator_api.Unavailable:
                _save(data, "blocked", "Start Creator OS on your laptop. The studio will reconnect.")
            except creator_api.Refused:
                _save(data, "blocked", "Check the Creator OS run, subscription settings and YouTube connection.")
            except Exception:
                log.exception("Local production failed for %s", data["id"])
                _save(data, "blocked", "Check the laptop studio log. No uncertain upload will be retried.")
