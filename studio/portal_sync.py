"""Shows the four-channel dashboard on the owner's portal (portal.swaroopchand.in), and brings back ticks made there.

Set up with two lines in studio.env, copied from the portal's YouTube channels page:

    PORTAL_URL=https://portal.swaroopchand.in
    PORTAL_SYNC_KEY=tfs_...

The studio always calls the portal; the portal never calls the studio, so nothing on this computer is opened to the
internet. About once a minute the studio sends the dashboard (only when it changed, and every ten minutes anyway),
together with the results of the ticks it applied last time. The portal answers with the "Mark as uploaded" and undo
ticks waiting for it, which go through manual.mark and manual.unmark exactly like a tick on the studio's own page.

What leaves this computer is the dashboard the front page shows, without its file paths or the Creator OS address.
Nothing is ever written to Creator OS: a Fatal Flaws tick is stored here only, as on the studio's own page.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from urllib.parse import urlparse

from . import manual, overview

log = logging.getLogger("studio.portal")

PATH = "/api/studio/sync"
VERSION = "creator-studio"
RESEND_EVERY = 600       # seconds: the dashboard goes again at least this often, even unchanged
DEFAULT_EVERY = 60       # seconds between calls when the portal doesn't say
REFUSED_WAIT = 600       # seconds to wait after the portal refuses the key
MAX_WAIT = 600           # longest back-off after failed calls
LOCAL = ("localhost", "127.0.0.1", "::1")


class BadSettings(ValueError):
    pass


def settings() -> tuple[str, str] | None:
    """The portal's address and the sync key from studio.env, or None when the portal isn't set up.
    BadSettings when they are set but can't be used."""
    url = os.environ.get("PORTAL_URL", "").strip().rstrip("/")
    key = os.environ.get("PORTAL_SYNC_KEY", "").strip()
    if not url and not key:
        return None
    if not url or not key:
        raise BadSettings("Set both PORTAL_URL and PORTAL_SYNC_KEY in studio.env, or neither.")
    if not key.startswith("tfs_"):
        raise BadSettings("PORTAL_SYNC_KEY should start with tfs_. Copy it from the portal's YouTube channels page.")
    parts = urlparse(url)
    if not parts.hostname or parts.path not in ("", "/") or parts.query or parts.username or parts.password:
        raise BadSettings("PORTAL_URL should be just the portal's address, like https://portal.swaroopchand.in")
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in LOCAL):
        raise BadSettings("PORTAL_URL has to start with https:// so the sync key isn't sent in the clear.")
    return url, key


def _scrub(value):
    """The dashboard without anything that only makes sense on this computer: file paths and local addresses."""
    if isinstance(value, dict):
        return {k: _scrub(v) for k, v in value.items() if k not in ("files", "creator_url", "path", "project_id")}
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    return value


def snapshot(problem: str | None = None) -> dict:
    return _scrub({**overview.overview(), "problem": problem})


def fingerprint(data: dict) -> str:
    """What decides whether the dashboard changed. A channel that is due now has "now" as its next_due, which moves
    every second; that alone isn't a change worth sending."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    channels = [{**ch, "next_due": "due"} if str(ch.get("next_due") or "~") <= now else ch
                for ch in data.get("channels") or [] if isinstance(ch, dict)]
    return hashlib.sha256(json.dumps({**data, "channels": channels}, sort_keys=True, default=str).encode()).hexdigest()


def apply(ticks: list[dict]) -> list[dict]:
    """Applies ticks from the portal. Each one gets a result to send back: ok, or why not."""
    results = []
    for t in ticks:
        tick_id = str(t.get("id") or "")
        if not tick_id:
            continue
        try:
            if t.get("action") == "mark":
                manual.mark(t.get("key"), t.get("channel"), t.get("title"), t.get("video"), t.get("short"),
                            t.get("privacy") or "public")
            elif t.get("action") == "undo":
                try:
                    manual.unmark(t.get("key"))
                except ValueError as exc:
                    if "wasn't marked" not in str(exc):   # already taken back: that is what was asked
                        raise
            else:
                raise ValueError("The studio doesn't know that kind of tick.")
            results.append({"id": tick_id, "ok": True, "error": None})
        except ValueError as exc:                        # BadLink is a ValueError too
            results.append({"id": tick_id, "ok": False, "error": str(exc)[:300]})
        except Exception:                                # noqa: BLE001 - one bad tick mustn't stop the rest
            log.exception("A tick from the portal couldn't be applied")
            results.append({"id": tick_id, "ok": False, "error": "The studio hit an error applying this tick."})
    return results


def _post(url: str, key: str, body: dict) -> tuple[int, dict]:
    import httpx

    r = httpx.post(url + PATH, json=body, timeout=30, follow_redirects=False,
                   headers={"Authorization": f"Bearer {key}", "User-Agent": VERSION})
    try:
        data = r.json() if r.status_code == 200 else {}
    except ValueError:
        data = {}
    return r.status_code, data


class Syncer:
    def __init__(self, url: str, key: str, problem: Callable[[], str | None] = lambda: None,
                 post: Callable[[str, str, dict], tuple[int, dict]] = _post, clock: Callable[[], float] = time.monotonic):
        self.url, self.key, self.problem, self.post, self.clock = url, key, problem, post, clock
        self.sent_hash: str | None = None
        self.sent_at = 0.0
        self.results: list[dict] = []    # applied ticks the portal hasn't heard about yet
        self.failures = 0
        self.last_error: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def once(self) -> float:
        """One call to the portal. Returns how many seconds to wait before the next one."""
        try:
            data = snapshot(self.problem())
        except Exception:                                # noqa: BLE001
            log.exception("The dashboard couldn't be put together for the portal")
            data = None
        body: dict = {"version": VERSION, "results": self.results[:200]}
        from . import portal_jobs
        try:
            body["production"] = portal_jobs.reports()
        except Exception:
            log.exception("The production queue could not be read")
        digest = None
        if data is not None:
            digest = fingerprint(data)
            if digest != self.sent_hash or self.clock() - self.sent_at >= RESEND_EVERY:
                body["snapshot"] = data
        try:
            status, answer = self.post(self.url, self.key, body)
        except Exception as exc:                         # noqa: BLE001 - offline, portal down, DNS: try again later
            return self._failed(f"The portal couldn't be reached ({type(exc).__name__}).")
        if status == 401:
            self.failures += 1
            self.last_error = "The portal refused the sync key. Make a new one on its YouTube channels page."
            log.warning(self.last_error)
            return REFUSED_WAIT
        if status != 200:
            return self._failed(f"The portal answered {status}.")
        self.failures, self.last_error = 0, None
        self.results = self.results[200:]
        if "snapshot" in body:
            self.sent_hash, self.sent_at = digest, self.clock()
        self.results += apply(answer.get("ticks") or [])
        if "production" in body and answer.get("production"):
            try:
                portal_jobs.advance(answer["production"])
            except Exception:
                log.exception("The production queue could not advance")
        every = answer.get("every_seconds")
        every = every if isinstance(every, int) and 10 <= every <= 3600 else DEFAULT_EVERY
        return 2 if self.results else every            # report applied ticks soon

    def _failed(self, why: str) -> float:
        self.failures += 1
        self.last_error = why
        if self.failures in (1, 10) or self.failures % 60 == 0:
            log.warning(why)
        return min(DEFAULT_EVERY * 2 ** min(self.failures - 1, 4), MAX_WAIT)

    def run(self) -> None:
        wait = 5.0                                       # let the studio finish starting
        while not self._stop.wait(wait):
            wait = self.once()

    def start(self) -> None:
        self._thread = threading.Thread(target=self.run, name="portal-sync", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()


def start(problem: Callable[[], str | None] = lambda: None) -> Syncer | None:
    """Starts sending the dashboard to the portal, when studio.env says where. None when it isn't set up."""
    try:
        found = settings()
    except BadSettings as exc:
        log.warning("Not sending the dashboard to the portal: %s", exc)
        return None
    if not found:
        return None
    syncer = Syncer(*found, problem=problem)
    syncer.start()
    log.info("Sending the dashboard to %s", found[0])
    return syncer
