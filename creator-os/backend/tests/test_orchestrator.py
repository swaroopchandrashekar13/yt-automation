"""LangGraph orchestrator: control flags, budget auto-pause, and the full
milestone pipeline (small render size, espeak voice) up to and through approval."""
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from creator_os import costs
from creator_os.db import AgentRun, Publication, Run, Topic, Video, session
from creator_os.orchestrator import graph as orch
from creator_os.youtube import client


def _status(run_id):
    with session() as s:
        r = s.get(Run, run_id)
        return r.status, r.current_step, r.error


def _set(run_id, **kw):
    with session() as s:
        r = s.get(Run, run_id)
        for k, v in kw.items():
            setattr(r, k, v)


def test_pause_then_cancel():
    rid = orch.create_run({"topic_slug": "tacoma-narrows-flutter"})
    _set(rid, control="pause")
    # execute() clears control on entry, so set it from a gate hook: pause before the 2nd step
    calls = {"n": 0}
    real_gate = orch._gate

    def gate(state, step):
        calls["n"] += 1
        if calls["n"] == 2:
            _set(rid, control="pause")
        return real_gate(state, step)

    orch._gate = gate
    try:
        assert orch.execute(rid, fresh=True)["status"] == "paused"
        assert _status(rid)[:2] == ("paused", "discover_topic")
        _set(rid, control="cancel")
        calls["n"] = -100
        orch._gate = lambda state, step: (_set(rid, control="cancel"), real_gate(state, step))[1]
        assert orch.execute(rid)["status"] == "cancelled"
    finally:
        orch._gate = real_gate
    with session() as s:  # research never ran
        assert s.query(AgentRun).filter_by(run_id=rid, agent="research").count() == 0


def test_budget_guard_auto_pauses(monkeypatch):
    monkeypatch.setattr(costs, "estimate_video_cost", lambda *a, **k: {"total_usd": 0.5, "assumptions": []})
    rid = orch.create_run({"topic_slug": "tacoma-narrows-flutter"})
    out = orch.execute(rid, fresh=True)
    assert out["status"] == "paused"
    status, step, err = _status(rid)
    assert step == "quality_gate" and "Budget guard" in err
    with session() as s:  # nothing was produced
        assert s.query(AgentRun).filter_by(run_id=rid, agent="voice").count() == 0


def test_route_approval():
    assert orch.route_approval({"approval": {"approved": False}}) == orch.END
    assert orch.route_approval({"approval": {"approved": True}}) == "publish"


def test_rejecting_frees_the_topic(monkeypatch):
    """A rejected video was never published: its topic can be made again and its script isn't 'earlier material'."""
    from langgraph.graph import START, StateGraph

    rid = orch.create_run({"topic_title": "A Bridge"})
    with session() as s:
        s.add(Topic(slug="a-bridge", title="A Bridge", status="produced", run_id=rid))
    g = StateGraph(orch.State)
    g.add_node("await_approval", orch.n_approval)
    g.add_edge(START, "await_approval")
    g.add_conditional_edges("await_approval", orch.route_approval, {orch.END: orch.END, "publish": orch.END})
    app = g.compile(checkpointer=InMemorySaver())
    monkeypatch.setattr(orch, "graph", lambda: app)
    with session() as s:
        s.get(Run, rid).params = {}
    app.invoke({"run_id": rid, "params": {}, "videos": {"long": "v", "shorts": []}}, orch._config(rid))
    assert orch.execute(rid, resume={"approved": False})["status"] == "cancelled"
    assert _status(rid)[:2] == ("cancelled", "rejected")
    with session() as s:
        assert s.query(Topic).filter_by(slug="a-bridge").one().status == "candidate"


@pytest.mark.slow
def test_milestone_pipeline_end_to_end(monkeypatch):
    rid = orch.create_run({"topic_slug": "mars-climate-orbiter-units"})
    out = orch.execute(rid, fresh=True)
    assert out["status"] == "awaiting_approval", _status(rid)

    with session() as s:
        vids = s.query(Video).filter_by(run_id=rid).all()
        long_v = [v for v in vids if v.kind == "long"][0]
        shorts = [v for v in vids if v.kind == "short"]
        assert len(shorts) == 2
        for v in vids:
            assert Path(v.path).exists() and v.qa["passed"], v.qa
            assert v.compliance["passed"], v.compliance
            assert v.metadata_["title"] and v.metadata_["contains_synthetic_media"] is True
            assert not v.approved
        assert Path(long_v.thumbnail_path).exists() and Path(long_v.captions_path).exists()
        assert "Sources" in long_v.metadata_["description"] and "0:00" in long_v.metadata_["description"]
        assert all(s_.metadata_["title"].endswith("#Shorts") for s_ in shorts)
        ids = [long_v.id] + [v.id for v in shorts]
    run_dir = Path(long_v.path).parent
    assert not (run_dir / "narration.wav").exists()  # intermediates cleaned up

    uploads = []
    monkeypatch.setattr(client, "upload_video", lambda vid, path, meta, privacy, publish_at=None, **kw:
                        uploads.append((vid, privacy)) or {"youtube_video_id": f"yt-{vid}"})
    out = orch.execute(rid, resume={"approved": True, "privacy": "public"})
    assert out["status"] == "completed", _status(rid)
    assert [u[0] for u in uploads] == ids
    assert {u[1] for u in uploads} == {"private"}  # calibration mode overrides "public"
    with session() as s:
        assert all(s.get(Video, i).approved for i in ids)
