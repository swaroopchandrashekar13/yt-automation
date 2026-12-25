"""Bridge to Creator OS (ai-creator-os): its research and fact-checked script become a
studio story, so both services share one story format, one render command and these
channel profiles.

Creator OS has to be installed in the same Python environment (the workspace setup
does this: pip install -e creator-os/backend). A run id is looked up in Creator
OS's data folder: CREATOR_OS_DATA_DIR, or creator-os/backend/data."""
from __future__ import annotations

import os
from pathlib import Path

from . import config


def creator_os_home() -> Path:
    return Path(os.environ.get("CREATOR_OS_HOME", config.ROOT / "creator-os"))


def data_dir() -> Path:
    env = os.environ.get("CREATOR_OS_DATA_DIR")
    if env:
        return Path(env)
    return creator_os_home() / "backend" / "data"


def import_story(source: str, channel: str, story_id: str | None = None) -> Path:
    """Writes projects/<id>/story.yaml from a Creator OS run id, run folder or research pack."""
    try:
        from creator_os.studio_export import ExportError, export
    except ImportError as exc:
        raise SystemExit("Creator OS isn't installed in this environment. Run scripts\\setup.ps1 from the workspace, "
                         "or: pip install -e creator-os/backend") from exc
    ch = config.load_channel(channel)  # a typo in the channel name stops here
    if config.is_blocked(ch.handle):
        raise SystemExit(f"{ch.handle} is a channel this studio must never touch.")
    try:
        return export(source, channel, config.PROJECTS_DIR, story_id, ch.name, data_dir=data_dir())
    except ExportError as exc:
        raise SystemExit(f"Not imported: {exc}") from exc
