"""What is already on each channel's YouTube page. Connected studio channels are read through the API with their own
sign-in; every other channel, Fatal Flaws included, from its public feed. Nothing is ever written to YouTube."""
import json

import pytest

from studio import db, published

HL = "UC" + "h" * 22
FF = "UC" + "f" * 22
UY = "UC" + "u" * 22
FO = "UC" + "o" * 22


def feed(*entries):
    body = "".join(
        f'<entry><yt:videoId>{vid}</yt:videoId><title>{title}</title>'
        f'<link rel="alternate" href="https://www.youtube.com/{"shorts/" if short else "watch?v="}{vid}"/>'
        f'<published>2026-12-{day:02d}T10:00:00+00:00</published></entry>'
        for vid, title, short, day in entries)
    return ('<?xml version="1.0" encoding="UTF-8"?><feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" '
            f'xmlns="http://www.w3.org/2005/Atom">{body}</feed>')


class Web:
    """The public pages a channel is read from, and every address asked for."""

    def __init__(self):
        self.asked = []
        self.pages = {
            "https://www.youtube.com/@UnseenYearsStories": f'<html><link rel="canonical" href="https://www.youtube.com/channel/{UY}"></html>',
            "https://www.youtube.com/@FortuneAndFollyDocs": f'<script>var x = {{"externalId":"{FO}"}}</script>',
            published.FEED.format(UY): feed(("uyVideo0001", "The Unseen &amp; Untold", False, 3)),
            published.FEED.format(FO): feed(("foShort0001", "A Short One", True, 4), ("foVideo0001", "A Long One", False, 2)),
            published.FEED.format(FF): feed(("ffVideo0001", "Hubris at Sea", False, 5)),
        }

    def __call__(self, url, timeout=15):
        self.asked.append(url)
        if url not in self.pages:
            raise RuntimeError(f"404 for {url}")
        return self.pages[url]


class Api:
    """A connected channel's own view: every upload, private ones too, 50 to a page."""

    def __init__(self, n=60):
        self.calls, self.n = [], n

    def channels(self):
        return self

    def playlistItems(self):
        return self

    def videos(self):
        return self

    def list(self, **kw):
        self.calls.append(kw)
        self._kw = kw
        return self

    def execute(self):
        kw = self._kw
        if "mine" in kw:
            return {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UUhl"}}}]}
        if "playlistId" in kw:
            start = int(kw.get("pageToken") or 0)
            ids = [f"hlVid{i:06d}" for i in range(start, min(start + 50, self.n))]
            more = {"nextPageToken": str(start + 50)} if start + 50 < self.n else {}
            return {"items": [{"contentDetails": {"videoId": v}} for v in ids], **more}
        ids = kw["id"].split(",")
        return {"items": [{"id": v, "snippet": {"title": f"Hard Light {v}", "publishedAt": "2026-12-01T00:00:00Z"},
                           "status": {"privacyStatus": "private" if v.endswith("1") else "public"},
                           "contentDetails": {"duration": "PT45S" if v.endswith("2") else "PT12M3S"}} for v in ids]}


@pytest.fixture()
def world(monkeypatch):
    from studio import config, creator_api
    from studio.youtube import auth
    web, api = Web(), Api()
    tokens = config.SECRETS_DIR / "tokens"
    tokens.mkdir(parents=True)
    (tokens / "hard-light.json").write_text(json.dumps({"token": "t", "_channel": {"id": HL, "title": "Hard Light",
                                                                                    "customUrl": "@hardlightstories"}}))
    seen = []

    def client(slug, build=None):
        seen.append(slug)
        return api
    monkeypatch.setattr(auth, "client", client)
    asked = []

    def cos(method, path, body=None, timeout=20):
        asked.append((method, path))
        if path == "/api/youtube/status":
            return {"connected": True, "channel": {"id": FF, "title": "Fatal Flaws"}}
        if path.startswith("/api/runs") or path == "/api/publications":
            return []
        raise AssertionError(path)
    monkeypatch.setattr(creator_api, "call", cos)
    return {"web": web, "api": api, "clients": seen, "cos": asked}


def by_channel():
    out = {}
    for r in published.videos():
        out.setdefault(r["channel"], {})[r["video_id"]] = r
    return out


def test_every_channel_is_read_and_kept(world):
    results = {r["channel"]: r for r in published.refresh(get=world["web"])}
    assert results == {"hard-light": {"channel": "hard-light", "source": "api", "count": 60},
                       "the-unseen-years": {"channel": "the-unseen-years", "source": "feed", "count": 1},
                       "fortune-and-folly": {"channel": "fortune-and-folly", "source": "feed", "count": 2},
                       "fatal-flaws": {"channel": "fatal-flaws", "source": "feed", "count": 1}}
    found = by_channel()
    hl = found["hard-light"]
    assert hl["hlVid000001"]["privacy"] == "private" and hl["hlVid000002"]["kind"] == "short" and hl["hlVid000000"]["kind"] == "video"
    assert found["the-unseen-years"]["uyVideo0001"]["title"] == "The Unseen & Untold"
    assert found["fortune-and-folly"]["foShort0001"]["kind"] == "short"
    assert found["fatal-flaws"]["ffVideo0001"]["title"] == "Hubris at Sea"
    sync = published.sync_state()
    assert sync["hard-light"]["channel_id"] == HL and sync["fatal-flaws"]["channel_id"] == FF and not sync["fatal-flaws"]["error"]


def test_fatal_flaws_is_read_from_its_public_feed_and_creator_os_only_with_get(world):
    published.refresh(get=world["web"])
    assert world["clients"] == ["hard-light"]                       # no sign-in is ever used for Fatal Flaws
    assert world["cos"] == [("GET", "/api/youtube/status")]
    assert published.FEED.format(FF) in world["web"].asked


def test_the_api_is_paged_and_costs_quota(world):
    from studio.youtube import quota
    published.refresh(get=world["web"])
    pages = [c for c in world["api"].calls if "playlistId" in c]
    assert len(pages) == 2 and pages[1]["pageToken"] == "50"
    assert quota.used_today()["units"] == 1 + 2 + 2


def test_a_video_deleted_on_youtube_goes_from_a_connected_channel(world):
    published.refresh(get=world["web"])
    world["api"].n = 3
    published.refresh(get=world["web"])
    assert sorted(by_channel()["hard-light"]) == ["hlVid000000", "hlVid000001", "hlVid000002"]


def test_a_channel_that_cant_be_read_says_why_and_the_others_still_are(world):
    del world["web"].pages[published.FEED.format(UY)]
    results = {r["channel"]: r for r in published.refresh(get=world["web"])}
    assert "404" in results["the-unseen-years"]["error"] and results["fortune-and-folly"]["count"] == 2
    assert "404" in published.sync_state()["the-unseen-years"]["error"]


def test_an_expired_sign_in_falls_back_to_the_public_feed(world, monkeypatch):
    from studio.youtube import auth

    def expired(slug, build=None):
        raise auth.NotConnected("The hard-light sign-in has expired")
    monkeypatch.setattr(auth, "client", expired)
    world["web"].pages[published.FEED.format(HL)] = feed(("hlPublic001", "Public One", False, 1))
    r = published.refresh_channel(published.channels()[[c["slug"] for c in published.channels()].index("hard-light")], get=world["web"])
    assert r == {"channel": "hard-light", "source": "feed", "count": 1}


def test_bad_ids_in_a_feed_are_left_out(world):
    world["web"].pages[published.FEED.format(FF)] = feed(("tooShort", "Nope", False, 1), ("javascript:x", "Nope", False, 1), ("ffVideo0002", "Fine", False, 2))
    published.refresh(get=world["web"])
    assert list(by_channel()["fatal-flaws"]) == ["ffVideo0002"]


def test_it_looks_again_only_when_half_an_hour_old(world):
    from datetime import datetime, timedelta, timezone
    assert published.stale()
    published.refresh(get=world["web"])
    now = datetime.now(timezone.utc)
    assert not published.stale(now) and published.stale(now + timedelta(minutes=31))


def test_what_is_on_youtube_joins_the_front_page(world):
    from studio import config, manual, overview
    published.refresh(get=world["web"])
    db.upsert_project("pilot", "the-unseen-years", "The Unseen & Untold", "story.yaml")
    out = config.OUTPUT_DIR / "pilot"
    out.mkdir(parents=True)
    (out / "pilot.mp4").write_bytes(b"v")
    db.set_project("pilot", video_path=str(out / "pilot.mp4"))
    db.execute("INSERT INTO uploads (project_id, channel, format, file_sha256, status, youtube_video_id, privacy, started_at, "
               "finished_at) VALUES ('other', 'hard-light', 'main', 'x', 'uploaded', 'hlVid000003', 'private', ?, ?)", db.now(), db.now())
    db.upsert_project("other", "hard-light", "Studio Upload", "story.yaml")
    manual.mark("ff-r-1", "fatal-flaws", "Hubris at Sea", "https://youtu.be/ffVideo0001", None, "unlisted")
    o = overview.overview()
    keys = {v["key"]: v for v in o["videos"]}
    assert keys["pother"]["links"][0]["privacy"] == "public"            # YouTube's word, newer than the upload record
    assert "yt-hlVid000003" not in keys and "yt-ffVideo0001" not in keys  # known videos aren't listed twice
    assert keys["ff-r-1"]["links"][0]["privacy"] == "public"
    assert keys["yt-foShort0001"]["links"][0]["kind"] == "Short" and keys["yt-foShort0001"]["state"] == "out"
    pilot = keys["ppilot"]                                               # same title, not ticked yet: a suggestion
    assert pilot["state"] == "upload" and pilot["suggest"][0]["id"] == "uyVideo0001" and "yt-uyVideo0001" not in keys
    cards = {c["slug"]: c for c in o["channels"]}
    assert cards["hard-light"]["counts"]["on_youtube"] == 60 and cards["fatal-flaws"]["counts"]["on_youtube"] == 1
    assert cards["fatal-flaws"]["synced"]["source"] == "feed"
