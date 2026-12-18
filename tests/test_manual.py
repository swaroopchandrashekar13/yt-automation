"""Videos uploaded by hand: the To upload list, the tick, and the link pasted in. Ticks for Fatal Flaws stay in the
studio; nothing is sent to Creator OS."""
import pytest

from studio import manual

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402


@pytest.mark.parametrize("text, found", [
    ("abcDEF12345", "abcDEF12345"),
    ("https://www.youtube.com/watch?v=abcDEF12345&t=10s", "abcDEF12345"),
    ("youtube.com/watch?v=abcDEF12345", "abcDEF12345"),
    ("https://youtu.be/abcDEF12345?si=xyz", "abcDEF12345"),
    ("https://www.youtube.com/shorts/abc-EF_2345", "abc-EF_2345"),
    ("https://m.youtube.com/live/abcDEF12345", "abcDEF12345"),
    ("https://studio.youtube.com/video/abcDEF12345/edit", "abcDEF12345"),
    ("  ", None), (None, None),
])
def test_a_pasted_link_gives_its_video(text, found):
    assert manual.video_id(text) == found


@pytest.mark.parametrize("text", ["https://evil.example/watch?v=abcDEF12345", "https://www.youtube.com/@hardlight",
                                  "https://www.youtube.com/watch?v=short", "javascript:alert(1)", "not a link at all"])
def test_anything_else_is_refused(text):
    with pytest.raises(manual.BadLink):
        manual.video_id(text)


def test_a_fatal_flaws_tick_is_kept_in_the_studio_only(monkeypatch):
    from studio import creator_api
    monkeypatch.setattr(creator_api, "call", lambda *a, **k: pytest.fail("Creator OS was asked something"))
    t = manual.mark("ff-r-123", "fatal-flaws", "Hubris at Sea", "https://youtu.be/abcDEF12345", None, "public")
    assert (t["run_id"], t["video_id"], t["channel"]) == ("r-123", "abcDEF12345", "fatal-flaws")
    with pytest.raises(ValueError):
        manual.mark("ff-r-124", "hard-light", "Not Fatal Flaws", None, None, "public")


def test_a_story_made_by_hand_can_be_ticked():
    from studio import db
    db.upsert_project("pilot", "hard-light", "Pilot Title", "story.yaml")
    t = manual.mark("ppilot", "the-unseen-years", "", "", "", "private")
    assert (t["project_id"], t["channel"], t["title"], t["video_id"], t["privacy"]) == ("pilot", "hard-light", "Pilot Title", None, "private")


@pytest.mark.parametrize("key, privacy", [("x1", "public"), ("q1; drop", "public"), ("ff-1", "secret"), ("q999", "public")])
def test_bad_ticks_are_refused(key, privacy):
    with pytest.raises(ValueError):
        manual.mark(key, "fatal-flaws", "Title", None, None, privacy)


def test_the_page_lists_finished_videos_to_upload_and_takes_the_tick(monkeypatch):
    import json

    from studio import config, db
    from studio.web import app as webapp
    db.upsert_project("pilot", "hard-light", "Pilot Title", "story.yaml")
    out = config.OUTPUT_DIR / "pilot"
    out.mkdir(parents=True)
    (out / "pilot.mp4").write_bytes(b"v")
    (out / "metadata.json").write_text(json.dumps({"title": "Pilot Title On YouTube", "description": "About it.",
                                                    "tags": ["one", "two"], "video_file": "pilot.mp4"}), encoding="utf-8")
    db.set_project("pilot", video_path=str(out / "pilot.mp4"))
    web = TestClient(webapp.app)
    page = web.get("/").text
    todo = page.split('data-part="todo"')[1].split("</section>")[0]
    assert "Pilot Title" in todo and str(out / "pilot.mp4") in todo and "Pilot Title On YouTube" in todo and "one, two" in todo
    assert 'name="key" value="ppilot"' in todo
    r = web.post("/api/hand-uploads", json={"key": "ppilot", "channel": "hard-light", "title": "Pilot Title",
                                            "video": "https://www.youtube.com/watch?v=PilotVid001", "privacy": "public"})
    assert r.json() == {"ok": True, "id": "ppilot"}
    o = web.get("/api/overview").json()
    v = next(v for v in o["videos"] if v["key"] == "ppilot")
    assert (v["state"], v["where"], v["links"][0]["watch"]) == ("out", "Uploaded by you", "https://www.youtube.com/watch?v=PilotVid001")
    assert o["total"]["upload"] == 0 and o["total"]["on_youtube"] == 1
    bad = web.post("/api/hand-uploads", json={"key": "ppilot", "video": "https://example.com/x"})
    assert bad.status_code == 409 and "YouTube link" in bad.json()["error"]
    assert web.post("/api/hand-uploads/ppilot/undo").json()["ok"]
    assert next(v for v in web.get("/api/overview").json()["videos"] if v["key"] == "ppilot")["state"] == "upload"
