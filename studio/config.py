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
}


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

    def color(self, key: str) -> tuple[int, int, int]:
        return hex_rgb(self.palette[key])

    def font_path(self, key: str) -> Path:
        return ROOT / self.fonts[key]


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
