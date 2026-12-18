"""Running only when there's work: one process for both apps, stopping when idle, waking for the next job."""
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from studio import ondemand, production

NOW = datetime(2027, 1, 12, 9, 0, tzinfo=timezone.utc)
REAL_BOOK, REAL_KEEP_RUNNING, REAL_STAY_AWAKE = ondemand.book, ondemand.keep_running, ondemand.stay_awake  # conftest swaps them


def cadence(monkeypatch, **per_week):
    """Fixes each channel's videos a week for the test, whatever the profiles say today."""
    from studio import config
    chans = config.load_channels()
    for slug, n in per_week.items():
        chans[slug.replace("_", "-")].cadence["per_week"] = n
    monkeypatch.setattr(config, "load_channels", lambda: chans)


@pytest.fixture()
def quiet(monkeypatch):
    monkeypatch.setattr(ondemand, "last_request", time.monotonic() - 3600)
    monkeypatch.setattr(ondemand, "_creator_runs", lambda: [])
    production.sync_topics()
    return monkeypatch


def test_idle_with_nothing_due(quiet):
    cadence(quiet, hard_light=2, the_unseen_years=2, fortune_and_folly=1)
    production.set_production(True)
    for it in production.items():                              # every channel made a video yesterday
        production.update(it["id"], status="reviewed", started_at=production.stamp(NOW - timedelta(hours=20)))
        break
    for slug in ("hard-light", "the-unseen-years", "fortune-and-folly"):
        i = production.add_topic(slug, f"Done on {slug}")
        production.update(i, status="reviewed", started_at=production.stamp(NOW - timedelta(hours=20)))
    assert ondemand.busy(NOW) is None
    wake = ondemand.next_wake(NOW)
    assert wake == NOW - timedelta(hours=20) + timedelta(days=3.5)          # the twice-a-week channels come first


@pytest.mark.parametrize("make_busy, why, on", [
    (lambda m: m.setattr(ondemand, "last_request", time.monotonic()), "dashboard", False),
    (lambda m: m.setattr(ondemand, "_creator_runs", lambda: [{"id": "r", "status": "running", "params": {}}]), "Creator OS", False),
    (lambda m: production.start_item(production.add_topic("hard-light", "X"), "go"), "working on", True),
])
def test_stays_on_while_anything_is_happening(quiet, make_busy, why, on):
    production.set_production(on)   # Fatal Flaws and the dashboard keep it on even with production off
    make_busy(quiet)
    assert why in (ondemand.busy() or "")


def test_a_channel_due_soon_keeps_it_on(quiet):
    production.set_production(True)
    assert "has a video due" in ondemand.busy(NOW)        # nothing made yet: every channel is due now


def test_nothing_to_wake_for_when_production_is_off(quiet):
    production.set_production(False)
    assert ondemand.busy(NOW) is None and ondemand.next_wake(NOW) is None
    calls = []
    quiet.setattr(ondemand.sys, "platform", "win32")      # the booking is Windows-only; pretend, so this runs anywhere
    msg = REAL_BOOK(None, run=lambda *a, **k: calls.append(a[0]))
    assert "won't start by itself" in msg and "Unregister-ScheduledTask" in calls[0][-1]


def test_booking_the_next_start(monkeypatch):
    calls = []

    class Ok:
        returncode, stderr = 0, ""
    monkeypatch.setattr(ondemand.sys, "platform", "win32")
    msg = REAL_BOOK(NOW, run=lambda *a, **k: calls.append(a[0]) or Ok())
    ps = calls[0][-1]
    assert "Register-ScheduledTask -TaskName 'Creator Studio'" in ps and "-WakeToRun" in ps and "-Background" in ps
    assert NOW.astimezone().strftime("%Y-%m-%dT%H:%M") in ps and "starts again by itself" in msg


def test_stops_after_ten_quiet_minutes(quiet):
    production.set_production(False)
    stopped, naps = [], []
    quiet.setattr(ondemand, "book", lambda when: "booked")
    ondemand.watch(lambda: stopped.append(1), every=60, sleep=naps.append)
    assert stopped == [1] and len(naps) == ondemand.IDLE_MINUTES
    assert "Stopped, nothing to do" in production.activity()[0]["text"]


def test_one_process_serves_both_and_stopping_one_stops_both():
    import socket

    import httpx
    from fastapi import FastAPI

    from studio import together

    def app(name):
        a = FastAPI()
        a.get("/")(lambda: {"app": name})
        return a

    ports = []
    for _ in range(2):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        ports.append(s.getsockname()[1])
        s.close()
    t = threading.Thread(target=together.run, kwargs=dict(creator_home=None, port=ports[1], creator_port=ports[0], on_demand=False,
                                                          apps=(app("creator"), app("studio"))), daemon=True)
    t.start()
    got = {}
    for _ in range(100):
        try:
            got = {p: httpx.get(f"http://127.0.0.1:{p}/").json()["app"] for p in ports}
            break
        except httpx.HTTPError:
            time.sleep(0.1)
    assert got == {ports[0]: "creator", ports[1]: "studio"}
    together.servers[1].should_exit = True                   # the dashboard stops...
    t.join(10)
    assert not t.is_alive()                                  # ...and so does Creator OS


def test_fatal_flaws_shows_on_the_front_page_but_is_left_to_creator_os(monkeypatch):
    from studio import creator_api
    runs = [{"id": "ff1", "title": "Teton Dam", "status": "running", "current_step": "render_scenes", "params": {}},
            {"id": "ff2", "title": "Quebec Bridge", "status": "awaiting_approval", "current_step": "await_approval", "params": {}},
            {"id": "s1", "title": "A studio script", "status": "running", "current_step": "research", "params": {"stop_after": "script"}}]
    monkeypatch.setattr(creator_api, "call", lambda *a, **k: runs)
    s = production.summary()
    ff = next(c for c in s["channels"] if c["slug"] == "fatal-flaws")
    assert (ff["in_progress"], ff["review"], ff["stages"]) == (1, 1, ["Visuals"])
    rows = [v for v in s["videos"] if v["channel"] == "fatal-flaws"]
    assert {v["title"] for v in rows} == {"Teton Dam", "Quebec Bridge"} and all(v["external"] for v in rows)
    assert s["total"]["in_progress"] == sum(c["in_progress"] for c in s["channels"])


def test_finished_stories_keep_their_video_but_lose_the_working_files(tmp_path):
    from studio import config
    out = config.OUTPUT_DIR / "p"
    for f in ("cache/clips/a.mp4", "work/voice/b.wav", "p.mp4", "p-short.mp4", "thumbnail.jpg", "frames/scene-01.png",
              "frames/scene-01-preview.jpg", "frames-short/scene-02.png"):
        (out / f).parent.mkdir(parents=True, exist_ok=True)
        (out / f).write_bytes(b"x" * 100)
    assert production.tidy("p") == 400
    assert sorted(str(p.relative_to(out)).replace("\\", "/") for p in out.rglob("*") if p.is_file()) == [
        "frames/scene-01-preview.jpg", "p-short.mp4", "p.mp4", "thumbnail.jpg"]


# --- always on ---------------------------------------------------------------------

def test_always_on_is_the_default():
    import inspect

    from studio import together
    assert inspect.signature(together.run).parameters["on_demand"].default is False


def test_windows_starts_it_at_sign_in_and_checks_on_it(monkeypatch):
    calls = []

    class Ok:
        returncode, stderr = 0, ""
    monkeypatch.setattr(ondemand.sys, "platform", "win32")
    msg = REAL_KEEP_RUNNING(run=lambda *a, **k: calls.append(a[0]) or Ok())
    ps = calls[0][-1]
    assert "Register-ScheduledTask -TaskName 'Creator Studio'" in ps and "-AtLogOn" in ps
    assert f"-RepetitionInterval (New-TimeSpan -Minutes {ondemand.WATCHDOG_MINUTES})" in ps
    assert "-m studio keep-on" in ps and "-MultipleInstances IgnoreNew" in ps and "-WakeToRun" not in ps
    assert "Always on" in msg


def test_the_check_starts_it_only_when_it_is_not_running(monkeypatch):
    started = []
    monkeypatch.setattr(ondemand, "running", lambda port=8800: True)
    assert ondemand.start_if_stopped(popen=lambda *a, **k: started.append(a[0])) is False and not started
    monkeypatch.setattr(ondemand, "running", lambda port=8800: False)
    assert ondemand.start_if_stopped(popen=lambda *a, **k: started.append(a[0])) is True
    assert started[0][-3:] == ["-Background", "-Port", "8800"] and started[0][-4].endswith("start-all.ps1")


def test_the_computer_stays_awake_only_while_a_video_is_being_made(quiet):
    states = []
    REAL_STAY_AWAKE(sleep=lambda s: None, set_state=states.append, rounds=1)
    production.start_item(production.add_topic("hard-light", "X"), "go")
    REAL_STAY_AWAKE(sleep=lambda s: None, set_state=states.append, rounds=1)
    assert states == [ondemand.ES_CONTINUOUS, ondemand.ES_CONTINUOUS | ondemand.ES_SYSTEM_REQUIRED]
