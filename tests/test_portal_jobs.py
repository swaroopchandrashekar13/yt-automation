import json
import time
from uuid import uuid4

import pytest

from studio import config, creator_api, db, portal_jobs as jobs
from studio.youtube import upload


def new_job():
    return {"id": str(uuid4()), "topic": "A factory", "angle": "", "channel": "hard-light",
            "routing": {"mode":"split", "primary":"codex"}, "approvals": {}}


def test_progress_and_approval_gate(monkeypatch):
    job = new_job()
    commands = {"paused":True, "jobs":[job]}
    captures = []
    def call(method, path, fields):
        assert path == "/api/studio/runs" and fields["profile"]["slug"] == job["channel"]
        captures.append(fields)
        return {"run_id":"test"}
    monkeypatch.setattr(creator_api, "call", call)
    monkeypatch.setattr(creator_api, "run", lambda rid: {"status":"completed"})
    monkeypatch.setattr(jobs.voice, "pick_engine", lambda name: name)
    monkeypatch.setattr(jobs.production, "_import", lambda it, ch: it["portal_project"])
    monkeypatch.setattr(jobs.pipeline, "check", lambda pid: [])
    monkeypatch.setattr(jobs.pipeline, "start_background", lambda pid: 4)
    monkeypatch.setattr(db, "latest_job", lambda pid: {"status":"done"})
    jobs.advance(commands)
    assert not jobs.reports()
    commands["paused"] = False
    jobs.advance(commands)
    assert jobs.reports()[0]["state"] == "writing"
    jobs.advance(commands)
    report = jobs.reports()[0]
    assert report["state"] == "rendering" and len(captures) == 1
    pid = report["project"]
    with pytest.raises(upload.UploadError):
        upload.upload_project(pid)
    directory = config.OUTPUT_DIR / pid
    directory.mkdir()
    (directory / "metadata.json").write_text(json.dumps({"title":"The film"}))
    (directory / f"{pid}.mp4").write_bytes(b"video")
    (directory / "captions.srt").write_bytes(b"caps")
    channel_id = "UC" + "b"*22
    who = {"id":channel_id}
    monkeypatch.setattr(jobs.auth, "status", lambda: {"hard-light":{"identity":who}})
    monkeypatch.setattr(jobs.auth, "client", lambda slug: object())
    monkeypatch.setattr(jobs.auth, "whoami", lambda yt: who)
    monkeypatch.setattr(jobs.auth, "check_identity", lambda *args: None)
    monkeypatch.setattr(jobs.quota, "ensure", lambda *args: None)
    uploaded = []
    def send(yt, project, channel, identity, file, sleep, say):
        assert file["meta"]["altered_content"] is False
        assert file["video"].read_bytes() == b"video"
        uploaded.append(project)
        return {"youtube_video_id":"abcdefghijk"}
    monkeypatch.setattr(upload, "_upload_one", send)
    jobs.advance(commands)
    first = jobs.reports()[0]
    assert first["state"] == "review" and not uploaded
    grant = {"digest":first["packages"][0]["digest"], "expires":time.time()+600,
             "made_for_kids":False, "altered_content":False}
    job["approvals"]["main"] = grant
    (directory / "captions.srt").write_bytes(b"edited")
    jobs.advance(commands)
    assert not uploaded
    grant["digest"] = jobs.reports()[0]["packages"][0]["digest"]
    jobs.advance(commands)
    jobs.advance(commands)
    assert uploaded == [pid] and jobs.reports()[0]["state"] == "complete"
    jobs.advance({"paused":False, "jobs":[]})
    assert not jobs.reports()


def test_uncertain_upload_and_expiry():
    data = new_job()
    package = {"key":"short", "digest":"c"*64}
    approval = {"digest":"c"*64, "expires":0, "made_for_kids":False, "altered_content":True}
    with pytest.raises(jobs.Hold):
        jobs._claim(data, package, approval)
    approval["expires"] = time.time()+200
    jobs._claim(data, package, approval)
    with pytest.raises(jobs.Hold):
        jobs._claim(data, package, approval)
