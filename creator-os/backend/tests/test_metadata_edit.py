"""Owner edits to title, summary, tags and thumbnail before approval."""
import pytest
from fastapi.testclient import TestClient

from creator_os.agents import distribution
from creator_os.agents.common import run_dir
from creator_os.api.main import app
from creator_os.db import Run, Video, session
from creator_os.orchestrator import graph as orch

H = {"Authorization": "Bearer test-token"}
DESC = "Old summary.\n\nChapters\n0:00 Intro\n\nSources\n- NASA: https://nasa.gov\n\n" + distribution.DISCLOSURE


@pytest.fixture
def videos(monkeypatch):
    with session() as s:
        r = Run(params={}, status="awaiting_approval")
        s.add(r)
        s.flush()
        long_v = Video(run_id=r.id, topic_id="top_1", kind="long", path="long.mp4", thumbnail_path="thumb_a.jpg",
                       metadata_={"title": "Old title", "description": DESC, "tags": ["a"], "contains_synthetic_media": True})
        s.add(long_v)
        s.flush()
        short_v = Video(run_id=r.id, topic_id="top_1", kind="short", path="s.mp4", parent_id=long_v.id,
                        metadata_={"title": "Old short #Shorts", "description": "Hook.\n\nFrom our full video: Old title\n\nSources\n- x\n\n" + distribution.DISCLOSURE,
                                   "tags": [], "contains_synthetic_media": True})
        s.add(short_v)
        s.flush()
        ids = (r.id, long_v.id, short_v.id)
    thumbs = run_dir(ids[0]) / "thumbnails"
    thumbs.mkdir(parents=True, exist_ok=True)
    (thumbs / "thumb_b.jpg").write_bytes(b"jpg")
    monkeypatch.setattr(orch, "run_state", lambda rid: {"values": {"fact_check": {"verified_path": "verified.json"}}})
    checked = []
    monkeypatch.setattr(distribution.ComplianceAgent, "run",
                        lambda self, p, rid: checked.append(p["metadata"]) or distribution.ComplianceOut(passed=True, checks=[]))
    return ids, checked


def test_edit_keeps_disclosure_and_sources_and_reruns_compliance(videos):
    (rid, long_id, short_id), checked = videos
    c = TestClient(app)
    r = c.put(f"/api/videos/{long_id}/metadata", headers=H, json={
        "title": "How a Unit Mix-Up Destroyed a NASA Mars Probe", "summary": "New hook summary.",
        "tags": ["mars climate orbiter", "nasa"], "thumbnail": "thumb_b.jpg"}).json()
    md = r["metadata"]
    assert md["title"] == "How a Unit Mix-Up Destroyed a NASA Mars Probe" and md["tags"] == ["mars climate orbiter", "nasa"]
    assert md["description"].startswith("New hook summary.\n\nChapters") and "Sources" in md["description"]
    assert md["description"].endswith(distribution.DISCLOSURE) and r["thumbnail"] == "thumb_b.jpg"
    assert checked == [md] and r["compliance"]["passed"]
    with session() as s:
        assert s.get(Video, long_id).thumbnail_path.endswith("thumb_b.jpg")
        assert "From our full video: How a Unit Mix-Up Destroyed a NASA Mars Probe" in s.get(Video, short_id).metadata_["description"]
    # Shorts keep their #Shorts tag
    r = c.put(f"/api/videos/{short_id}/metadata", headers=H, json={"title": "Pounds vs newtons"}).json()
    assert r["metadata"]["title"] == "Pounds vs newtons #Shorts"


def test_bad_edits_are_rejected_and_nothing_changes(videos):
    (rid, long_id, short_id), _ = videos
    c = TestClient(app)
    r = c.put(f"/api/videos/{long_id}/metadata", headers=H, json={"title": "SHOCKING <NASA> fail", "thumbnail": "nope.jpg"})
    assert r.status_code == 422
    errs = " | ".join(r.json()["errors"])
    assert "< or >" in errs and "unknown thumbnail 'nope.jpg'" in errs
    assert c.put(f"/api/videos/{long_id}/metadata", headers=H, json={"title": "A shocking story"}).json()["errors"][0].startswith("title uses sensational")
    assert c.put(f"/api/videos/{short_id}/metadata", headers=H, json={"thumbnail": "thumb_b.jpg"}).status_code == 422
    with session() as s:
        assert s.get(Video, long_id).metadata_["title"] == "Old title"
        s.get(Run, rid).status = "completed"
    assert c.put(f"/api/videos/{long_id}/metadata", headers=H, json={"title": "x"}).status_code == 409
    assert c.put(f"/api/videos/{long_id}/metadata", json={"title": "x"}).status_code == 401
