import importlib

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from studio import config
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    from studio.web import app as appmod
    importlib.reload(appmod)
    with TestClient(appmod.app) as c:
        yield c


def test_pages_load(client):
    for url in ["/", "/?channel=hard-light", "/projects/dyson-trailer", "/projects/dyson-trailer/edit", "/new", "/settings"]:
        assert client.get(url).status_code == 200, url


def test_cannot_approve_before_a_video_exists(client):
    r = client.post("/api/projects/dyson-trailer/review", json={"decision": "approve"})
    assert r.status_code == 409


def test_request_changes_needs_a_note(client):
    assert client.post("/api/projects/dyson-trailer/review", json={"decision": "revise"}).status_code == 422


def test_publishing_is_off_by_default(client):
    r = client.post("/api/projects/dyson-trailer/publish")
    assert r.status_code == 403


def test_publish_needs_both_boxes(client):
    client.post("/settings", data={"monthly_budget_usd": "0", "publish_enabled": "on"})
    assert client.post("/api/projects/dyson-trailer/publish").status_code == 403


def test_settings_toggles_are_saved(client):
    from studio import db
    client.post("/settings", data={"monthly_budget_usd": "0", "burn_captions": "on"})
    s = db.get_settings()
    assert s["burn_captions"] is True and s["make_shorts"] is False and s["music_enabled"] is False
    client.post("/settings", data={"monthly_budget_usd": "0", "make_shorts": "on", "music_enabled": "on"})
    s = db.get_settings()
    assert s["make_shorts"] is True and s["music_enabled"] is True
    page = client.get("/settings").text
    assert "Channel profiles" in page


def test_render_all_queues_only_waiting_stories(client, monkeypatch):
    from studio import db, pipeline
    started = []
    monkeypatch.setattr(pipeline, "start_background", lambda pid: started.append(pid) or 1)
    projects = [p["id"] for p in db.rows("SELECT id, channel FROM projects")]
    assert projects, "the sample projects should be loaded"
    r = client.post("/api/render-all").json()
    assert r["ok"] and set(r["queued"]) | {s["id"] for s in r["skipped"]} <= set(projects)
    assert started == r["queued"] and started
    # one channel only
    started.clear()
    ch = db.row("SELECT channel FROM projects WHERE id=?", projects[0])["channel"]
    r = client.post(f"/api/render-all?channel={ch}").json()
    assert all(db.row("SELECT channel FROM projects WHERE id=?", pid)["channel"] == ch for pid in r["queued"])


def test_status_reports_short_and_queue(client):
    r = client.get("/api/projects/dyson-trailer/status").json()
    for key in ("busy", "short_url", "queue_position", "video_url"):
        assert key in r
