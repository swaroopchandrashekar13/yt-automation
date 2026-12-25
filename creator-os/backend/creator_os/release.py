"""Validate an owner-selected schedule before any upload or approval mutation."""
from datetime import datetime, timezone

from pydantic import TypeAdapter

from .config import get_settings
from .db import Publication, Video, session


def validate_schedule(run_id, ids, schedule, *, shared=None, privacy="private", creator=False):
    if not ids or len(ids) != len(set(ids)):
        raise ValueError("Select distinct videos")
    if shared and schedule:
        raise ValueError("Choose one scheduling mode")
    if shared and len(ids) > 1:
        raise ValueError("Use separate times for each video")
    if creator and len(ids) > 1 and privacy == "public" and not schedule:
        raise ValueError("Stage privately or schedule each creator video separately")
    if shared:
        schedule = {ids[0]: shared}
    if schedule and set(schedule) != set(ids):
        raise ValueError("Set a release time for every selected video")
    if privacy not in ("private", "public", "unlisted"):
        raise ValueError("Invalid privacy")
    dates = TypeAdapter(dict[str, datetime]).validate_python(schedule or {})
    with session() as db:
        videos = {v.id: v for v in db.query(Video).filter_by(run_id=run_id)}
        if not set(ids) <= videos.keys():
            raise ValueError("Selection includes a video outside this run")
        if not dates:
            return {}
        st = get_settings()
        if st.private_only or not st.public_publishing_enabled or db.query(Publication).filter_by(status="uploaded").count() < st.calibration_uploads*3:
            raise ValueError("Scheduling is unavailable while public releases are disabled or in calibration")
        if any(t.utcoffset() is None for t in dates.values()):
            raise ValueError("Supply a UTC offset for every release")
        dates = {k:t.astimezone(timezone.utc) for k,t in dates.items()}
        busy = {}
        for pub in db.query(Publication).filter(Publication.status.in_(["uploaded", "uploading"])):
            # SQLite stores the normalized UTC datetime without its timezone.
            at = pub.publish_at
            if at and at.tzinfo is None:
                at = at.replace(tzinfo=timezone.utc)
            if pub.video_id in dates and at != dates[pub.video_id]:
                raise ValueError("Existing uploads must be rescheduled in Studio")
            if at:
                busy[at] = pub.video_id
        for key, at in dates.items():
            if at <= datetime.now(timezone.utc) and busy.get(at) != key:
                raise ValueError("A release time has already passed")
            if busy.get(at, key) != key:
                raise ValueError("Release time conflict")
            busy[at] = key
            parent = videos[key].parent_id
            if parent in dates and at <= dates[parent]:
                raise ValueError("Schedule the documentary before its Shorts")
        return dates
