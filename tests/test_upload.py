"""The YouTube upload stage, with a fake YouTube API: nothing here talks to Google."""
import importlib
import json

import pytest

pytest.importorskip("googleapiclient")
import httplib2  # noqa: E402
from googleapiclient.errors import HttpError  # noqa: E402

PID = "test-story"
SLUG = "the-unseen-years"
ME = {"id": "UC_unseen", "title": "The Unseen Years", "customUrl": "@unseenyearsstories"}
FATAL = {"id": "UC_fatal", "title": "Fatal Flaws", "customUrl": "@fatalflawsdocs"}


# --- a fake YouTube client ----------------------------------------------------

class Call:
    def __init__(self, result=None, error=None):
        self.result, self.error = result, error

    def execute(self):
        if self.error:
            raise self.error
        return self.result


class Insert:
    """videos().insert(...) request: next_chunk() plays a script of results."""

    def __init__(self, script, body):
        self.script, self.body = list(script), body

    def next_chunk(self):
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


def http_error(status, reason=""):
    content = json.dumps({"error": {"errors": [{"reason": reason}], "code": status}}).encode()
    return HttpError(httplib2.Response({"status": status}), content)


class FakeYouTube:
    def __init__(self, channel=ME, script=None, uploads_playlist=(), thumb_error=None, caps_error=None, vid="vid123"):
        self.channel, self.vid = channel, vid
        self.script = script
        self.uploads_playlist = list(uploads_playlist)
        self.thumb_error, self.caps_error = thumb_error, caps_error
        self.inserts, self.thumbs, self.caps = [], [], []

    # resources
    def channels(self):
        return self

    def playlistItems(self):
        return self

    def videos(self):
        return self

    def thumbnails(self):
        return self

    def captions(self):
        return self

    # methods
    def list(self, part, mine=None, playlistId=None, maxResults=None):
        if playlistId:
            return Call({"items": [{"snippet": {"title": t, "resourceId": {"videoId": v}}} for t, v in self.uploads_playlist]})
        if self.channel is None:
            return Call({"items": []})
        return Call({"items": [{"id": self.channel["id"], "snippet": {"title": self.channel["title"],
                                                                         "customUrl": self.channel["customUrl"]},
                                "contentDetails": {"relatedPlaylists": {"uploads": "UU_x"}}}]})

    def insert(self, part, body, media_body=None, notifySubscribers=None):
        if "snippet" in body and "videoId" in body.get("snippet", {}):  # captions.insert
            self.caps.append(body)
            return Call({"id": "cap1"}, self.caps_error)
        self.inserts.append({"body": body, "notify": notifySubscribers, "resumable": media_body.resumable()})
        script = self.script if self.script is not None else [(None, {"id": self.vid, "status": {"privacyStatus": "private"}})]
        self.script = None
        return Insert(script, body)

    def set(self, videoId, media_body):
        self.thumbs.append(videoId)
        return Call({}, self.thumb_error)


# --- fixtures -------------------------------------------------------------------

@pytest.fixture()
def env(tmp_path, monkeypatch):
    from studio import config, db
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "output" / "t.db")
    monkeypatch.setattr(config, "SECRETS_DIR", tmp_path / "secrets")
    monkeypatch.delenv("STUDIO_CLIENT_SECRETS", raising=False)
    from studio.youtube import auth
    monkeypatch.setattr(auth, "credentials", lambda slug: object())
    monkeypatch.setattr(auth, "revoke", lambda creds: None)
    return tmp_path


def make_project(env, status="ready_for_review", made_for_kids=None, altered=None, channel=SLUG, short=True):
    from studio import config, db
    db.upsert_project(PID, channel, "Test story", str(env / "story.yaml"))
    db.set_project(PID, status=status)
    out = config.OUTPUT_DIR / PID
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{PID}.mp4").write_bytes(b"\x00" * 2048)
    (out / "captions.srt").write_text("1\n00:00:00,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
    (out / "thumbnail.jpg").write_bytes(b"\xff\xd8\xff\xd9")
    meta = {"title": "The <Secret> Year", "description": "Sources:\n- [1] example\n\nNarrated with a synthetic voice.",
            "tags": ["history", "documentary", "a b"], "made_for_kids": made_for_kids, "altered_content": altered,
            "synthetic_voice_disclosed": True, "video_file": f"{PID}.mp4", "captions_file": "captions.srt",
            "thumbnail_file": "thumbnail.jpg"}
    (out / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    if short:
        (out / f"{PID}-short.mp4").write_bytes(b"\x01" * 1024)
        (out / "captions-short.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
        smeta = dict(meta, title="The Secret Year #Shorts", video_file=f"{PID}-short.mp4",
                     captions_file="captions-short.srt", thumbnail_file=None)
        (out / "metadata-short.json").write_text(json.dumps(smeta), encoding="utf-8")
    return out


def run(yt, **kw):
    from studio.youtube import upload
    return upload.upload_project(PID, build=lambda creds: yt, sleep=lambda s: None, say=lambda m: None, **kw)


# --- the request body -----------------------------------------------------------

def test_body_is_private_with_nothing_scheduled_and_owner_answers_unset(env):
    from studio import config
    from studio.youtube import upload
    ch = config.load_channel(SLUG)
    body = upload.build_body({"title": "A <b> title", "description": "x", "tags": []}, ch)
    assert body["status"]["privacyStatus"] == "private"
    assert "publishAt" not in body["status"]
    assert "selfDeclaredMadeForKids" not in body["status"]
    assert "containsSyntheticMedia" not in body["status"]
    assert "<" not in body["snippet"]["title"] and ">" not in body["snippet"]["title"]
    assert body["snippet"]["categoryId"] == "27"


def test_owner_answers_are_sent_only_when_given(env):
    from studio import config
    from studio.youtube import upload
    ch = config.load_channel(SLUG)
    body = upload.build_body({"title": "t", "made_for_kids": False, "altered_content": True}, ch)
    assert body["status"]["selfDeclaredMadeForKids"] is False
    assert body["status"]["containsSyntheticMedia"] is True


def test_a_body_that_is_not_private_is_refused():
    from studio.youtube import upload
    for st in ({"privacyStatus": "public"}, {"privacyStatus": "unlisted"},
               {"privacyStatus": "private", "publishAt": "2027-01-01T00:00:00Z"}):
        with pytest.raises(upload.UploadError):
            upload.assert_private({"status": st})


def test_long_description_and_tags_are_trimmed(env):
    from studio import config
    from studio.youtube import upload
    ch = config.load_channel(SLUG)
    body = upload.build_body({"title": "t", "description": "é" * 4000, "tags": ["word"] * 300}, ch)
    assert len(body["snippet"]["description"].encode("utf-8")) <= 5000
    assert len(",".join(body["snippet"]["tags"])) <= 500


# --- uploading -----------------------------------------------------------------

def test_uploads_video_and_short_as_private_with_thumbnail_captions_and_log(env):
    from studio import config, db
    make_project(env)
    yt = FakeYouTube()
    res = run(yt)
    assert [r["format"] for r in res] == ["main", "short"]
    assert all(i["body"]["status"]["privacyStatus"] == "private" for i in yt.inserts)
    assert all(i["notify"] is False and i["resumable"] for i in yt.inserts)
    assert yt.thumbs == ["vid123"]          # the Short has no custom thumbnail
    assert len(yt.caps) == 2
    rows = db.rows("SELECT * FROM uploads ORDER BY id")
    assert [(r["format"], r["status"], r["privacy"], r["youtube_video_id"]) for r in rows] == [
        ("main", "uploaded", "private", "vid123"), ("short", "uploaded", "private", "vid123")]
    assert rows[0]["thumbnail"] == "set" and rows[0]["captions"] == "uploaded"
    log = [json.loads(l) for l in (config.OUTPUT_DIR / "uploads.jsonl").read_text(encoding="utf-8").splitlines()]
    done = [e for e in log if e["event"] == "uploaded"]
    assert len(done) == 2 and all(e["youtube_video_id"] == "vid123" and e["privacy"] == "private" for e in done)


def test_only_short(env):
    make_project(env)
    yt = FakeYouTube()
    res = run(yt, formats=("short",))
    assert [r["format"] for r in res] == ["short"] and len(yt.inserts) == 1


def test_needs_a_rendered_video(env):
    from studio.youtube import upload
    make_project(env, status="draft")
    with pytest.raises(upload.UploadError, match="Render it first"):
        run(FakeYouTube())


def test_refuses_a_token_for_another_channel(env):
    from studio import db
    from studio.youtube import auth
    make_project(env)
    other = {"id": "UC_hl", "title": "Hard Light", "customUrl": "@hardlightstories"}
    yt = FakeYouTube(channel=other)
    with pytest.raises(auth.WrongChannel, match="UnseenYearsStories"):
        run(yt)
    assert yt.inserts == [] and db.rows("SELECT * FROM uploads") == []


def test_never_uploads_to_fatal_flaws(env):
    from studio.youtube import auth
    make_project(env)
    yt = FakeYouTube(channel=FATAL)
    with pytest.raises(auth.WrongChannel, match="never touch"):
        run(yt)
    assert yt.inserts == []


def test_blocked_handle_cannot_be_a_channel_profile():
    from studio import config
    ch = config.load_channel(SLUG)
    ch.handle = "@FatalFlawsDocs"
    assert any("never" in p.lower() or "blocked" in p.lower() for p in config.validate_channel(ch))


def test_retries_server_errors_then_succeeds(env):
    make_project(env, short=False)
    sleeps = []
    from studio.youtube import upload
    yt = FakeYouTube(script=[http_error(503), ConnectionError("reset"), http_error(500, "backendError"),
                             (None, {"id": "vidR", "status": {"privacyStatus": "private"}})])
    res = upload.upload_project(PID, build=lambda c: yt, sleep=sleeps.append, say=lambda m: None)
    assert res[0]["youtube_video_id"] == "vidR" and len(sleeps) == 3


def test_gives_up_after_max_retries_and_logs_the_failure(env):
    from studio import db
    from studio.youtube import upload
    make_project(env, short=False)
    yt = FakeYouTube(script=[http_error(503)] * (upload.MAX_RETRIES + 1))
    with pytest.raises(upload.UploadError, match="retries"):
        run(yt)
    r = db.row("SELECT * FROM uploads")
    assert r["status"] == "failed" and "503" in r["error"]


def test_client_errors_are_not_retried(env):
    make_project(env, short=False)
    yt = FakeYouTube(script=[http_error(400, "invalidTitle")])
    with pytest.raises(HttpError):
        run(yt)


def test_quota_error_stops_at_once(env):
    from studio.youtube import quota
    make_project(env, short=False)
    yt = FakeYouTube(script=[http_error(403, "quotaExceeded")])
    with pytest.raises(quota.QuotaExceeded, match="midnight Pacific"):
        run(yt)


def test_does_not_start_when_todays_quota_cannot_cover_it(env):
    from studio import db
    from studio.youtube import quota
    make_project(env)
    db.set_setting("quota_units_per_day", 500)   # captions alone cost 400 each
    yt = FakeYouTube()
    with pytest.raises(quota.QuotaExceeded):
        run(yt)
    assert yt.inserts == []


def test_daily_upload_limit(env):
    from studio import db
    from studio.youtube import quota
    make_project(env)
    db.set_setting("quota_uploads_per_day", 1)
    with pytest.raises(quota.QuotaExceeded, match="upload limit"):
        run(FakeYouTube())


def test_quota_is_tracked_per_pacific_day(env):
    from studio.youtube import quota
    make_project(env)
    run(FakeYouTube())
    used = quota.used_today()
    assert used["uploads"] == 2
    # whoami 1 + 2 captions (800) + 1 thumbnail (50)
    assert used["units"] == 1 + 800 + 50


def test_pacific_day_rolls_over_at_midnight_pacific():
    from datetime import datetime, timezone
    from studio.youtube import quota
    assert quota.pacific_day(datetime(2026, 12, 17, 7, 59, tzinfo=timezone.utc)) == "2026-12-16"
    assert quota.pacific_day(datetime(2026, 12, 17, 8, 1, tzinfo=timezone.utc)) == "2026-12-17"


def test_same_file_is_not_uploaded_twice(env):
    make_project(env)
    run(FakeYouTube())
    yt = FakeYouTube()
    res = run(yt)
    assert yt.inserts == [] and all(r.get("skipped") for r in res)


def test_interrupted_upload_is_found_on_the_channel_not_repeated(env):
    from studio import db
    from studio.youtube import upload
    out = make_project(env, short=False)
    sha = upload.sha256(out / f"{PID}.mp4")
    db.execute("INSERT INTO uploads (project_id, channel, format, file_sha256, title, status, privacy, attempts, "
               "started_at) VALUES (?,?,?,?,?,'uploading','private',1,?)", PID, SLUG, "main", sha,
               "The ‹Secret› Year", db.now())
    yt = FakeYouTube(uploads_playlist=[("The ‹Secret› Year", "vidOld")])
    res = run(yt)
    assert res[0]["recovered"] and res[0]["youtube_video_id"] == "vidOld" and yt.inserts == []
    assert db.row("SELECT * FROM uploads")["status"] == "uploaded"


def test_thumbnail_and_caption_failures_do_not_fail_the_upload(env):
    from studio import db
    make_project(env, short=False)
    yt = FakeYouTube(thumb_error=http_error(403, "forbidden"), caps_error=http_error(403, "forbidden"))
    res = run(yt)
    assert res[0]["youtube_video_id"] == "vid123"
    r = db.row("SELECT * FROM uploads")
    assert r["status"] == "uploaded" and r["thumbnail"].startswith("failed") and r["captions"].startswith("failed")


def test_youtube_reporting_another_privacy_is_flagged(env):
    from studio.youtube import upload
    make_project(env, short=False)
    yt = FakeYouTube(script=[(None, {"id": "vidP", "status": {"privacyStatus": "public"}})])
    with pytest.raises(upload.UploadError, match="not private"):
        run(yt)


def test_owner_answers_from_story_reach_the_request(env):
    make_project(env, made_for_kids=False, altered=False, short=False)
    yt = FakeYouTube()
    run(yt)
    st = yt.inserts[0]["body"]["status"]
    assert st["selfDeclaredMadeForKids"] is False and st["containsSyntheticMedia"] is False


# --- connecting a channel ------------------------------------------------------

class FakeCreds:
    refresh_token = "r"
    token = "t"

    def to_json(self):
        return json.dumps({"token": "t", "refresh_token": "r", "client_id": "c", "client_secret": "s"})


class FakeFlow:
    def run_local_server(self, **kw):
        assert kw["host"] == "127.0.0.1" and "select_account" in kw["prompt"]
        return FakeCreds()


def _client_file():
    from studio import config
    config.SECRETS_DIR.mkdir(parents=True, exist_ok=True)
    (config.SECRETS_DIR / "client_secret.json").write_text("{}", encoding="utf-8")


def test_connect_saves_a_token_only_for_the_right_channel(env):
    from studio.youtube import auth
    _client_file()
    ident = auth.connect(SLUG, flow_factory=FakeFlow, build=lambda c: FakeYouTube())
    assert ident["handle"] == "@unseenyearsstories"
    saved = json.loads(auth.token_file(SLUG).read_text(encoding="utf-8"))
    assert saved["_channel"]["id"] == "UC_unseen"
    assert auth.status()[SLUG]["connected"] is True


def test_connect_to_the_wrong_channel_saves_nothing(env):
    from studio.youtube import auth
    _client_file()
    with pytest.raises(auth.WrongChannel):
        auth.connect(SLUG, flow_factory=FakeFlow, build=lambda c: FakeYouTube(channel=FATAL))
    assert not auth.token_file(SLUG).exists()


def test_connect_needs_the_oauth_client_file(env):
    from studio.youtube import auth
    with pytest.raises(auth.NotConnected, match="client"):
        auth.connect(SLUG, flow_factory=FakeFlow, build=lambda c: FakeYouTube())


def test_a_stored_token_for_a_blocked_channel_is_refused(env, monkeypatch):
    from studio.youtube import auth
    importlib.reload(auth)  # undo the fixture's stub of credentials()
    path = auth.token_file(SLUG)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"token": "t", "_channel": {"id": "UC_fatal", "handle": "@fatalflawsdocs"}}), encoding="utf-8")
    with pytest.raises(auth.WrongChannel):
        auth.credentials(SLUG)
    assert auth.status()[SLUG]["connected"] is False


def test_not_connected_message(env):
    from studio.youtube import auth
    importlib.reload(auth)
    with pytest.raises(auth.NotConnected, match="python -m studio connect"):
        auth.credentials(SLUG)


# --- story answers ---------------------------------------------------------------

def test_story_youtube_answers_accept_only_true_false_or_blank():
    from studio.story import check_youtube_answers
    assert check_youtube_answers({"made_for_kids": False, "altered_content": None}) == {"made_for_kids": False}
    assert check_youtube_answers(None) == {}
    with pytest.raises(ValueError):
        check_youtube_answers({"made_for_kids": "no"})
    with pytest.raises(ValueError):
        check_youtube_answers({"privacy": "public"})


# --- dashboard -------------------------------------------------------------------

@pytest.fixture()
def web(env):
    from fastapi.testclient import TestClient
    from studio.web import app as appmod
    importlib.reload(appmod)
    with TestClient(appmod.app) as c:
        yield c


def test_uploads_page_lists_uploads_per_channel(env, web):
    make_project(env)
    run(FakeYouTube())
    page = web.get("/uploads").text
    assert "vid123" in page
    assert "studio.youtube.com/video/vid123/edit" in page
    assert web.get("/uploads?channel=hard-light").status_code == 200
    data = web.get("/api/uploads").json()
    assert data["uploads"][0]["privacy"] == "private" and data["quota"]["uploads"] == 2


def test_upload_button_needs_a_render_and_a_connection(env, web):
    make_project(env, status="draft")
    assert web.post(f"/api/projects/{PID}/upload").status_code == 409
    from studio import db
    db.set_project(PID, status="ready_for_review")
    r = web.post(f"/api/projects/{PID}/upload")
    assert r.status_code == 409 and "connect" in r.text.lower()


def test_auto_upload_setting_is_saved_and_off_by_default(env, web):
    from studio import db
    assert db.get_settings()["auto_upload_private"] is False
    web.post("/settings", data={"monthly_budget_usd": "0", "auto_upload_private": "on"})
    assert db.get_settings()["auto_upload_private"] is True
