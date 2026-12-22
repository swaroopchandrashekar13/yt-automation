"""Checks a story pack against the channel's rules before anything is rendered.

Errors stop the render. Warnings are shown on the review screen.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..config import Channel
from ..story import SCENE_KINDS, Story

NEEDS_SOURCE = {"stat", "quote", "date", "compare", "milestones"}
VAGUE_CLAIMS = re.compile(r"\b(studies show|scientists say|experts agree|research proves|statistics show)\b", re.I)
HYPE = re.compile(r"\b(guaranteed|get rich|overnight millionaire|secret they don'?t want)\b", re.I)


@dataclass
class Issue:
    level: str          # error | warning
    scene: int | None   # 1-based scene number, or None for the whole story
    message: str

    def as_dict(self) -> dict:
        return {"level": self.level, "scene": self.scene, "message": self.message}


def licence_file(path: Path) -> Path:
    return path.with_name(path.name + ".licence.txt")


def check(story: Story, channel: Channel) -> list[Issue]:
    issues: list[Issue] = []
    ids = {s.id for s in story.sources}

    if story.channel != channel.slug:
        issues.append(Issue("error", None, f"Story is for {story.channel!r}, not {channel.slug!r}."))
    if not story.scenes:
        issues.append(Issue("error", None, "The story has no scenes."))
    for src in story.sources:
        if not (src.url or src.note):
            issues.append(Issue("error", None, f"Source {src.id!r} needs a link or a note saying where it is."))
    if channel.voice.get("engine") != "human" and not story.ai_disclosure:
        issues.append(Issue("error", None, "The voice is synthetic, so ai_disclosure must be true."))

    for n, scene in enumerate(story.scenes, 1):
        if scene.kind not in SCENE_KINDS:
            issues.append(Issue("error", n, f"Unknown scene kind {scene.kind!r}."))
            continue
        if (scene.fact or scene.kind in NEEDS_SOURCE) and not scene.sources:
            issues.append(Issue("error", n, "States a fact but lists no source."))
        for sid in scene.sources:
            if sid not in ids:
                issues.append(Issue("error", n, f"Source {sid!r} is not in the sources list."))
        if scene.kind == "quote" and not scene.attribution:
            issues.append(Issue("error", n, "A quote needs the name of the person who said it."))
        if scene.kind == "image":
            path = story.folder / scene.image if scene.image else None
            if not path or not path.exists():
                issues.append(Issue("error", n, f"Image file {scene.image!r} was not found."))
            elif not licence_file(path).exists():
                issues.append(Issue("error", n, f"Image {scene.image!r} has no licence note ({licence_file(path).name})."))
        if scene.kind == "compare" and (len(scene.items) != 2 or not all(scene.item(k)["value"] for k in range(len(scene.items)))):
            issues.append(Issue("error", n, "A comparison needs exactly two items, each with a value."))
        if scene.kind == "milestones" and not (2 <= len(scene.items) <= 5 and all(scene.item(k)["value"] for k in range(len(scene.items)))):
            issues.append(Issue("error", n, "Milestones need 2 to 5 items, each with a value such as a year."))
        if scene.kind == "list" and not 2 <= len(scene.items) <= 5:
            issues.append(Issue("error", n, "A list needs 2 to 5 items."))
        if scene.hold < 0 or scene.hold > 10:
            issues.append(Issue("error", n, "hold should be between 0 and 10 seconds."))
        if scene.kind != "end" and not scene.narration.strip():
            issues.append(Issue("warning", n, "No narration, so the scene will run silent."))
        if len(scene.narration.split()) > 70:
            issues.append(Issue("warning", n, "Long narration for one visual. Consider splitting the scene."))
        text = " ".join([scene.narration, scene.text, scene.title, scene.subtitle])
        if VAGUE_CLAIMS.search(text) and not scene.sources:
            issues.append(Issue("error", n, "Vague claim such as 'studies show' with no source."))
        if HYPE.search(text):
            issues.append(Issue("warning", n, "Hype wording can read as misleading. Consider rewording."))

    if story.scenes:
        short_ids = story.short_scenes()
        est = sum(len(story.scenes[i].narration.split()) / 2.6 + 1.0 for i in short_ids)
        if est > 175:
            issues.append(Issue("warning", None, f"The Short would run about {est:.0f} seconds; YouTube Shorts can be up to 3 minutes. Mark fewer scenes with short: true."))
        for n in story.parts:   # a Shorts series: each part is 25-35 seconds and has a title of its own
            est = sum(len(story.scenes[i].narration.split()) / 2.6 + 1.0 for i in story.part_scenes(n))
            if est > 60:
                issues.append(Issue("warning", None, f"Part {n} of the Shorts series would run about {est:.0f} seconds; "
                                                     "the format is 25-35 seconds a part."))
        if story.parts:
            words = story.word_count
            if channel.series_cut and words < 1350:
                issues.append(Issue("warning", None, f"The episode has {words} words, about {words / 150:.0f} minutes; "
                                                     "this channel's episodes are 12-20 minutes."))

    track = channel.music.get("track")
    if track:
        tpath = Path(track)
        if not tpath.exists():
            issues.append(Issue("error", None, f"Music track {track!r} was not found."))
        elif not licence_file(tpath).exists():
            issues.append(Issue("error", None, f"Music track has no licence note ({licence_file(tpath).name})."))
    return issues


def has_errors(issues: list[Issue]) -> bool:
    return any(i.level == "error" for i in issues)
