"""Story packs: the sourced script a video is built from."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

SCENE_KINDS = {"title", "chapter", "date", "text", "stat", "quote", "image", "end",
               "list", "compare", "milestones"}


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
    items: list = field(default_factory=list)   # list / compare / milestones: text or {value, label}
    short: bool = False    # include this scene in the vertical Short
    short_only: bool = False   # only in the Short: a story can have a Short written as one. These come last in the list
    hold: float = 0.0      # extra seconds to linger on the scene after the narration
    part: int = 0          # a part of the Shorts series (1, 2 or 3): only in that part's Short. short_only too

    def item(self, i: int) -> dict:
        """Items may be plain text or {value, label}; always returns a dict."""
        raw = self.items[i]
        if isinstance(raw, dict):
            return {"value": str(raw.get("value", "")), "label": str(raw.get("label", raw.get("text", "")))}
        return {"value": "", "label": str(raw)}


@dataclass
class Story:
    id: str
    channel: str
    title: str
    summary: str = ""
    ai_disclosure: bool = True
    tags: list[str] = field(default_factory=list)
    # Per-video YouTube answers that only the owner decides. Leave a key out (or null)
    # and the upload leaves it unset, so YouTube Studio asks you before you publish.
    #   made_for_kids: true | false     altered_content: true | false
    youtube: dict = field(default_factory=dict)
    # Your own finished thumbnail (for example a Canva export), as a file name in the
    # story's folder: thumbnail: thumbnail.png. Leave it out and one is drawn for you.
    thumbnail: str = ""
    short_title: str = ""  # the Short's own title; blank uses the story's title
    # A Shorts series (growth strategy v2): each part is its own Short, posted on three days in a row, chained by
    # YouTube's Related video links and ending on the full episode. {story, name, hashtag, question,
    # parts: [{part, of, title}]}; the parts' scenes are the scenes with part: n.
    series: dict = field(default_factory=dict)
    sources: list[Source] = field(default_factory=list)
    scenes: list[Scene] = field(default_factory=list)
    path: Path | None = None

    @property
    def folder(self) -> Path:
        assert self.path is not None
        return self.path.parent

    @property
    def thumbnail_file(self) -> Path | None:
        """The story's own thumbnail image, or None when the pipeline should draw one."""
        if not self.thumbnail or self.path is None:
            return None
        return self.folder / self.thumbnail

    def source(self, source_id: str) -> Source | None:
        return next((s for s in self.sources if s.id == source_id), None)

    def short_scenes(self, max_seconds: float = 58.0, words_per_second: float = 2.6) -> list[int]:
        """Scene indexes for the vertical Short. Scenes marked short: true win; otherwise the
        opening, the numbers and quotes, and the ending, trimmed to about max_seconds."""
        if self.parts:
            return []  # a story with a Shorts series has its parts instead of one Short
        own = [i for i, s in enumerate(self.scenes) if s.short_only]
        if own:
            return own
        marked = [i for i, s in enumerate(self.scenes) if s.short]
        if marked:
            return marked
        if not self.scenes:
            return []
        first, last = 0, len(self.scenes) - 1
        picks = [i for i, s in enumerate(self.scenes)
                 if 0 < i < last and s.kind in ("stat", "quote", "compare", "milestones", "date")]
        def secs(ids):
            return sum(len(self.scenes[i].narration.split()) / words_per_second + 1.0 for i in ids)
        chosen = [first] + ([last] if last != first else [])
        for i in picks:
            if secs(chosen + [i]) <= max_seconds:
                chosen.append(i)
        return sorted(set(chosen))

    @property
    def parts(self) -> list[int]:
        """The part numbers of the Shorts series, in order (empty when the story has none)."""
        return sorted({s.part for s in self.scenes if s.part})

    def part_scenes(self, n: int) -> list[int]:
        """Scene indexes for Part n of the Shorts series."""
        return [i for i, s in enumerate(self.scenes) if s.part == n]

    def part_title(self, n: int) -> str:
        for p in (self.series or {}).get("parts") or []:
            if int(p.get("part") or 0) == n:
                return str(p.get("title") or "")
        return f"{self.title}, Part {n}/{len(self.parts)}"

    def main_scenes(self) -> list[int]:
        """Scene indexes for the full video."""
        return [i for i, s in enumerate(self.scenes) if not s.short_only]

    @property
    def word_count(self) -> int:
        return sum(len(s.narration.split()) for s in self.scenes if not s.short_only)


def _known(cls, data: dict, where: str) -> dict:
    from dataclasses import fields
    names = {f.name for f in fields(cls)}
    extra = sorted(set(data) - names)
    if extra:
        raise ValueError(f"{where}: unknown field{'s' if len(extra) > 1 else ''} {', '.join(extra)}")
    return data


YOUTUBE_ANSWERS = ("made_for_kids", "altered_content")


def check_youtube_answers(raw) -> dict:
    """The youtube: block of a story. Only true, false or null (unanswered) are accepted."""
    if raw in (None, ""):
        return {}
    if not isinstance(raw, dict):
        raise ValueError("youtube: should be a set of fields such as made_for_kids: false")
    extra = sorted(set(raw) - set(YOUTUBE_ANSWERS))
    if extra:
        raise ValueError(f"youtube: unknown field{'s' if len(extra) > 1 else ''} {', '.join(extra)} "
                         f"(allowed: {', '.join(YOUTUBE_ANSWERS)})")
    out = {}
    for key, value in raw.items():
        if value is not None and not isinstance(value, bool):
            raise ValueError(f"youtube.{key} should be true, false or left out, not {value!r}")
        if value is not None:
            out[key] = value
    return out


THUMBNAIL_TYPES = (".png", ".jpg", ".jpeg")


def check_thumbnail(raw, folder: Path) -> str:
    """The thumbnail: field of a story: an image file inside the story's own folder."""
    if raw in (None, ""):
        return ""
    name = str(raw).strip()
    rel = Path(name)
    if rel.anchor or ".." in rel.parts:  # anchor: also catches /tmp/x.png on Windows
        raise ValueError(f"thumbnail: should be a file in the story's folder, such as thumbnail.png, not {name}")
    if rel.suffix.lower() not in THUMBNAIL_TYPES:
        raise ValueError(f"thumbnail: should be a PNG or JPG file, not {name}")
    if not (Path(folder) / rel).is_file():
        raise ValueError(f"thumbnail: {name} was not found next to story.yaml")
    return rel.as_posix()


def check_series(raw, scenes: list[Scene]) -> dict:
    """The series: block of a story and its parts' scenes: parts numbered from 1 with no gap, each scene of a part
    short_only, and a title for each part."""
    numbers = sorted({s.part for s in scenes if s.part})
    for i, s in enumerate(scenes, 1):
        if s.part and not s.short_only:
            raise ValueError(f"scene {i}: a scene of a Shorts series part (part: {s.part}) needs short_only: true")
        if not isinstance(s.part, int) or isinstance(s.part, bool) or s.part < 0:
            raise ValueError(f"scene {i}: part should be 1, 2 or 3")
    if numbers and numbers != list(range(1, len(numbers) + 1)):
        raise ValueError(f"Shorts series parts should be numbered 1, 2, 3 with none missing, not {numbers}")
    if raw in (None, "", {}):
        if numbers:
            raise ValueError("scenes have part: numbers but the story has no series: block with the parts' titles")
        return {}
    if not isinstance(raw, dict):
        raise ValueError("series: should be a set of fields such as name, hashtag and parts")
    extra = sorted(set(raw) - {"story", "name", "hashtag", "question", "parts"})
    if extra:
        raise ValueError(f"series: unknown field{'s' if len(extra) > 1 else ''} {', '.join(extra)}")
    parts = raw.get("parts") or []
    if [int((p or {}).get("part") or 0) for p in parts] != numbers or not all(str((p or {}).get("title") or "").strip() for p in parts):
        raise ValueError("series.parts should list each part that has scenes, in order, each with a title")
    tag = str(raw.get("hashtag") or "").strip()
    return {**raw, "hashtag": tag if not tag or tag.startswith("#") else f"#{tag}"}


def load_story(path: Path) -> Story:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("The story file should be a set of fields such as id, channel, title and scenes.")
    sources = [Source(**_known(Source, s, f"source {i}")) for i, s in enumerate(data.pop("sources", None) or [], 1)]
    scenes = [Scene(**_known(Scene, s, f"scene {i}")) for i, s in enumerate(data.pop("scenes", None) or [], 1)]
    data["tags"] = [str(t) for t in data.get("tags") or []]
    data["youtube"] = check_youtube_answers(data.get("youtube"))
    data["thumbnail"] = check_thumbnail(data.get("thumbnail"), Path(path).parent)
    _known(Story, data | {"sources": 0, "scenes": 0, "path": 0}, "story")
    first_own = next((i for i, s in enumerate(scenes) if s.short_only), len(scenes))
    if any(not s.short_only for s in scenes[first_own:]):
        raise ValueError("Scenes with short_only: true should come after all the others")
    data["series"] = check_series(data.get("series"), scenes)
    for key in ("accessed",):
        for s in sources:
            s.accessed = str(s.accessed)
    return Story(sources=sources, scenes=scenes, path=Path(path), **data)


def save_story(story: Story) -> None:
    from dataclasses import asdict

    data = asdict(story)
    data.pop("path")
    if not data.get("thumbnail"):
        data.pop("thumbnail", None)
    if not data.get("series"):
        data.pop("series", None)
    for scene in data["scenes"]:
        if not scene.get("part"):
            scene.pop("part", None)
    story.path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
