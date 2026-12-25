"""Helpers shared by agents: run directories, JSON artefacts, text utilities."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from ..config import get_settings


def run_dir(run_id: str) -> Path:
    p = get_settings().media_dir / run_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def save_json(path: Path, data) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return str(path)


def load_json(path: str | Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])", text.strip())
    return [p.strip() for p in parts if p.strip()]


def words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9']+", text.lower())


def shingles(text: str, n: int = 5) -> set[tuple]:
    w = words(text)
    return {tuple(w[i : i + n]) for i in range(max(0, len(w) - n + 1))}


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def content_hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:80]


WPM = 150  # narration pace used for planning
