"""Narration. Kokoro is the free, natural-sounding default; espeak-ng is a
robotic draft voice for when Kokoro's model files aren't downloaded yet;
silent makes timing-only tracks for storyboard previews."""
from __future__ import annotations

import shutil
import subprocess
import wave
from pathlib import Path

from .. import config

KOKORO_MODEL = "kokoro-v1.0.onnx"
KOKORO_VOICES = "voices-v1.0.bin"
SAMPLE_RATE = 24000


def kokoro_ready() -> bool:
    try:
        import kokoro_onnx  # noqa: F401
    except ImportError:
        return False
    return (config.MODELS_DIR / KOKORO_MODEL).exists() and (config.MODELS_DIR / KOKORO_VOICES).exists()


def espeak_path() -> str | None:
    """espeak-ng on the PATH, or where the Windows installer puts it (it doesn't add itself to PATH)."""
    import os

    found = shutil.which("espeak-ng")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base:
            exe = Path(base) / "eSpeak NG" / "espeak-ng.exe"
            if exe.exists():
                return str(exe)
    return None


def espeak_ready() -> bool:
    return espeak_path() is not None


def engine_status() -> dict:
    return {"kokoro": kokoro_ready(), "espeak": espeak_ready(), "ffmpeg": shutil.which("ffmpeg") is not None}


def wav_duration(path: Path) -> float:
    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate()


def write_silence(path: Path, seconds: float) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(b"\x00\x00" * int(SAMPLE_RATE * seconds))


_kokoro = None


def _kokoro_say(text: str, path: Path, voice: str, speed: float) -> None:
    global _kokoro
    import soundfile as sf
    from kokoro_onnx import Kokoro

    if _kokoro is None:
        _kokoro = Kokoro(str(config.MODELS_DIR / KOKORO_MODEL), str(config.MODELS_DIR / KOKORO_VOICES))
    lang = "en-gb" if voice.startswith("b") else "en-us"
    samples, rate = _kokoro.create(text, voice=voice, speed=speed, lang=lang)
    sf.write(str(path), samples, rate, subtype="PCM_16")


def _espeak_say(text: str, path: Path, speed: float) -> None:
    raw = path.with_suffix(".raw.wav")
    subprocess.run([espeak_path() or "espeak-ng", "-v", "en-gb+m3", "-s", str(int(150 * speed)), "-w", str(raw), text],
                   check=True, capture_output=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-ar", str(SAMPLE_RATE), "-ac", "1", str(path)],
                   check=True)
    raw.unlink(missing_ok=True)


def pick_engine(wanted: str) -> str:
    if wanted == "silent":
        return "silent"
    if wanted == "kokoro" and kokoro_ready():
        return "kokoro"
    if espeak_ready():
        return "espeak"
    return "silent"


def narrate(text: str, path: Path, engine: str, voice: str, speed: float) -> float:
    """Writes one scene's narration to path and returns its length in seconds."""
    text = text.strip()
    if not text:
        write_silence(path, 0.1)
    elif engine == "kokoro":
        _kokoro_say(text, path, voice, speed)
    elif engine == "espeak":
        _espeak_say(text, path, speed)
    else:
        write_silence(path, max(1.5, len(text.split()) / 2.6))
    return wav_duration(path)


SENTENCE_GAP = 0.28


def sentences(text: str) -> list[str]:
    import re
    return [s for s in re.split(r"(?<=[.!?])(?<!\b[A-Z]\.)\s+", text.strip()) if s]


def narrate_scene(text: str, spoken: str, cache_dir: Path, out: Path, engine: str, voice: str,
                  speed: float, cache_key) -> list[tuple[float, float, str]]:
    """Records a scene one sentence at a time, so captions line up with each sentence.

    Returns (start, end, caption text) for every sentence. When a separate spoken
    version is given and its sentence count differs, the whole scene is timed as one.
    """
    shown, said = sentences(text), sentences(spoken or text)
    if len(shown) != len(said):
        shown, said = [text.strip()], [(spoken or text).strip()]
    frames, timings, t = [], [], 0.0
    gap = b"\x00\x00" * int(SAMPLE_RATE * SENTENCE_GAP)
    for i, (cap, line) in enumerate(zip(shown, said)):
        part = cache_dir / f"{cache_key(line)}.wav"
        if not part.exists():
            narrate(line, part, engine, voice, speed)
        with wave.open(str(part)) as w:
            if w.getframerate() != SAMPLE_RATE or w.getnchannels() != 1:
                raise RuntimeError(f"Unexpected audio format in {part}")
            data = w.readframes(w.getnframes())
        length = len(data) / 2 / SAMPLE_RATE
        if i:
            frames.append(gap)
            t += SENTENCE_GAP
        frames.append(data)
        timings.append((t, t + length, cap))
        t += length
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(b"".join(frames) or b"\x00\x00" * int(SAMPLE_RATE * 0.1))
    return timings
