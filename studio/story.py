"""Story packs: the sourced script a video is built from."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

SCENE_KINDS = {"title", "chapter", "date", "text", "stat", "quote", "image", "end"}


@dataclass
class Source:
    id: str
    title: str
    url: str = ""
    accessed: str = ""
    note: str = ""


@dataclass
class Scene:
    kind: str
    narration: str = ""
    speak: str = ""        # optional spelling for the voice; captions show narration
    title: str = ""
    subtitle: str = ""
    text: str = ""
    value: str = ""
    label: str = ""
    attribution: str = ""
    image: str = ""
    fact: bool = False
    sources: list[str] = field(default_factory=list)


@dataclass
class Story:
    id: str
    channel: str
    title: str
    summary: str = ""
    ai_disclosure: bool = True
    tags: list[str] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    scenes: list[Scene] = field(default_factory=list)
    path: Path | None = None

    @property
    def folder(self) -> Path:
        assert self.path is not None
        return self.path.parent

    def source(self, source_id: str) -> Source | None:
        return next((s for s in self.sources if s.id == source_id), None)

    @property
    def word_count(self) -> int:
        return sum(len(s.narration.split()) for s in self.scenes)


def load_story(path: Path) -> Story:
    data = yaml.safe_load(Path(path).read_text())
    sources = [Source(**s) for s in data.pop("sources", [])]
    scenes = [Scene(**s) for s in data.pop("scenes", [])]
    for key in ("accessed",):
        for s in sources:
            s.accessed = str(s.accessed)
    return Story(sources=sources, scenes=scenes, path=Path(path), **data)


def save_story(story: Story) -> None:
    from dataclasses import asdict

    data = asdict(story)
    data.pop("path")
    story.path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
