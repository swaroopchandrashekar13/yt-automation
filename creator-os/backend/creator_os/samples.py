"""Upload a finished sample folder (as exported by a production run) to YouTube.

A sample folder holds:
  long_form.mp4, long_form.en.srt, short_1.mp4, short_2.mp4, thumb_a.jpg, metadata.json

The folder is imported as one Run with three approved Video rows whose ids are derived
from the folder's run id, so running the command twice never uploads twice (the
YouTube client's idempotency key is per video id). Uploading still goes through the
YouTube Publishing agent, so its approval, QA/compliance and calibration guards apply.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .db import Run, Topic, Video, session

LONG, CAPTIONS, THUMB = "long_form.mp4", "long_form.en.srt", "thumb_a.jpg"


class SampleError(ValueError):
    pass


def load_sample(folder: str | Path) -> dict:
    """Read and check a sample folder. Raises SampleError with a plain reason."""
    root = Path(folder).expanduser().resolve()
    meta_file = root / "metadata.json"
    if not meta_file.is_file():
        raise SampleError(f"No metadata.json in {root}")
    data = json.loads(meta_file.read_text(encoding="utf-8"))
    long_ = data.get("long") or {}
    shorts = data.get("shorts") or []
    if not long_.get("metadata", {}).get("title"):
        raise SampleError("metadata.json has no long-form title")
    if not (long_.get("qa", {}).get("passed") and long_.get("compliance", {}).get("passed")):
        raise SampleError("The long-form video did not pass QA and compliance; not uploading")
    items = [{"kind": "long", "file": root / LONG, "meta": long_["metadata"], "duration_s": long_.get("duration_s", 0),
              "thumbnail": root / THUMB if (root / THUMB).is_file() else None,
              "captions": root / CAPTIONS if (root / CAPTIONS).is_file() else None}]
    for i, sh in enumerate(shorts, 1):
        if not sh.get("qa", {}).get("passed"):
            raise SampleError(f"Short {i} did not pass QA; not uploading")
        items.append({"kind": "short", "file": root / f"short_{i}.mp4", "meta": sh["metadata"],
                      "duration_s": sh.get("duration_s", 0), "thumbnail": None, "captions": None})
    missing = [str(it["file"].name) for it in items if not it["file"].is_file()]
    if missing:
        raise SampleError(f"Missing video files in {root}: {', '.join(missing)}")
    run_id = data.get("run_id") or "run_" + hashlib.sha1(long_["metadata"]["title"].encode()).hexdigest()[:16]
    if not re.fullmatch(r"[A-Za-z0-9_\-]{3,64}", run_id):
        raise SampleError("metadata.json has an invalid run_id")
    return {"root": root, "run_id": run_id, "items": items, "compliance": long_["compliance"]}


def import_sample(sample: dict) -> list[str]:
    """Create (or reuse) the Run, Topic and approved Video rows. Returns video ids, long form first."""
    run_id = sample["run_id"]
    title = sample["items"][0]["meta"]["title"]
    ids = []
    with session() as s:
        if not s.get(Run, run_id):
            s.add(Run(id=run_id, kind="sample_upload", status="completed", current_step="publish",
                      params={"sample_folder": str(sample["root"])}))
        slug = f"sample-{run_id}"
        topic = s.query(Topic).filter_by(slug=slug).one_or_none()
        if not topic:
            topic = Topic(slug=slug, title=title, status="produced", run_id=run_id)
            s.add(topic)
            s.flush()
        parent = None
        for n, it in enumerate(sample["items"]):
            vid = f"vid_{run_id}_{'long' if n == 0 else f'short{n}'}"
            v = s.get(Video, vid)
            if not v:
                v = Video(id=vid, run_id=run_id, topic_id=topic.id, kind=it["kind"], parent_id=parent)
                s.add(v)
            v.path = str(it["file"])
            v.thumbnail_path = str(it["thumbnail"]) if it["thumbnail"] else None
            v.captions_path = str(it["captions"]) if it["captions"] else None
            v.duration_s = it["duration_s"]
            v.metadata_ = it["meta"]
            v.qa = {"passed": True, "source": "metadata.json"}
            v.compliance = dict(sample["compliance"]) if it["kind"] == "long" else {"passed": True, "inherits": "long form"}
            ids.append(vid)
            parent = parent or vid
    return ids


def approve(video_ids: list[str]) -> None:
    with session() as s:
        for vid in video_ids:
            s.get(Video, vid).approved = True


def upload_sample(folder: str | Path, privacy: str = "private", confirm=input, out=print) -> list[dict]:
    """Check the folder, show what will be uploaded, ask for a yes, then upload."""
    from .agents.distribution import YouTubePublishingAgent
    from .youtube import client as yt

    if privacy not in ("unlisted", "private"):
        raise SampleError("Sample uploads go up unlisted or private only")
    sample = load_sample(folder)
    if not yt.is_connected():
        raise SampleError("YouTube is not connected. Connect it in the dashboard under Settings first.")
    channel = yt.channel_info().get("title", "your channel")
    out(f"Channel: {channel}")
    for it in sample["items"]:
        out(f"  {it['kind']:<5} {it['duration_s']:6.1f}s  {it['meta']['title']}  ({it['file'].name})")
    out(f"Privacy: {privacy}")
    if confirm(f"Upload these {len(sample['items'])} videos to {channel}? Type yes to go ahead: ").strip().lower() != "yes":
        out("Nothing uploaded.")
        return []
    ids = import_sample(sample)
    approve(ids)
    res = YouTubePublishingAgent().run({"video_ids": ids, "privacy": privacy, "approved_by_owner": True}, sample["run_id"])
    for r in res.results:
        tag = " (already uploaded earlier)" if r.get("deduplicated") else ""
        extra = "".join(f", {k}: {r[k]}" for k in ("thumbnail", "captions") if k in r)
        out(f"  https://youtu.be/{r['youtube_video_id']}  {r['privacy']}{tag}{extra}")
    return res.results
