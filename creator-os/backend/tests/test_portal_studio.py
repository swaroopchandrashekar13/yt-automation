import time
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from creator_os.api import main, studio
from creator_os.db import Run, Video, session
from creator_os.logging_setup import agent_ctx, run_ctx
from creator_os.providers.llm import LLMChain
from creator_os.providers.studio_route import Route


def test_split_cli_chain_and_idempotence(monkeypatch):
    def enqueue(params):
        with session() as db:
            db.add(Run(id="pilot", params=params))
        return "pilot"
    monkeypatch.setattr(main.worker, "enqueue", enqueue)
    brief = studio.Brief(id=uuid4(), channel="hard-light", profile={"name":"Hard Light"},
                         topic="A title", routing={"codex_model":"example"})
    assert studio.start(brief)["run_id"] == "pilot"
    assert studio.start(brief)["existing"]
    with session() as db:
        params = db.get(Run, "pilot").params
        assert params["visuals"] == "motion_graphics" and params["stop_after"] == "script"
    rt = run_ctx.set("pilot")
    at = agent_ctx.set("research")
    try:
        providers = LLMChain("offline").providers
        assert [p.name for p in providers] == ["codex", "claude_code"]
        assert providers[0]._model("fast") == "example"
        agent_ctx.set("scriptwriter")
        assert [p.name for p in LLMChain().providers] == ["claude_code", "codex"]
    finally:
        agent_ctx.reset(at)
        run_ctx.reset(rt)
    with pytest.raises(ValidationError):
        Route(codex_model="--unsafe")


def test_fatal_flaws_exact_private_upload(tmp_path, monkeypatch):
    path = tmp_path / "film.mp4"
    path.write_bytes(b"pilot")
    monkeypatch.setattr(studio, "_channel", lambda: (object(), "UC"+"a"*22))
    calls = []
    def upload(vid, file, meta, privacy, **kwargs):
        from pathlib import Path
        assert Path(file).read_bytes() == b"pilot" and privacy == "private"
        assert meta["made_for_kids"] is False and meta["altered_content"] is True
        calls.append(vid)
        return {"youtube_video_id":"abcdefghijk"}
    monkeypatch.setattr(studio.client, "upload_video", upload)
    with session() as db:
        db.add(Run(id="pilot", params={"studio_route":{}}, status="awaiting_approval"))
        for vid in ("a", "b"):
            db.add(Video(id=vid, run_id="pilot", topic_id="topic", path=str(path), metadata_={"title":"Film"},
                         qa={"passed":True}, compliance={"passed":True}))
    package = studio.packages("pilot")[0]
    approval = studio.Approval(key=package["key"], digest=package["digest"], expires=int(time.time())+500,
                               made_for_kids=False, altered_content=True)
    with pytest.raises(HTTPException):
        studio.upload("pilot", approval.model_copy(update={"expires":0}))
    path.write_bytes(b"changed")
    with pytest.raises(HTTPException):
        studio.upload("pilot", approval)
    path.write_bytes(b"pilot")
    studio.upload("pilot", approval)
    with pytest.raises(HTTPException):
        studio.upload("pilot", approval)
    assert calls == [package["key"]]
