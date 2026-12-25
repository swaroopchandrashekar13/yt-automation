"""YouTube integration against Google's own HTTP mocks (no network, no real channel)."""
import json
from datetime import datetime, timezone

import pytest
from googleapiclient.discovery import build
from googleapiclient.http import HttpMockSequence

from creator_os.agents.distribution import YouTubePublishingAgent
from creator_os.db import Publication, Video, session
from creator_os.youtube import client

META = {"title": "Test title", "description": "Desc", "tags": ["a"], "category_id": 27, "contains_synthetic_media": True}


def yt_with(responses):
    return build("youtube", "v3", http=HttpMockSequence(responses), developerKey="x", static_discovery=True)


@pytest.fixture
def mp4(tmp_path):
    p = tmp_path / "v.mp4"
    p.write_bytes(b"\0" * 4096)
    return str(p)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(client.time, "sleep", lambda s: None)
    # the channel check before every upload; tests below set a blocked channel themselves
    monkeypatch.setattr(client, "channel_info", lambda yt=None: {"id": "UC1", "title": "The Unseen Years", "handle": "@unseenyearsstories"})


def ok_upload(vid="yt123", transient=0):
    seq = [({"status": "200", "location": "https://upload.example/resume"}, "")]
    seq += [({"status": "503"}, "busy")] * transient
    seq += [({"status": "200"}, json.dumps({"id": vid}))]
    return seq


def test_resumable_upload_retries_transient_errors(mp4):
    yt = yt_with(ok_upload(transient=2))
    res = client.upload_video("vid-1", mp4, META, "unlisted", yt=yt)
    assert res == {"youtube_video_id": "yt123", "deduplicated": False}
    with session() as s:
        pub = s.query(Publication).one()
        assert (pub.status, pub.youtube_video_id, pub.privacy) == ("uploaded", "yt123", "unlisted")


def test_second_upload_is_deduplicated(mp4):
    client.upload_video("vid-1", mp4, META, "unlisted", yt=yt_with(ok_upload()))
    res = client.upload_video("vid-1", mp4, META, "unlisted", yt=yt_with([]))  # any HTTP call would fail
    assert res["deduplicated"] and res["youtube_video_id"] == "yt123"
    with session() as s:
        assert s.query(Publication).count() == 1


def test_interrupted_upload_is_found_on_channel_not_reuploaded(mp4):
    with session() as s:
        s.add(Publication(video_id="vid-1", idempotency_key="upload:vid-1", privacy="unlisted", status="uploading", attempts=1))
    channels = {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UUx"}}}]}
    items = {"items": [{"snippet": {"title": "Test title", "resourceId": {"videoId": "ytEarlier"}}}]}
    yt = yt_with([({"status": "200"}, json.dumps(channels)), ({"status": "200"}, json.dumps(items))])
    res = client.upload_video("vid-1", mp4, META, "unlisted", yt=yt)
    assert res["youtube_video_id"] == "ytEarlier" and res["recovered"]


def test_permanent_error_marks_failed(mp4):
    yt = yt_with([({"status": "200", "location": "https://upload.example/resume"}, ""), ({"status": "403"}, json.dumps({"error": {"message": "quotaExceeded"}}))])
    with pytest.raises(Exception):
        client.upload_video("vid-2", mp4, META, "unlisted", yt=yt)
    with session() as s:
        assert s.query(Publication).one().status == "failed"


def test_scheduled_body_is_private_with_publish_at():
    when = datetime(2027, 1, 5, 9, 30, tzinfo=timezone.utc)
    body = client.build_body(META, "public", when)
    assert body["status"]["privacyStatus"] == "private"
    assert body["status"]["publishAt"] == "2027-01-05T09:30:00Z"
    # made-for-kids and the altered-content answer are the owner's: unset unless answered
    assert "containsSyntheticMedia" not in body["status"] and "selfDeclaredMadeForKids" not in body["status"]
    answered = client.build_body({**META, "made_for_kids": False, "altered_content": True}, "private", None)["status"]
    assert answered["selfDeclaredMadeForKids"] is False and answered["containsSyntheticMedia"] is True


def test_never_uploads_to_a_blocked_channel(mp4, monkeypatch):
    monkeypatch.setattr(client, "channel_info", lambda yt=None: {"id": "UCff", "title": "Fatal Flaws", "handle": "@FatalFlawsDocs"})
    with pytest.raises(client.BlockedChannel):
        client.upload_video("vid-3", mp4, META, "private", yt=yt_with([]))  # any upload call would fail the mock
    with session() as s:
        assert s.query(Publication).filter_by(video_id="vid-3").one().status == "failed"


def test_default_privacy_is_private():
    from creator_os.agents.distribution import PublishIn
    from creator_os.config import Settings

    assert PublishIn(video_ids=[]).privacy == "private"
    assert Settings().calibration_privacy == "private"


def _video(approved=True, qa=True, comp=True, kind="long", path="/tmp/x.mp4"):
    with session() as s:
        v = Video(run_id="r", topic_id="t", kind=kind, path=path, approved=approved, qa={"passed": qa}, compliance={"passed": comp}, metadata_=META)
        s.add(v)
        s.flush()
        return v.id


def test_publisher_forces_calibration_privacy(monkeypatch):
    calls = []
    monkeypatch.setattr(client, "upload_video", lambda vid, path, meta, privacy, publish_at=None, **kw: calls.append(privacy) or {"youtube_video_id": "y"})
    vid = _video()
    out = YouTubePublishingAgent().run({"video_ids": [vid], "privacy": "public", "approved_by_owner": True}, "r")
    assert calls == ["private"] and out.results[0]["privacy"] == "private"


def test_publisher_requires_owner_approval_and_checks(monkeypatch):
    monkeypatch.setattr(client, "upload_video", lambda *a, **k: pytest.fail("must not upload"))
    with pytest.raises(Exception, match="owner's approval"):
        YouTubePublishingAgent().run({"video_ids": [_video()], "approved_by_owner": False}, "r")
    with pytest.raises(Exception, match="not approved"):
        YouTubePublishingAgent().run({"video_ids": [_video(approved=False)], "approved_by_owner": True}, "r")
    with pytest.raises(Exception, match="QA and compliance"):
        YouTubePublishingAgent().run({"video_ids": [_video(comp=False)], "approved_by_owner": True}, "r")


def test_oauth_needs_client_file():
    with pytest.raises(client.NotConnected):
        client.authorization_url()
    assert client.is_connected() is False


def test_oauth_flow_round_trip(tmp_path, monkeypatch):
    from creator_os import secrets_store
    from creator_os.config import reset_settings

    cs = tmp_path / "client_secret.json"
    cs.write_text(json.dumps({"web": {"client_id": "cid.apps.googleusercontent.com", "client_secret": "csecret",
                                      "auth_uri": "https://accounts.google.com/o/oauth2/auth", "token_uri": "https://oauth2.googleapis.com/token",
                                      "redirect_uris": ["http://localhost:8000/api/youtube/oauth/callback"]}}))
    monkeypatch.setenv("CREATOR_OS_YOUTUBE_CLIENT_SECRETS_FILE", str(cs))
    reset_settings()
    url, state = client.authorization_url()
    assert url.startswith("https://accounts.google.com/") and "youtube.upload" in url and "access_type=offline" in url

    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import Flow

    seen = {}

    def fake_fetch(self, **kw):
        seen["url"] = kw["authorization_response"]
        seen["state"] = self.oauth2session._state
        self.oauth2session.token = {"access_token": "at", "refresh_token": "rt", "token_type": "Bearer", "expires_in": 3600, "expires_at": 4102444800}

    monkeypatch.setattr(Flow, "fetch_token", fake_fetch)
    monkeypatch.setattr(client, "channel_info", lambda yt=None: {"id": "UC1", "title": "Mine"})
    monkeypatch.setattr(client, "youtube", lambda creds=None: None)
    info = client.finish_authorization(f"http://localhost:8000/api/youtube/oauth/callback?state={state}&code=abc")
    assert info["title"] == "Mine" and seen["state"] == state
    stored = secrets_store.get(client.TOKEN_NAME)
    assert stored["refresh_token"] == "rt" and client.is_connected()
    assert client.credentials().token == "at"
    with pytest.raises(client.NotConnected):  # the state is single-use
        client.finish_authorization(f"http://localhost:8000/api/youtube/oauth/callback?state={state}&code=abc")
    monkeypatch.setattr("httpx.post", lambda *a, **k: None)
    client.disconnect()
    assert not client.is_connected()
