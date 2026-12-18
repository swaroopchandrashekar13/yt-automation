"""The front page: numbers, video rows, closed sections, the buttons, and who may open it."""
import asyncio
import importlib
import re

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

SECTIONS = ("errors", "next", "scripts", "uploads", "costs", "log", "settings")


@pytest.fixture()
def web(tmp_path, monkeypatch):
    from studio import config, creator_api, production
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "SECRETS_DIR", tmp_path / "secrets")

    def down(*a, **k):
        raise creator_api.Unavailable("Creator OS isn't answering at http://127.0.0.1:8010.")
    monkeypatch.setattr(creator_api, "call", down)
    monkeypatch.setattr(production.Runner, "start", lambda self: None)     # the tests press the buttons, nothing runs
    from studio.web import app as appmod
    importlib.reload(appmod)
    with TestClient(appmod.app) as c:
        yield c


def video(channel="hard-light", **fields):
    from studio import production as p
    i = p.items("channel=? AND status='waiting'", channel)[0]["id"]
    p.start_item(i, "Started")
    p.update(i, **fields)
    return i


def test_the_page_shows_every_channel_with_its_videos_and_stages(web):
    web.get("/")
    video("hard-light", stage="script")
    video("fortune-and-folly", stage="render", status="failed", note="No space left")
    video("the-unseen-years", stage="upload", status="uploaded")
    page = web.get("/").text
    look = re.search(r'data-part="look">.*?</section>', page, re.S).group(0)
    assert "1 video failed and needs a look." in look and 'data-set-state="failed"' in look
    assert "1 video is on YouTube as Private, waiting for your review." in look
    assert "Nothing to upload" in page
    card = re.search(r'<button class="channel"[^>]*data-set-channel="fortune-and-folly".*?</button>', page, re.S).group(0)
    assert [n for n in re.findall(r"<b>(\d+)</b>", card)] == ["0", "0", "0"] and "1 failed" in card
    for name in ("The Unseen Years", "Hard Light", "Fortune and Folly", "Fatal Flaws"):
        assert name in page
    assert "Creator OS isn't running" in page                     # Fatal Flaws gets a card even when it can't be read
    assert len(re.findall(r'<details class="video is-[^"]*" id="video-q', page)) - page.count('class="video is-queued"') == 3
    for text in ("Failed at render", "On YouTube as Private, waiting for your review", "Stage 3 of 9, Script", "All 9 stages done"):
        assert text in page
    # the filter bar is outside the parts that refresh, so what was picked stays put
    assert 'data-filter="channel"' in page and 'data-part="videos"' in page
    assert not re.search(r'data-part="[^"]*"[^>]*>\s*<div class="filters"', page)


def test_the_page_with_nothing_made_yet(web):
    from studio import db
    web.get("/")
    db.execute("DELETE FROM projects")                            # the stories that come with the repository
    page = web.get("/").text
    assert "No videos yet" in page
    assert not re.search(r'<details class="video is-(?!queued)', page)


def test_everything_else_stays_closed_until_opened(web):
    page = web.get("/").text
    assert not re.search(r"<details[^>]*\sopen", page)
    for name in SECTIONS:
        assert f'data-panel="{name}"' in page
    assert "Quota" not in page and "am_adam" not in page


@pytest.mark.parametrize("name", SECTIONS)
def test_every_section_loads_even_with_creator_os_off(web, name):
    web.get("/")
    video("hard-light", status="failed", note="Broken", error="RuntimeError: Broken\nmore")
    r = web.get(f"/panel/{name}")
    assert r.status_code == 200 and len(r.text) > 40
    assert web.get("/panel/nothing").status_code == 404


def test_text_from_stories_is_escaped(web):
    r = web.post("/api/queue", json={"channel": "hard-light", "title": "<script>alert(1)</script>", "angle": "<b>x</b>"})
    assert r.json()["ok"]
    from studio import production as p
    p.start_item(r.json()["id"], "Started")
    for url in ("/", "/panel/log", "/panel/next"):
        assert "<script>alert" not in web.get(url).text


def test_production_is_off_until_started_and_the_choice_is_kept(web):
    from studio import db
    assert web.get("/api/production").json()["on"] is False
    assert web.post("/api/production/channels/hard-light/next").status_code == 409
    assert web.post("/api/production/start").json()["ok"]
    assert db.get_settings()["production_on"] is True
    assert web.post("/api/production/channels/hard-light/next").json()["ok"]
    web.post("/api/production/stop")
    assert db.get_settings()["production_on"] is False


def test_buttons_on_a_video(web):
    from studio import production as p
    web.get("/")
    failed, up = video("hard-light", status="failed"), video("the-unseen-years", stage="upload", status="uploaded")
    assert web.post(f"/api/queue/{failed}/reviewed").status_code == 409
    assert web.post(f"/api/queue/{failed}/retry").json()["ok"] and p.item(failed)["status"] == "retrying"
    assert web.post(f"/api/queue/{up}/remove").status_code == 409
    assert web.post(f"/api/queue/{up}/reviewed").json()["ok"] and p.item(up)["status"] == "reviewed"
    assert web.post(f"/api/queue/{failed}/remove").json()["ok"] and p.item(failed)["status"] == "removed"
    assert web.post(f"/api/queue/{failed}/publish").status_code == 404


def test_adding_topics_and_stories(web):
    assert web.post("/api/queue", json={"channel": "nope", "title": "X"}).status_code == 409
    assert web.post("/api/queue", json={"channel": "hard-light", "title": "  "}).status_code == 409
    assert web.post("/api/queue", json={"project": "infosys-the-offer"}).json()["ok"]
    assert web.post("/api/queue", json={"project": "infosys-the-offer"}).status_code == 409


def test_a_restart_marks_cut_off_renders_so_the_queue_starts_them_again(web):
    from studio import db, production as p
    from studio.web import app as appmod
    web.get("/")
    db.upsert_project("x", "hard-light", "X", "x")
    job = db.execute("INSERT INTO jobs (project_id, status) VALUES ('x','running')")
    video("hard-light", stage="voice", project_id="x", job_id=job)
    with TestClient(appmod.app):   # the app starts again
        pass
    assert db.row("SELECT error FROM jobs WHERE id=?", job)["error"].startswith(p.CLOSED)


def test_changes_from_another_website_are_refused(web):
    assert web.post("/api/production/start", headers={"origin": "https://evil.example"}).status_code == 403
    assert web.post("/api/production/start", headers={"origin": "http://testserver"}).status_code == 200


def _ask(path="/", cookie="", host="192.168.1.20"):
    """One request from another device, straight through the guard."""
    from fastapi import Request
    from fastapi.responses import PlainTextResponse

    from studio.web.guard import guard
    url, _, query = path.partition("?")
    scope = {"type": "http", "method": "GET", "path": url, "query_string": query.encode(), "client": (host, 1), "scheme": "http",
             "server": ("192.168.1.5", 8800), "headers": [(b"cookie", cookie.encode())] if cookie else []}

    async def page(request):
        return PlainTextResponse("in")
    return asyncio.run(guard(Request(scope), page))


def test_other_devices_need_the_access_key(monkeypatch):
    monkeypatch.delenv("STUDIO_ACCESS_KEY", raising=False)
    assert _ask(host="127.0.0.1").status_code == 200
    assert _ask().status_code == 403 and _ask("/?key=").status_code == 403
    monkeypatch.setenv("STUDIO_ACCESS_KEY", "right-key")
    assert _ask().status_code == 403 and _ask("/?key=wrong").status_code == 403 and _ask(cookie="studio_key=wrong").status_code == 403
    first = _ask("/?key=right-key")
    assert first.status_code == 303 and first.headers["location"] == "/" and "httponly" in first.headers["set-cookie"].lower()
    assert _ask(cookie="studio_key=right-key").status_code == 200


def test_a_video_on_youtube_says_which_channel_to_switch_to_in_studio(web):
    from studio import db
    web.get("/")
    db.upsert_project("pilot", "hard-light", "Pilot Title", "story.yaml")
    video("hard-light", stage="upload", status="uploaded", project_id="pilot")
    project = "pilot"
    db.execute("INSERT INTO uploads (project_id, channel, format, file_sha256, status, youtube_video_id, privacy, started_at, "
               "finished_at) VALUES (?, 'hard-light', 'main', 'x', 'uploaded', 'abcDEF12345', 'private', '2026-12-01', '2026-12-01')", project)
    page = web.get("/").text
    row = re.search(r'<details class="video is-review"[^>]*data-channel="hard-light".*?</details>', page, re.S).group(0)
    assert "studio.youtube.com/video/" in row
    assert "To open it in YouTube Studio, switch to Hard Light first." in row
    # a video that isn't on YouTube has no links and no line
    assert page.count("To open it in YouTube Studio") == 1
