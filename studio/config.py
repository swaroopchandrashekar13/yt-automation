"""Paths, channel profiles and project settings."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(os.environ.get("STUDIO_ROOT", Path(__file__).resolve().parent.parent))
CHANNELS_DIR = ROOT / "channels"
PROJECTS_DIR = ROOT / "projects"
OUTPUT_DIR = Path(os.environ.get("STUDIO_OUTPUT", ROOT / "output"))
DB_PATH = Path(os.environ.get("STUDIO_DB", OUTPUT_DIR / "studio.db"))
MODELS_DIR = Path(os.environ.get("STUDIO_MODELS", ROOT / "models"))

# Publishing stays off until the owner turns it on in settings. Even then,
# each video still needs its own approval.
DEFAULT_SETTINGS = {
    "publish_enabled": False,
    "monthly_budget_usd": 0.0,
    "width": 1920,
    "height": 1080,
    "fps": 30,
    "burn_captions": True,
    "make_shorts": True,
    "music_enabled": True,
}

MOTIFS = ("timeline", "ledger", "beam")
TRANSITIONS = ("fade", "fadeblack", "fadewhite", "dissolve", "smoothleft", "smoothright", "wipeleft", "slideleft")
MUSIC_MOODS = ("warm", "tense", "minimal", "off")
VOICE_ENGINES = ("kokoro", "espeak", "silent")


def hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))


@dataclass
class Channel:
    slug: str
    name: str
    tagline: str
    handle: str
    palette: dict
    fonts: dict
    motif: str = "timeline"
    voice: dict = field(default_factory=dict)
    music: dict = field(default_factory=dict)
    transition: str = "fade"
    shorts: dict = field(default_factory=lambda: {"enabled": True})

    def color(self, key: str) -> tuple[int, int, int]:
        return hex_rgb(self.palette[key])

    def font_path(self, key: str) -> Path:
        return ROOT / self.fonts[key]


def validate_channel(ch: Channel) -> list[str]:
    """Problems that would break or spoil a render, in plain words. Empty means ready."""
    problems = []
    for key in ("bg", "text", "accent", "muted"):
        value = str(ch.palette.get(key, ""))
        if len(value) != 7 or not value.startswith("#"):
            problems.append(f"palette.{key} should be a colour like #1A2B3C, not {value!r}")
        else:
            try:
                hex_rgb(value)
            except ValueError:
                problems.append(f"palette.{key} isn't a valid colour: {value!r}")
    for key in ("title", "body", "body_strong"):
        if key not in ch.fonts:
            problems.append(f"fonts.{key} is missing")
        elif not ch.font_path(key).exists():
            problems.append(f"font file not found: {ch.fonts[key]}")
    if ch.motif not in MOTIFS:
        problems.append(f"motif should be one of {', '.join(MOTIFS)}")
    if ch.transition not in TRANSITIONS:
        problems.append(f"transition should be one of {', '.join(TRANSITIONS)}")
    engine = ch.voice.get("engine", "kokoro")
    if engine not in VOICE_ENGINES:
        problems.append(f"voice.engine should be one of {', '.join(VOICE_ENGINES)}")
    speed = ch.voice.get("speed", 1.0)
    if not isinstance(speed, (int, float)) or not 0.5 <= float(speed) <= 2.0:
        problems.append("voice.speed should be between 0.5 and 2.0")
    mood = ch.music.get("generate", "off") or "off"
    if mood not in MUSIC_MOODS:
        problems.append(f"music.generate should be one of {', '.join(MUSIC_MOODS)}")
    track = ch.music.get("track")
    if track:
        tp = ROOT / track
        if not tp.exists():
            problems.append(f"music track not found: {track}")
        elif not tp.with_name(tp.name + ".licence.txt").exists():
            problems.append(f"music track needs a licence note: {track}.licence.txt")
    vol = ch.music.get("volume", 0.1)
    if not isinstance(vol, (int, float)) or not 0 <= float(vol) <= 0.5:
        problems.append("music.volume should be between 0 and 0.5")
    if not str(ch.handle).startswith("@"):
        problems.append("handle should start with @")
    return problems


def load_channels() -> dict[str, Channel]:
    channels = {}
    for path in sorted(CHANNELS_DIR.glob("*.yaml")):
        data = yaml.safe_load(path.read_text())
        channels[data["slug"]] = Channel(**data)
    return channels


def load_channel(slug: str) -> Channel:
    channels = load_channels()
    if slug not in channels:
        raise KeyError(f"No channel profile named {slug!r} in {CHANNELS_DIR}")
    return channels[slug]
