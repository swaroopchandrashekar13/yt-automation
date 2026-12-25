"""Opt-in per-scene speech. Never used by unattended TTS fallback."""
import base64
import hashlib
import json
import math
import re

import httpx

from .. import costs
from ..config import get_settings
from ..secrets_store import resolve


def boundaries(lines, alignment):
    text = " ".join(lines)
    starts = alignment["character_start_times_seconds"]
    ends = alignment["character_end_times_seconds"]
    if "".join(alignment["characters"]) != text or len(starts) != len(text) or len(ends) != len(text):
        raise ValueError("ElevenLabs alignment does not match the approved text")
    cuts = []
    i = 0
    for line in lines[:-1]:
        i += len(line) + 1
        cut = (ends[i-2]+starts[i])/2
        if not math.isfinite(cut) or cut < (cuts[-1] if cuts else 0)+.2:
            raise ValueError("Unusable ElevenLabs sentence timing")
        cuts.append(cut)
    return cuts


def generate(folder, takes, dry_run=False):
    st = get_settings()
    key = resolve("elevenlabs_api_key", st.elevenlabs_api_key.get_secret_value())
    voice, model = st.elevenlabs_voice_id, st.elevenlabs_model
    rate = st.elevenlabs_usd_per_1000_chars
    problems = []
    if not key:
        problems.append("Set the ElevenLabs API key in Settings")
    if not re.fullmatch("[A-Za-z0-9_-]{1,128}", voice):
        problems.append("Configure an ElevenLabs voice ID")
    if not math.isfinite(rate) or rate <= 0:
        problems.append("Set a positive per-1000-character USD estimate")
    if not st.allow_paid_calls:
        problems.append("Paid calls disabled")
    version = hashlib.sha256(json.dumps([voice,model,takes],sort_keys=True).encode()).hexdigest()
    kit = folder / "elevenlabs" / version[:20]
    pending = {k:v for k,v in takes.items() if not (kit / (k+".ready")).exists()}
    n = sum(len(" ".join(lines)) for lines in pending.values())
    if dry_run:
        return dict(characters=n, estimated_usd=rate*n/1000 if rate>0 else None, configuration=problems)
    if not pending:
        return kit
    if problems:
        raise ValueError(". ".join(problems))
    costs.check_paid_call(n*rate/1000)
    kit.mkdir(parents=True,exist_ok=True)
    for name,lines in pending.items():
        text = " ".join(lines)
        estimate = len(text)*rate/1000
        costs.check_paid_call(estimate)
        lock = kit / (name+".pending")
        if lock.exists():
            raise ValueError(f"Check provider usage before retrying {lock}")
        lock.touch(exist_ok=False)
        try:
            response = httpx.post(
                f"https://api.elevenlabs.io/v1/text-to-speech/{voice}/with-timestamps",
                params={"output_format":"mp3_44100_128"}, headers={"xi-api-key":key},
                json={"text":text,"model_id":model}, timeout=120)
        except httpx.HTTPError:
            raise ValueError("ElevenLabs request interrupted. Check usage before retrying.") from None
        if response.status_code != 200:
            if 400 <= response.status_code < 500:
                lock.unlink()
            raise ValueError(f"ElevenLabs returned HTTP {response.status_code}")
        costs.record("elevenlabs",model,{"characters":len(text)},estimate,run_id=folder.name)
        body = response.json()
        audio = base64.b64decode(body["audio_base64"],validate=True)
        if not audio:
            raise ValueError("Empty ElevenLabs response")
        (kit / (name+".mp3")).write_bytes(audio)
        cuts = boundaries(lines,body["alignment"])
        (kit / (name+".json")).write_text(json.dumps(cuts),encoding="utf8")
        lock.replace(kit / (name+".ready"))
    return kit
