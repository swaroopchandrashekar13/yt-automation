"""Text-to-speech providers with fallback.

* kokoro - Kokoro-82M (Apache-2.0) via kokoro-onnx, runs on CPU. Neural voice.
* espeak - espeak-ng (GPL tool, output audio is unrestricted). Robotic; fallback only.
Hosted TTS (e.g. Google Cloud TTS, ElevenLabs) can be added as another class;
they must call costs.check_paid_call before requesting audio."""
from __future__ import annotations

import subprocess
import threading
from pathlib import Path

from ..config import get_settings
import logging

from ..logging_setup import get_logger

logging.getLogger("phonemizer").setLevel(logging.ERROR)

log = get_logger("tts")

LICENSES = {
    "kokoro": {"name": "Kokoro-82M", "license": "Apache-2.0", "commercial_use": True, "attribution_required": False,
               "url": "https://github.com/thewh1teagle/kokoro-onnx"},
    "espeak": {"name": "eSpeak NG", "license": "GPL-3.0 (tool); generated audio is not covered", "commercial_use": True,
               "attribution_required": False, "url": "https://github.com/espeak-ng/espeak-ng"},
}


class TTSProvider:
    name = "base"

    def available(self) -> bool:
        return False

    def synthesize(self, text: str, out_wav: Path, voice: str | None = None, speed: float = 1.0) -> float:
        raise NotImplementedError


_kokoro_lock = threading.Lock()
_kokoro = None


class KokoroTTS(TTSProvider):
    name = "kokoro"

    def available(self) -> bool:
        st = get_settings()
        if not (st.kokoro_model_path.exists() and st.kokoro_voices_path.exists()):
            return False
        try:
            import kokoro_onnx  # noqa: F401
        except ImportError:
            return False
        return True

    def _engine(self):
        global _kokoro
        with _kokoro_lock:
            if _kokoro is None:
                from kokoro_onnx import Kokoro

                st = get_settings()
                _kokoro = Kokoro(str(st.kokoro_model_path), str(st.kokoro_voices_path))
            return _kokoro

    def synthesize(self, text, out_wav, voice=None, speed=1.0):
        import soundfile as sf

        k = self._engine()
        samples, sr = k.create(text, voice=voice or get_settings().kokoro_voice, speed=speed, lang="en-us")
        sf.write(str(out_wav), samples, sr)
        return len(samples) / sr


class EspeakTTS(TTSProvider):
    name = "espeak"

    def available(self) -> bool:
        from shutil import which

        return which("espeak-ng") is not None

    def synthesize(self, text, out_wav, voice=None, speed=1.0):
        subprocess.run(["espeak-ng", "-v", "en-us", "-s", str(int(160 * speed)), "-w", str(out_wav), text], check=True, capture_output=True)
        return probe_duration(out_wav)


PROVIDERS = {p.name: p for p in (KokoroTTS, EspeakTTS)}


class TTSChain:
    def __init__(self, chain: str | None = None):
        names = [n.strip() for n in (chain or get_settings().tts_chain).split(",")]
        self.providers = [PROVIDERS[n]() for n in names if n in PROVIDERS]

    def synthesize(self, text: str, out_wav: Path, voice: str | None = None, speed: float = 1.0) -> tuple[float, str]:
        errors = []
        for p in self.providers:
            if not p.available():
                continue
            try:
                return p.synthesize(text, out_wav, voice, speed), p.name
            except Exception as e:
                log.warning("tts provider failed", extra={"data": {"provider": p.name, "error": str(e)}})
                errors.append(f"{p.name}: {e}")
        raise RuntimeError("No TTS provider succeeded: " + "; ".join(errors or ["none available"]))


def probe_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    return float(out)
