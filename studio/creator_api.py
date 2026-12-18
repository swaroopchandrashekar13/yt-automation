"""A small client for Creator OS's HTTP API: start a research-and-script run, follow it, resume it.

The address is CREATOR_OS_URL (studio.env), http://127.0.0.1:8000 by default: the Creator OS that `studio together`
runs in the same process. The owner token is read from that Creator OS's own backend/.env."""
from __future__ import annotations

import os
from pathlib import Path

from .creator_os import creator_os_home


class Unavailable(RuntimeError):
    """Creator OS isn't running, or isn't the one this studio is set up with. Waiting fixes it; retrying a story doesn't."""


class Refused(RuntimeError):
    """Creator OS answered and said no."""


def base_url() -> str:
    return os.environ.get("CREATOR_OS_URL", "http://127.0.0.1:8000").rstrip("/")


def owner_token() -> str:
    env: Path = creator_os_home() / "backend" / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            if line.startswith("CREATOR_OS_OWNER_TOKEN="):
                return line.split("=", 1)[1].strip().strip("\"'")
    return ""


def call(method: str, path: str, body: dict | None = None, timeout: float = 20):
    import httpx

    try:
        r = httpx.request(method, base_url() + path, json=body, timeout=timeout,
                          headers={"Authorization": f"Bearer {owner_token()}"})
    except httpx.HTTPError as exc:
        raise Unavailable(f"Creator OS isn't answering at {base_url()}. Start everything with .\\start.cmd.") from exc
    if r.status_code == 401:
        raise Unavailable(f"The Creator OS at {base_url()} isn't the one this studio is set up with (owner token refused). "
                          "Check CREATOR_OS_HOME and CREATOR_OS_URL in studio.env.")
    if r.status_code >= 500:
        raise Unavailable(f"Creator OS had an error (HTTP {r.status_code}).")
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        raise Refused(str(detail)[:400])
    return r.json()


def start(ref: str, title: str, angle: str, channel: dict) -> str:
    """Starts a script-only run for a studio channel. Asking again with the same ref returns the same run."""
    return call("POST", "/api/runs", {"topic_title": title[:150], "topic_angle": angle[:300], "stop_after": "script",
                                      "client_ref": ref, "channel": channel, "visuals": "motion_graphics"})["run_id"]


def run(run_id: str) -> dict:
    return call("GET", f"/api/runs/{run_id}")


def resume(run_id: str) -> None:
    call("POST", f"/api/runs/{run_id}/resume")


def cancel(run_id: str) -> None:
    call("POST", f"/api/runs/{run_id}/cancel")


_seen: dict = {}


def _remembered(path: str, fresh: float, gone: float):
    """A GET answer from Creator OS, remembered for a few seconds; None when it isn't running. Asking a stopped server
    takes Windows about two seconds, so a failed look is remembered a little longer."""
    import time

    now = time.monotonic()
    seen = _seen.get(path)
    if seen and now - seen["at"] < (fresh if seen["value"] is not None else gone):
        return seen["value"]
    try:
        value = call("GET", path, timeout=5)
    except (Unavailable, Refused):
        value = None
    _seen[path] = {"at": now, "value": value}
    return value


def recent_runs(fresh: float = 8, gone: float = 30) -> list[dict] | None:
    """Creator OS's latest runs; None when it isn't running."""
    return _remembered("/api/runs?limit=100", fresh, gone)


def publications(fresh: float = 30, gone: float = 30) -> list[dict] | None:
    """Creator OS's YouTube uploads (Fatal Flaws), read only; None when it isn't running."""
    return _remembered("/api/publications", fresh, gone)


def costs() -> dict:
    return call("GET", "/api/costs", timeout=3)
