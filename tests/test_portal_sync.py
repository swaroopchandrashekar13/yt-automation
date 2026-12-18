"""Sending the dashboard to the owner's portal, and bringing back ticks made there. The studio always calls the portal
(never the other way round), sends no file paths, and never writes to Creator OS."""
import json

import pytest

from studio import manual, portal_sync


def a_finished_story():
    from studio import config, db
    db.upsert_project("pilot", "hard-light", "Pilot Title", "story.yaml")
    out = config.OUTPUT_DIR / "pilot"
    out.mkdir(parents=True)
    (out / "pilot.mp4").write_bytes(b"v")
    (out / "metadata.json").write_text(json.dumps({"title": "Pilot Title On YouTube", "description": "About it.",
                                                    "tags": ["one", "two"], "video_file": "pilot.mp4"}), encoding="utf-8")
    db.set_project("pilot", video_path=str(out / "pilot.mp4"))
    return out


class Portal:
    """A stand-in for the portal: remembers every call and answers with waiting ticks."""

    def __init__(self, ticks=(), status=200):
        self.calls, self.ticks, self.status = [], list(ticks), status

    def __call__(self, url, key, body):
        self.calls.append((url, key, json.loads(json.dumps(body))))
        for r in body.get("results", []):
            self.ticks = [t for t in self.ticks if t["id"] != r["id"]]
        return self.status, {"ticks": self.ticks, "every_seconds": 60} if self.status == 200 else {}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.mark.parametrize("env, found", [
    ({}, None),
    ({"PORTAL_URL": "https://portal.swaroopchand.in/", "PORTAL_SYNC_KEY": "tfs_abc"},
     ("https://portal.swaroopchand.in", "tfs_abc")),
    ({"PORTAL_URL": "http://127.0.0.1:8000", "PORTAL_SYNC_KEY": "tfs_abc"}, ("http://127.0.0.1:8000", "tfs_abc")),
])
def test_settings_come_from_studio_env(monkeypatch, env, found):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert portal_sync.settings() == found


@pytest.mark.parametrize("env", [
    {"PORTAL_URL": "https://portal.swaroopchand.in"},
    {"PORTAL_SYNC_KEY": "tfs_abc"},
    {"PORTAL_URL": "http://portal.swaroopchand.in", "PORTAL_SYNC_KEY": "tfs_abc"},     # key would go in the clear
    {"PORTAL_URL": "https://portal.swaroopchand.in/api", "PORTAL_SYNC_KEY": "tfs_abc"},
    {"PORTAL_URL": "https://user:pw@portal.swaroopchand.in", "PORTAL_SYNC_KEY": "tfs_abc"},
    {"PORTAL_URL": "https://portal.swaroopchand.in", "PORTAL_SYNC_KEY": "abc"},
])
def test_unusable_settings_are_refused(monkeypatch, env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(portal_sync.BadSettings):
        portal_sync.settings()
    assert portal_sync.start() is None                   # the studio still starts, without the portal


def test_the_dashboard_goes_without_file_paths_or_local_addresses():
    out = a_finished_story()
    portal = Portal()
    portal_sync.Syncer("https://portal.example", "tfs_k", problem=lambda: "Paused", post=portal).once()
    url, key, body = portal.calls[0]
    assert (url, key) == ("https://portal.example", "tfs_k")
    sent = json.dumps(body["snapshot"])
    assert str(out) not in sent and "pilot.mp4" not in sent and "127.0.0.1" not in sent
    assert body["snapshot"]["problem"] == "Paused"
    v = next(v for v in body["snapshot"]["videos"] if v["key"] == "ppilot")
    assert v["state"] == "upload" and v["meta"]["title"] == "Pilot Title On YouTube" and "files" not in v


def test_an_unchanged_dashboard_is_sent_again_only_now_and_then():
    clock = Clock()
    portal = Portal()
    s = portal_sync.Syncer("https://portal.example", "tfs_k", post=portal, clock=clock)
    assert s.once() == 60 and "snapshot" in portal.calls[-1][2]
    s.once()
    assert "snapshot" not in portal.calls[-1][2]
    clock.now += portal_sync.RESEND_EVERY
    s.once()
    assert "snapshot" in portal.calls[-1][2]


def test_a_channel_that_is_due_now_isnt_a_change():
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    due = lambda t: {"channels": [{"slug": "hard-light", "next_due": t.isoformat(timespec="seconds")}], "videos": []}
    assert portal_sync.fingerprint(due(now - timedelta(seconds=5))) == portal_sync.fingerprint(due(now))
    later = now + timedelta(days=2)
    assert portal_sync.fingerprint(due(later)) != portal_sync.fingerprint(due(later + timedelta(days=1)))


def test_a_mark_from_the_portal_is_applied_and_reported(monkeypatch):
    from studio import creator_api
    real_call = creator_api.call

    def read_only(method, path, *a, **k):
        if method != "GET":
            pytest.fail(f"Creator OS was sent {method} {path}")
        return real_call(method, path, *a, **k)
    monkeypatch.setattr(creator_api, "call", read_only)
    a_finished_story()
    portal = Portal(ticks=[
        {"id": "t1", "action": "mark", "key": "ppilot", "channel": "hard-light", "title": "Pilot Title",
         "video": "PilotVid001", "short": None, "privacy": "unlisted"},
        {"id": "t2", "action": "mark", "key": "ff-run9", "channel": "fatal-flaws", "title": "Hubris at Sea",
         "video": None, "short": None, "privacy": "public"},
        {"id": "t3", "action": "mark", "key": "q999", "channel": "hard-light", "title": "Gone", "video": None,
         "short": None, "privacy": "public"},
    ])
    s = portal_sync.Syncer("https://portal.example", "tfs_k", post=portal)
    assert s.once() == 2                                 # results go back soon, not in a minute
    ticks = manual.ticks()
    assert (ticks["ppilot"]["video_id"], ticks["ppilot"]["privacy"]) == ("PilotVid001", "unlisted")
    assert ticks["ff-run9"]["run_id"] == "run9"           # kept in the studio only
    s.once()
    results = {r["id"]: r for r in portal.calls[-1][2]["results"]}
    assert results["t1"]["ok"] and results["t2"]["ok"]
    assert not results["t3"]["ok"] and "queue" in results["t3"]["error"]
    v = next(v for v in portal.calls[-1][2]["snapshot"]["videos"] if v["key"] == "ppilot")
    assert v["state"] == "out" and v["links"][0]["watch"].endswith("PilotVid001")
    assert s.once() == 60 and portal.calls[-1][2]["results"] == []


def test_an_undo_from_the_portal_takes_the_tick_back_even_twice():
    a_finished_story()
    manual.mark("ppilot", "hard-light", "Pilot Title", "PilotVid001")
    undo = {"id": "u1", "action": "undo", "key": "ppilot", "channel": "hard-light", "title": "Pilot Title",
            "video": None, "short": None, "privacy": "public"}
    assert portal_sync.apply([undo]) == [{"id": "u1", "ok": True, "error": None}]
    assert "ppilot" not in manual.ticks()
    assert portal_sync.apply([undo]) == [{"id": "u1", "ok": True, "error": None}]   # already undone is fine


def test_bad_ticks_get_a_reason_and_dont_stop_the_others():
    found = portal_sync.apply([
        {"id": "a", "action": "mark", "key": "x1", "channel": "hard-light", "title": "T", "privacy": "public"},
        {"id": "b", "action": "delete", "key": "ff-r1", "channel": "fatal-flaws", "title": "T"},
        {"action": "mark", "key": "ff-r2", "channel": "fatal-flaws", "title": "T"},      # no id: skipped
        {"id": "c", "action": "mark", "key": "ff-r3", "channel": "fatal-flaws", "title": "T",
         "video": "https://evil.example/watch?v=abcDEF12345", "privacy": "public"},
        {"id": "d", "action": "mark", "key": "ff-r4", "channel": "fatal-flaws", "title": "T", "privacy": "public"},
    ])
    assert [(r["id"], r["ok"]) for r in found] == [("a", False), ("b", False), ("c", False), ("d", True)]
    assert "YouTube link" in found[2]["error"]


def test_when_the_portal_is_away_ticks_wait_and_the_studio_backs_off():
    a_finished_story()
    s = portal_sync.Syncer("https://portal.example", "tfs_k", post=Portal())
    s.results = [{"id": "t1", "ok": True, "error": None}]

    def offline(url, key, body):
        raise OSError("no network")
    s.post = offline
    waits = [s.once() for _ in range(6)]
    assert waits[0] == 60 and waits == sorted(waits) and waits[-1] == portal_sync.MAX_WAIT
    assert s.results and "couldn't be reached" in s.last_error
    portal = Portal()
    s.post = portal
    s.once()
    assert portal.calls[0][2]["results"] == [{"id": "t1", "ok": True, "error": None}] and s.results == []


def test_a_refused_key_waits_and_says_why():
    s = portal_sync.Syncer("https://portal.example", "tfs_old", post=Portal(status=401))
    assert s.once() == portal_sync.REFUSED_WAIT and "sync key" in s.last_error


def test_the_studio_starts_sending_only_when_set_up(monkeypatch):
    assert portal_sync.start() is None
    started = []
    monkeypatch.setattr(portal_sync.Syncer, "start", lambda self: started.append(self))
    monkeypatch.setenv("PORTAL_URL", "https://portal.swaroopchand.in")
    monkeypatch.setenv("PORTAL_SYNC_KEY", "tfs_abc")
    s = portal_sync.start()
    assert started == [s] and (s.url, s.key) == ("https://portal.swaroopchand.in", "tfs_abc")
