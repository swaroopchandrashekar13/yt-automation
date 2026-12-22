"""The release plan for an episode with a Shorts series (growth strategy v2): what to publish on which day, and which
Related video link to set or change in YouTube Studio.

Uploads stay Private until the YouTube API audit, and YouTube has no API for a Short's Related video, so the owner
publishes and links by hand, on a desktop. The episode and Part 1 go out together on the channel's next publishing
day; each later part goes out a day after the one before:

* Day 1: publish the episode and Part 1; Part 1's Related video is the episode; pin the comments.
* Day 2: publish Part 2, linked to the episode; change Part 1's Related video to Part 2.
* Day 3: publish Part 3, linked to the episode; change Part 2's Related video to Part 3."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .config import WEEKDAYS, Channel

NOTE = ("Uploads stay Private until the YouTube API audit, so publishing and Related video links are done by hand in YouTube "
        "Studio on a desktop. A Related video must be public or unlisted, and the channel needs advanced features.")


def next_slot(channel: Channel, after: datetime | None = None) -> datetime:
    """The channel's next publishing day and time (episode.days, episode.time, episode.timezone)."""
    ep = channel.episode or {}
    tz = ZoneInfo(str(ep.get("timezone", "Asia/Kolkata")))
    days = {WEEKDAYS.index(str(d).strip().lower()[:3]) for d in ep.get("days") or [] if str(d).strip().lower()[:3] in WEEKDAYS} or {1, 4}
    hh, mm = (int(x) for x in str(ep.get("time", "20:30")).split(":"))
    now = (after or datetime.now(tz)).astimezone(tz)
    for i in range(8):
        slot = (now + timedelta(days=i)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        if slot.weekday() in days and slot > now:
            return slot
    return now + timedelta(days=1)


def pinned_comment(part_titles: list[str], long_title: str, question: str) -> str:
    order = "\n".join(f"{i}. {t}" for i, t in enumerate(part_titles, 1))
    q = (question or "What would you have done?").rstrip(" ?")
    return f"Watch in order:\n{order}\n{len(part_titles) + 1}. Full episode: {long_title}\n\n{q}?"


def plan(channel: Channel, long_title: str, part_titles: list[str], question: str, start: datetime | None = None) -> dict:
    day1 = start or next_slot(channel)
    days = []
    for i, t in enumerate(part_titles, 1):
        steps = [f"Publish the full episode: {long_title}", "Pin the episode's question as a comment on the full episode"] if i == 1 else []
        steps.append(f"Publish Part {i}: {t}")
        steps.append(f"Set Part {i}'s Related video to the full episode")
        if i > 1:
            steps.append(f"Change Part {i - 1}'s Related video to Part {i}")
        steps.append(f"Pin the comment on Part {i}")
        days.append({"day": i, "when": (day1 + timedelta(days=i - 1)).isoformat(timespec="minutes"), "steps": steps})
    return {"timezone": str(day1.tzinfo), "days": days, "parts": len(part_titles), "note": NOTE,
            "pinned_comment": pinned_comment(part_titles, long_title, question)}


def as_text(p: dict) -> str:
    lines = ["# Release plan", "", p["note"], ""]
    for d in p["days"]:
        lines.append(f"## Day {d['day']}: {d['when']} ({p['timezone']})")
        lines += [f"- [ ] {s}" for s in d["steps"]]
        lines.append("")
    lines += ["## Pinned comment", "", p["pinned_comment"], ""]
    return "\n".join(lines)
