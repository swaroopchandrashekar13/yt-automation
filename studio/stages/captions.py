"""Caption timing from narration. Each scene's audio length is shared out
across short caption chunks in proportion to their length."""
from __future__ import annotations

import re
from pathlib import Path

MAX_WORDS = 9


def chunks(text: str, max_words: int = MAX_WORDS) -> list[str]:
    out = []
    for sentence in re.split(r"(?<=[.!?])(?<!\b[A-Z]\.)\s+", text.strip()):
        words = sentence.split()
        while words:
            n = len(words)
            take = n if n <= max_words else (n + 1) // 2 if n <= max_words * 2 else max_words
            out.append(" ".join(words[:take]))
            words = words[take:]
    return [c for c in out if c]


def weight(chunk: str) -> int:
    """Rough spoken length: digits take longer to say than to write."""
    return len(chunk) + 5 * sum(c.isdigit() for c in chunk)


def cues(text: str, start: float, duration: float, max_words: int = MAX_WORDS) -> list[tuple[float, float, str]]:
    parts = chunks(text, max_words)
    if not parts:
        return []
    total = sum(weight(p) for p in parts)
    t, result = start, []
    for p in parts:
        length = duration * weight(p) / total
        result.append((t, t + length, p))
        t += length
    return result


def _ts(sec: float, sep: str) -> str:
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if sep == ",":
        return f"{int(h):02d}:{int(m):02d}:{int(s):02d},{int(round((s % 1) * 1000)) % 1000:03d}"
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def write_srt(all_cues, path: Path) -> None:
    lines = []
    for i, (a, b, text) in enumerate(all_cues, 1):
        lines += [str(i), f"{_ts(a, ',')} --> {_ts(b, ',')}", text, ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def write_ass(all_cues, path: Path, font_name: str, width: int, height: int, text_hex: str, style: dict | None = None) -> None:
    """style (a channel's look.captions): case: upper, align: left, weight: bold, slant: italic, box: true, low: true."""
    style = style or {}
    r, g, b = text_hex[1:3], text_hex[3:5], text_hex[5:7]
    colour = f"&H00{b}{g}{r}".upper()
    vertical = height > width
    # Shorts: bigger words, lifted clear of the player's buttons at the bottom.
    size = int(min(width, height) * (0.058 if vertical else 0.04))
    margin = int(height * (0.27 if vertical else 0.135))
    side = int(width * (0.07 if vertical else 0.12))
    if style.get("low") and not vertical:
        margin = int(height * 0.07)
    left = style.get("align") == "left"
    if left:
        side = int(width * (0.08 if vertical else 0.088))
    bold, italic = (-1 if style.get("weight") == "bold" else 0), (-1 if style.get("slant") == "italic" else 0)
    border, outline = (3, max(2, size // 6)) if style.get("box") else (1, max(1, size // 22))
    if style.get("case") == "upper":
        all_cues = [(a, b, t.upper()) for a, b, t in all_cues]
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_name},{size},{colour},{colour},&H64000000,&H96000000,{bold},{italic},0,0,100,100,0,0,{border},{outline},{0 if style.get("box") else max(1, size // 18)},{1 if left else 2},{side},{side},{margin},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = [f"Dialogue: 0,{_ts(a, '.')},{_ts(b, '.')},Default,,0,0,0,,{{\\fad(120,120)}}{t}" for a, b, t in all_cues]
    path.write_text(head + "\n".join(events) + "\n", encoding="utf-8")
