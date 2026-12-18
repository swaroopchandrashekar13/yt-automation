"""YouTube Data API quota: what each call costs, what's been used today, and a
check before an upload starts so a half-finished upload never hits the limit.

Costs are from Google's quota table (developers.google.com/youtube/v3/determine_quota_cost,
read 16 Dec 2026): videos.insert has its own bucket of 100 calls a day and costs
1 unit; everything else shares 10,000 units a day. Quota resets at midnight
Pacific time. If Google changes the table, change COSTS here.
"""
from __future__ import annotations

from datetime import datetime, timezone

from .. import db

COSTS = {
    "videos.insert": 1,
    "videos.list": 1,
    "channels.list": 1,
    "playlistItems.list": 1,
    "thumbnails.set": 50,
    "captions.insert": 400,
}
INSERT = "videos.insert"


class QuotaExceeded(RuntimeError):
    pass


def pacific_day(now: datetime | None = None) -> str:
    try:
        from zoneinfo import ZoneInfo

        tz = ZoneInfo("America/Los_Angeles")
    except Exception:  # no tz database (pip install tzdata): Pacific is UTC-8 or UTC-7
        from datetime import timedelta
        tz = timezone(timedelta(hours=-8))
    return (now or datetime.now(timezone.utc)).astimezone(tz).strftime("%Y-%m-%d")


def charge(method: str, project_id: str | None = None) -> None:
    db.execute("INSERT INTO quota (day, method, units, project_id, at) VALUES (?,?,?,?,?)",
               pacific_day(), method, COSTS.get(method, 1), project_id, db.now())


def used_today() -> dict:
    day = pacific_day()
    units = db.row("SELECT COALESCE(SUM(units),0) AS n FROM quota WHERE day=? AND method != ?", day, INSERT)["n"]
    inserts = db.row("SELECT COUNT(*) AS n FROM quota WHERE day=? AND method = ?", day, INSERT)["n"]
    s = db.get_settings()
    return {"day": day, "units": int(units), "units_limit": int(s["quota_units_per_day"]),
            "uploads": int(inserts), "uploads_limit": int(s["quota_uploads_per_day"])}


def upload_cost(with_thumbnail: bool, with_captions: bool) -> int:
    """Shared-bucket units one video upload needs, besides its videos.insert call."""
    return (COSTS["channels.list"] + COSTS["playlistItems.list"] + COSTS["videos.list"]
            + (COSTS["thumbnails.set"] if with_thumbnail else 0) + (COSTS["captions.insert"] if with_captions else 0))


def ensure(uploads: int, units: int) -> None:
    """Stops before starting when today's quota can't cover the whole job."""
    u = used_today()
    if u["uploads"] + uploads > u["uploads_limit"]:
        raise QuotaExceeded(f"Today's upload limit is used up ({u['uploads']} of {u['uploads_limit']} uploads, "
                            f"Pacific day {u['day']}). It resets at midnight Pacific time.")
    if u["units"] + units > u["units_limit"]:
        raise QuotaExceeded(f"Not enough YouTube API quota left today: this needs {units} units and "
                            f"{u['units_limit'] - u['units']} of {u['units_limit']} are left (Pacific day {u['day']}).")
