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
