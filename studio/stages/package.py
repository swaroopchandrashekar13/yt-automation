"""Upload-ready metadata: title, description with sources, chapters, disclosure."""
from __future__ import annotations

import json
from pathlib import Path

from ..config import Channel
from ..story import Story


def _clock(sec: float) -> str:
    m, s = divmod(int(sec), 60)
    return f"{m}:{s:02d}"


def chapters(story: Story, starts: list[float], total: float) -> list[tuple[str, str]]:
    """YouTube shows chapters only with at least 3, the first at 0:00, each 10 s or longer."""
    marks = [(starts[i], s.title or s.label) for i, s in enumerate(story.scenes) if s.kind == "chapter"]
    if not marks:
        return []
    marks = [(0.0, "Intro")] + [m for m in marks if m[0] > 0]
    ends = [m[0] for m in marks[1:]] + [total]
    if len(marks) < 3 or any(e - m[0] < 10 for m, e in zip(marks, ends)):
        return []
    return [(_clock(t), name) for t, name in marks]


def build(story: Story, channel: Channel, starts: list[float], total: float, issues: list[dict],
          voice_engine: str, out_dir: Path) -> dict:
    lines = [story.summary.strip(), ""] if story.summary else []
    chaps = chapters(story, starts, total)
    if chaps:
        lines += ["Chapters"] + [f"{t} {name}" for t, name in chaps] + [""]
    lines.append("Sources")
    for src in story.sources:
        lines.append(f"- {src.title}" + (f": {src.url}" if src.url else "") + (f" (accessed {src.accessed})" if src.accessed else ""))
    lines += ["", "Narration in this video uses a synthetic voice." if story.ai_disclosure else "",
              f"{channel.name}: {channel.tagline}"]
    meta = {
        "project": story.id,
        "channel": channel.slug,
        "title": story.title[:100],
        "description": "\n".join(l for l in lines if l is not None).strip(),
        "tags": list(story.tags),
        # Owner decisions: None means not answered, and the upload leaves it unset.
        "made_for_kids": story.youtube.get("made_for_kids"),
        "altered_content": story.youtube.get("altered_content"),
        "synthetic_voice_disclosed": story.ai_disclosure,
        "voice_engine": voice_engine,
        "duration_seconds": round(total, 2),
        "chapters": chaps,
        "compliance": issues,
        "privacy": "private",
        "video_file": f"{story.id}.mp4",
        "captions_file": "captions.srt",
        "thumbnail_file": "thumbnail.jpg",
    }
    (out_dir / "metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    (out_dir / "description.txt").write_text(meta["description"], encoding="utf-8")
    return meta


def build_short(story: Story, channel: Channel, total: float, voice_engine: str, out_dir: Path) -> dict:
    """Metadata for the vertical Short cut from the same story."""
    title = story.short_title or story.title
    title = title if len(title) <= 90 else title[:87].rstrip() + "..."
    lines = []
    if story.summary:
        lines += [story.summary.strip(), ""]
    lines.append(f"The full story is on {channel.handle or channel.name}.")
    lines += ["", "Sources"]
    for src in story.sources:
        lines.append(f"- {src.title}" + (f": {src.url}" if src.url else ""))
    if story.ai_disclosure:
        lines += ["", "Narration in this video uses a synthetic voice."]
    meta = {
        "project": story.id,
        "channel": channel.slug,
        "format": "short",
        "title": title,
        "description": "\n".join(lines).strip(),
        "tags": list(story.tags) + ["shorts"],
        # Owner decisions: None means not answered, and the upload leaves it unset.
        "made_for_kids": story.youtube.get("made_for_kids"),
        "altered_content": story.youtube.get("altered_content"),
        "synthetic_voice_disclosed": story.ai_disclosure,
        "voice_engine": voice_engine,
        "duration_seconds": round(total, 2),
        "privacy": "private",
        "video_file": f"{story.id}-short.mp4",
        "captions_file": "captions-short.srt",
    }
    (out_dir / "metadata-short.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta
