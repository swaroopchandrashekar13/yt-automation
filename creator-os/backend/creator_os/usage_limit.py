"""A subscription plan's usage limit is a pause, not a failure.

Claude Code says "You've hit your 5-hour limit · resets 12:30pm (Asia/Kolkata)" (Codex says something similar). A run
that meets it is paused with the time to try again; the worker puts it back in the queue after that, and it carries on
from the step it was on. Nothing is lost and nobody has to press Resume."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

LIMIT = re.compile(r"hit your (?:[\w-]+ )?(?:usage )?limit|usage limit (?:reached|exceeded)|rate limit reached for your plan|out of (?:usage|credits)", re.I)
RESET = re.compile(r"resets?\s+(?:at\s+)?(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>am|pm)?(?:\s*\((?P<tz>[\w/+-]+)\))?", re.I)
MARGIN = timedelta(minutes=5)
FALLBACK = timedelta(hours=1)


def is_usage_limit(text: str) -> bool:
    return bool(LIMIT.search(text or ""))


def resume_after(text: str, now: datetime | None = None) -> datetime:
    """When to try again (UTC, naive like the database): the reset time the message names, plus a margin; else an hour.
    `now` is when the message arrived: a named time that has passed means the same time tomorrow."""
    now = now or datetime.now(timezone.utc)
    m = RESET.search(text or "")
    if not m:
        return (now + FALLBACK).replace(tzinfo=None)
    h, mi = int(m["h"]), int(m["m"] or 0)
    if m["ap"]:
        h = h % 12 + (12 if m["ap"].lower() == "pm" else 0)
    try:
        from zoneinfo import ZoneInfo

        tz = ZoneInfo(m["tz"]) if m["tz"] else None
    except Exception:  # noqa: BLE001 - an unknown zone: read it as this computer's local time
        tz = None
    local_now = now.astimezone(tz) if tz else now.astimezone()
    at = local_now.replace(hour=h % 24, minute=mi, second=0, microsecond=0)
    if at <= local_now:
        at += timedelta(days=1)
    return (at + MARGIN).astimezone(timezone.utc).replace(tzinfo=None)
