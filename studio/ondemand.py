"""Run only when there's work: the process stops itself when idle, and Windows starts it again when work is due.

Busy means any of: a story moving through the queue (or one waiting to try again within the hour), a channel whose next
video is due within the hour, a render or an upload, a Creator OS run in progress (Fatal Flaws or a script), or the
dashboard open in a browser (it asks for news every few seconds). After IDLE_MINUTES of none of these, the next wake-up
is booked with Windows Task Scheduler ("Creator Studio") and the process ends. Production switched off, and nothing
to wake for: the booking is removed. Start it yourself any time with start.cmd."""
from __future__ import annotations

import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

from . import config, creator_api, db, production

IDLE_MINUTES = 10
AHEAD = timedelta(hours=1)
TASK = "Creator Studio"
last_request = time.monotonic()


def seen() -> None:
    """A page or an API call: someone is looking."""
    global last_request
    last_request = time.monotonic()


def _creator_runs() -> list[dict]:
    return creator_api.recent_runs(fresh=0) or []


def _at(text) -> datetime | None:
    if not text:
        return None
    t = datetime.fromisoformat(str(text))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def busy(now: datetime | None = None) -> str | None:
    """Why the process should stay on, or None."""
    now = now or production.utcnow()
    if time.monotonic() - last_request < 60:
        return "the dashboard is open"
    if production.uploading() or db.row("SELECT id FROM jobs WHERE status IN ('queued','running') LIMIT 1"):
        return "a video is being made or uploaded"
    if db.get_settings()["production_on"]:
        for it in production.items("status IN ('running','retrying','holding')"):
            if it["status"] == "running" or (_at(it["next_try_at"]) or now) <= now + AHEAD:
                return f"working on {it['title']}"
        for ch in config.load_channels().values():
            st = production.channel_state(ch, now)
            if st["reason"] in (None, "On schedule") and _at(st["next_due"]) <= now + AHEAD:
                return f"{ch.name} has a video due"
    for r in _creator_runs():
        if r["status"] in ("queued", "running", "awaiting_gpu", "awaiting_script"):
            return f"Creator OS is working ({r.get('title') or r['id']})"
        after = _at((r.get("params") or {}).get("_resume_after"))
        if r["status"] == "paused" and after and after <= now + AHEAD:
            return "a Creator OS run resumes soon"
    return None


def next_wake(now: datetime | None = None) -> datetime | None:
    """The earliest time something will need the process: a channel's next video, a story's next try, a paused run."""
    now = now or production.utcnow()
    times = []
    if db.get_settings()["production_on"]:
        for ch in config.load_channels().values():
            st = production.channel_state(ch, now)
            if st["reason"] in (None, "On schedule"):
                times.append(_at(st["next_due"]))
        times += [_at(it["next_try_at"]) for it in production.items("status IN ('retrying','holding')") if it["next_try_at"]]
    times += [_at((r.get("params") or {}).get("_resume_after")) for r in _creator_runs() if r["status"] == "paused"]
    times = [max(t, now + timedelta(minutes=2)) for t in times if t]
    return min(times) if times else None


def book(when: datetime | None, run=subprocess.run) -> str:
    """Asks Windows to start everything at `when` (or forgets the booking when there's nothing to wake for)."""
    if sys.platform != "win32":
        return "Automatic start-up is only set up on Windows."
    if when is None:
        run(["powershell", "-NoProfile", "-Command", f"Unregister-ScheduledTask -TaskName '{TASK}' -Confirm:$false -ErrorAction SilentlyContinue"],
            capture_output=True, text=True)
        return "Nothing is due, so it won't start by itself. Run start.cmd when you want it."
    local = when.astimezone().strftime("%Y-%m-%dT%H:%M:%S")
    script = config.ROOT / "scripts" / "start-all.ps1"
    ps = (f"$a = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument '-NoProfile -ExecutionPolicy Bypass -WindowStyle Minimized "
          f"-File \"{script}\" -Background' -WorkingDirectory '{config.ROOT}'; "
          f"$t = New-ScheduledTaskTrigger -Once -At ([datetime]::Parse('{local}')); "
          "$s = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
          "-ExecutionTimeLimit ([TimeSpan]::Zero); "
          f"Register-ScheduledTask -TaskName '{TASK}' -Action $a -Trigger $t -Settings $s -Force | Out-Null")
    out = run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
    if out.returncode != 0:
        return f"Couldn't book the next start with Windows: {(out.stderr or '').strip()[:300]}"
    return f"It starts again by itself at {when.astimezone().strftime('%a %d %b %H:%M')}."


def watch(stop, every: float = 60, idle_minutes: float = IDLE_MINUTES, sleep=time.sleep) -> None:
    """Ends the process after idle_minutes with nothing to do."""
    quiet = 0.0
    while True:
        sleep(every)
        try:
            reason = busy()
        except Exception as exc:  # noqa: BLE001 - when in doubt, stay on
            reason = f"couldn't tell ({exc})"
        quiet = 0.0 if reason else quiet + every
        if quiet >= idle_minutes * 60:
            message = book(next_wake())
            production.log(None, f"Stopped, nothing to do. {message}")
            print(f"\nNothing to do, so it's stopping. {message}", flush=True)
            stop()
            return
