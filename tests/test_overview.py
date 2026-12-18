"""The consolidated view: every channel's videos in one list, their stage, and where to watch the ones on YouTube.
Fatal Flaws is read from Creator OS with GET requests only."""
import importlib

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

RUNS = [
    {"id": "r-script", "title": "Studio script", "status": "completed", "current_step": "script", "params": {"stop_after": "script"}},
    {"id": "r-run", "title": "The Ballad of Overreach", "status": "running", "current_step": "voice", "params": {},
     "created_at": "2026-12-17T08:00:00Z"},
    {"id": "r-ask", "title": "A Waiting Fall", "status": "awaiting_approval", "current_step": "approval", "params": {}},
    {"id": "r-bad", "title": "Broken One", "status": "failed", "current_step": "edit_video", "error": "GPU gone", "params": {}},
    {"id": "r-out", "title": "Hubris at Sea", "status": "completed", "current_step": "publish", "params": {}},
    {"id": "r-gone", "title": "Cancelled", "status": "cancelled", "params": {}},
]
PUBS = [
    {"run_id": "r-out", "kind": "short", "youtube_video_id": "shortAAAAA1", "privacy": "public", "status": "uploaded",
     "title": "Hubris at Sea", "updated_at": "2026-12-16T10:00:00Z"},
    {"run_id": "r-out", "kind": "long", "youtube_video_id": "longBBBBBB2", "privacy": "unlisted", "status": "uploaded",
     "title": "Hubris at Sea", "updated_at": "2026-12-16T09:00:00Z"},
    {"run_id": "r-old", "kind": "long", "youtube_video_id": "oldCCCCCCC3", "privacy": "public", "status": "uploaded",
     "title": "An Older One", "updated_at": "2026-11-01T09:00:00Z"},
    {"run_id": "r-script", "kind": "long", "youtube_video_id": "nopeDDDDDD4", "privacy": "public", "status": "uploaded"},
    {"run_id": "r-ask", "kind": "long", "youtube_video_id": "bad id<script>", "privacy": "public", "status": "uploaded"},
]


@pytest.fixture()
def creator(monkeypatch):
    """A pretend Creator OS. Every request it gets is written down."""
    from studio import creator_api
    asked = []

    def call(method, path, body=None, timeout=20):
        asked.append((method, path))
        if path.startswith("/api/runs"):
            return RUNS
        if path == "/api/publications":
            return PUBS
        raise AssertionError(path)
    monkeypatch.setattr(creator_api, "call", call)
    return asked


@pytest.fixture()
def down(monkeypatch):
    from studio import creator_api

    def call(*a, **k):
        raise creator_api.Unavailable("Creator OS isn't answering.")
    monkeypatch.setattr(creator_api, "call", call)


def start(channel="hard-light", **fields):
    from studio import production as p
    i = p.items("channel=? AND status='waiting'", channel)[0]["id"]
    p.start_item(i, "Started")
    p.update(i, **fields)
    return i


def upload(project, channel, video_id, privacy, when):
    from studio import db
    db.execute("INSERT INTO uploads (project_id, channel, format, file_sha256, status, youtube_video_id, privacy, started_at, "
               "finished_at) VALUES (?, ?, 'main', 'x', 'uploaded', ?, ?, ?, ?)", project, channel, video_id, privacy, when, when)


def by_key(o):
    return {v["key"]: v for v in o["videos"]}


def test_fatal_flaws_is_read_with_get_requests_only(creator):
    from studio import overview
    o = overview.overview()
    assert creator and all(method == "GET" for method, _ in creator)
    ff = [v for v in o["videos"] if v["channel"] == "fatal-flaws"]
    keys = {v["key"]: v for v in ff}
    assert set(keys) == {"ff-r-run", "ff-r-ask", "ff-r-bad", "ff-r-out", "ff-r-old"}   # no script runs, nothing cancelled
    assert keys["ff-r-run"]["state"] == "in_production" and keys["ff-r-run"]["stage"] == "voice"
    assert keys["ff-r-ask"]["state"] == "review" and keys["ff-r-ask"]["links"] == []      # an id that isn't YouTube's is dropped
    assert keys["ff-r-bad"]["state"] == "failed" and keys["ff-r-bad"]["where"] == "Failed at render"
    out = keys["ff-r-out"]
    assert out["state"] == "out" and [x["kind"] for x in out["links"]] == ["Video", "Short"]
    assert out["links"][0]["watch"] == "https://www.youtube.com/watch?v=longBBBBBB2" and out["links"][0]["privacy"] == "unlisted"
    assert out["links"][1]["watch"] == "https://www.youtube.com/shorts/shortAAAAA1"
    assert keys["ff-r-old"]["state"] == "out" and keys["ff-r-old"]["title"] == "An Older One"
    assert all(v["external"] and v["made_in"] == "Creator OS" for v in ff)
    card = next(c for c in o["channels"] if c["slug"] == "fatal-flaws")
    assert card["counts"]["on_youtube"] == 2 and card["counts"]["public"] == 2 and not card["offline"]
    assert o["creator_os"] == "online"


def test_fatal_flaws_card_says_so_when_creator_os_is_off(down):
    from studio import overview
    o = overview.overview()
    card = next(c for c in o["channels"] if c["slug"] == "fatal-flaws")
    assert card["offline"] and o["creator_os"] == "offline"
    assert not [v for v in o["videos"] if v["channel"] == "fatal-flaws"]


def test_studio_videos_from_the_queue_and_by_hand(down):
    from studio import db, overview, production as p
    p.summary()
    run = start("hard-light", stage="render")
    bad = start("fortune-and-folly", stage="voice", status="failed")
    done = start("the-unseen-years", stage="upload", status="uploaded", project_id="tuy-one")
    db.upsert_project("tuy-one", "the-unseen-years", "One", "x")
    upload("tuy-one", "the-unseen-years", "abcdefghijk", "private", "2026-12-17T10:00:00Z")
    db.upsert_project("hl-pilot", "hard-light", "The Pilot", "x")
    upload("hl-pilot", "hard-light", "pilotPILOT1", "public", "2026-12-01T10:00:00Z")
    db.upsert_project("ff-story", "fortune-and-folly", "Only Written", "x")
    v = by_key(overview.overview())
    assert v[f"q{run}"]["state"] == "in_production" and v[f"q{run}"]["stage_name"] == "Render"
    assert v[f"q{bad}"]["state"] == "failed"
    review = v[f"q{done}"]
    assert review["state"] == "review" and review["on_youtube"] and review["links"][0]["studio"].endswith("/abcdefghijk/edit")
    assert v["phl-pilot"]["state"] == "out" and v["phl-pilot"]["links"][0]["privacy"] == "public"
    assert v["pff-story"]["state"] == "idle"
    assert "ptuy-one" not in v                                        # in the queue already, so listed once
    order = [x["state"] for x in overview.overview()["videos"]]
    assert order.index("failed") < order.index("review") < order.index("in_production") < order.index("out") < order.index("queued")


def test_reviewed_videos_stay_on_the_list(down):
    from studio import overview, production as p
    p.summary()
    i = start("hard-light", stage="upload", status="reviewed")
    v = by_key(overview.overview())[f"q{i}"]
    assert v["state"] == "out" and v["where"] == "Reviewed"


def test_a_blocked_channel_never_shows_as_a_studio_channel(down, monkeypatch):
    from studio import config, overview
    real = config.is_blocked
    monkeypatch.setattr(config, "is_blocked", lambda handle: handle == "@hardlight" or real(handle))
    hl = config.load_channels()["hard-light"].handle
    monkeypatch.setattr(config, "is_blocked", lambda handle: handle == hl or real(handle))
    o = overview.overview()
    assert "hard-light" not in [c["slug"] for c in o["channels"] if not c["external"]]
    assert not [v for v in o["videos"] if v["channel"] == "hard-light"]


def test_links_only_for_youtube_ids():
    from studio.overview import link
    assert link(None, "main", "public") is None
    assert link("javascript:x", "main", "public") is None
    assert link('x" onmouseover="y', "short", None) is None
    assert link("dQw4w9WgXcQ", "main", None)["privacy"] == "private"


def test_overview_api_and_page(creator, tmp_path, monkeypatch):
    from studio import production
    monkeypatch.setattr(production.Runner, "start", lambda self: None)
    from studio.web import app as appmod
    importlib.reload(appmod)
    with TestClient(appmod.app) as web:
        o = web.get("/api/overview").json()
        assert {c["slug"] for c in o["channels"]} >= {"the-unseen-years", "hard-light", "fortune-and-folly", "fatal-flaws"}
        assert "problem" in o and o["total"]["on_youtube"] == 2
        page = web.get("/").text
        assert "https://www.youtube.com/watch?v=longBBBBBB2" in page and "Unlisted" in page
        assert "bad id" not in page
        assert "Open Creator OS" in page
        # nothing on a Fatal Flaws row can change it from here
        row = page[page.index('id="video-ff-r-out"'):]
        row = row[:row.index("</details>")]
        assert "data-post" not in row
    assert all(method == "GET" for method, _ in creator)


def test_a_studio_video_and_a_fatal_flaws_video_at_the_same_stage(creator):
    """Sorting them side by side used to compare a number with text and stop the front page from loading."""
    from studio import overview, production as p
    p.summary()
    start("hard-light", stage="voice")                            # the Fatal Flaws run "r-run" is at voice too
    assert p.summary()["videos"] and overview.overview()["videos"]
