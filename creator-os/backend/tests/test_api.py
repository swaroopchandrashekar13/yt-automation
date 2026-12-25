"""HTTP API (FastAPI TestClient; the background worker is not started here)."""
import pytest
from fastapi.testclient import TestClient

from creator_os.api.main import app

H = {"Authorization": "Bearer test-token"}


@pytest.fixture
def c():
    return TestClient(app)


def test_auth_required(c):
    assert c.get("/api/health").status_code == 200
    assert c.get("/api/overview").status_code == 401
    assert c.get("/api/overview", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert c.get("/api/overview", headers=H).status_code == 200


def test_run_lifecycle_controls(c):
    r = c.post("/api/runs", json={"topic_slug": "tacoma-narrows-flutter"}, headers=H).json()
    rid = r["run_id"]
    assert r["estimate"]["total_usd"] == 0 and r["estimate"]["assumptions"]
    assert c.get(f"/api/runs/{rid}", headers=H).json()["status"] == "queued"
    assert c.post(f"/api/runs/{rid}/pause", headers=H).json()["status"] == "paused"
    assert c.post(f"/api/runs/{rid}/resume", headers=H).json()["status"] == "queued"
    assert c.post(f"/api/runs/{rid}/cancel", headers=H).json()["status"] == "cancelled"
    assert c.post(f"/api/runs/{rid}/resume", headers=H).status_code == 400


def test_approve_needs_youtube_connection(c):
    rid = c.post("/api/runs", json={}, headers=H).json()["run_id"]
    r = c.post(f"/api/runs/{rid}/approve", json={"privacy": "unlisted"}, headers=H)
    assert r.status_code == 400 and "Connect YouTube" in r.json()["detail"]


def test_secrets_are_write_only(c):
    assert c.put("/api/secrets/gemini_api_key", json={"value": "AIza-secret"}, headers=H).json() == {"name": "gemini_api_key", "configured": True}
    body = c.get("/api/settings", headers=H).text
    assert "AIza-secret" not in body and "gemini_api_key" in body
    assert c.put("/api/secrets/aws_root_password", json={"value": "x"}, headers=H).status_code == 400
    assert c.put("/api/secrets/gemini_api_key", json={"value": ""}, headers=H).json()["configured"] is False


def test_schedule_validation_and_default_off(c):
    sch = c.get("/api/schedule", headers=H).json()
    assert sch["enabled"] is False
    sch["jobs"]["analytics"]["cron"] = "not a cron"
    assert c.put("/api/schedule", json=sch, headers=H).status_code == 400


def test_catalogue_endpoints(c):
    agents = c.get("/api/agents", headers=H).json()
    assert any(a["name"] == "niche_discovery" and a["status"] == "planned" for a in agents)
    topics = c.get("/api/topics", headers=H).json()
    assert len(topics["candidates"]) == 4  # the seed packs: cholera map, Mars orbiter, Tacoma Narrows, Vajont
    assert c.get("/api/costs", headers=H).json()["paid_calls_enabled"] is False
    assert c.get("/api/youtube/status", headers=H).json()["connected"] is False
    assert c.post("/api/youtube/connect", headers=H).status_code == 400  # no OAuth client file yet


def test_runs_and_uploads_carry_titles(c):
    """The dashboard shows names and upload times, not ids."""
    from creator_os.db import Publication, Run, Video, session

    rid = c.post("/api/runs", json={"topic_title": "Why the Test Bridge Fell"}, headers=H).json()["run_id"]
    title = lambda: next(r["title"] for r in c.get("/api/runs", headers=H).json() if r["id"] == rid)  # noqa: E731
    assert title() == "Why the Test Bridge Fell"
    with session() as s:
        v = Video(run_id=rid, topic_id="tp_ux", path="x.mp4", kind="long", metadata_={"title": "It Fell: The Test Bridge"})
        s.add(v)
        s.flush()
        vid = v.id
        s.add(Publication(video_id=vid, idempotency_key=f"ux-{vid}", status="uploaded", privacy="public"))
    assert title() == "It Fell: The Test Bridge"
    p = next(p for p in c.get("/api/publications", headers=H).json() if p["video_id"] == vid)
    assert p["title"] == "It Fell: The Test Bridge" and p["kind"] == "long" and p["run_id"] == rid and p["updated_at"]
    with session() as s:  # leave nothing behind for tests that count uploads
        s.query(Publication).filter_by(video_id=vid).delete()
        s.query(Video).filter_by(id=vid).delete()
        s.query(Run).filter_by(id=rid).delete()
