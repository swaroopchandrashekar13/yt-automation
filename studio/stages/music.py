"""Original ambient beds, generated with FFmpeg from sine tones on this computer.

No samples or recordings are used, so there is nothing to license. Each mood
slowly drifts between two chords so the bed never sounds like a loop.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

# Two chords per mood (Hz). The bed crossfades between them every 16 seconds.
MOODS = {
    "warm": ([110.00, 164.81, 220.00, 277.18], [98.00, 146.83, 196.00, 246.94]),     # A major, G major
    "tense": ([73.42, 110.00, 146.83, 174.61], [69.30, 103.83, 138.59, 164.81]),    # D minor, C# dim colour
    "minimal": ([98.00, 146.83, 196.00], [87.31, 130.81, 174.61]),                  # open fifths
}


# What plays over the pad, so two channels' beds differ in more than their chords.
TEXTURES = {
    # a slow double heartbeat under the chords
    "tense": "+0.16*sin(2*PI*49*t)*(exp(-9*mod(t,2))+0.6*exp(-9*mod(t+1.65,2)))",
    # single soft plucks, like a clock in a counting house
    "minimal": "+0.05*sin(2*PI*392*t)*exp(-3*mod(t,4))+0.04*sin(2*PI*587.33*t)*exp(-3*mod(t+1.5,8))",
}


def _expr(mood: str) -> str:
    a, b = MOODS[mood]
    def chord(freqs, phase):
        terms = []
        for k, f in enumerate(freqs):
            # each voice breathes at its own slow rate so the pad moves
            lfo = f"(0.65+0.35*sin(2*PI*{0.031 + 0.013 * k:.3f}*t+{phase + k:.2f}))"
            terms.append(f"sin(2*PI*{f}*t)*{lfo}")
            terms.append(f"0.35*sin(2*PI*{f * 2.003:.3f}*t)*{lfo}")  # soft octave, slightly detuned
        return "(" + "+".join(terms) + ")"
    w = "(0.5+0.5*sin(2*PI*t/32))"
    return f"0.06*({w}*{chord(a, 0.0)}+(1-{w})*{chord(b, 1.3)})" + TEXTURES.get(mood, "")


def generate(mood: str, seconds: float, out: Path) -> Path | None:
    """Writes a stereo 48 kHz bed of the given length, or returns None for 'off'."""
    if not mood or mood == "off":
        return None
    if mood not in MOODS:
        raise ValueError(f"Unknown music mood {mood!r}; use one of {', '.join(MOODS)} or off")
    out.parent.mkdir(parents=True, exist_ok=True)
    length = max(5.0, seconds)
    if out.exists() and out.stat().st_size > 0:
        return out
    expr = _expr(mood)
    tmp = out.with_suffix(".tmp.wav")
    filt = (f"aevalsrc='{expr}|{expr}':s=48000:d={length:.2f},"
            "lowpass=f=1400,highpass=f=45,"
            "aecho=0.8:0.6:180|310:0.25|0.18,"
            "extrastereo=m=1.6,"
            f"afade=t=in:d=3,afade=t=out:st={max(0.0, length - 4):.2f}:d=4,"
            "loudnorm=I=-24:TP=-6:LRA=7")
    proc = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", filt,
                           "-ar", "48000", "-ac", "2", str(tmp)], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError("Couldn't generate the music bed: " + proc.stderr.strip()[-400:])
    tmp.replace(out)
    return out
