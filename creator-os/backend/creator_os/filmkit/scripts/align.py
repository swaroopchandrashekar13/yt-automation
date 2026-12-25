"""Caption timing from the take itself. Local, no speech recognition and no downloads.

The renderer knows the words of each scene and has its recorded or synthesized take. This module finds where the voice
is actually sounding (energy over 20 ms frames), spreads the caption chunks over the voiced time only, in proportion to
their syllables, then moves each break between chunks into the nearest real pause. Captions therefore start when the
voice starts, stop when it stops and change at breaths instead of at an even rate. It cannot tell which word is which,
so a misread line or an ad-lib still needs a listen.
"""
from __future__ import annotations

import math
import re
from array import array

FRAME = 0.02  # seconds per energy frame
MIN_GAP = 0.12  # a quieter stretch this long counts as a pause
MIN_SPEECH = 0.06  # shorter blips are clicks, not speech
SNAP = 0.45  # move a break into a pause this close to it
LEAD = 0.06  # show a caption a moment before its first syllable
TAIL = 0.22  # and keep it up briefly after the last one


def speech_regions(pcm: bytes, rate: int) -> list[tuple[float, float]]:
    """Voiced stretches in mono signed 16-bit audio, as (start, end) seconds."""
    samples = array('h')
    samples.frombytes(pcm[: len(pcm) // 2 * 2])
    step = max(1, int(rate * FRAME))
    levels = []
    for i in range(0, len(samples), step):
        frame = samples[i:i + step]
        if not frame:
            break
        rms = math.sqrt(sum(x * x for x in frame) / len(frame))
        levels.append(20 * math.log10(rms / 32768) if rms > 0 else -120.0)
    if not levels:
        return []
    loud = sorted(levels)[int(len(levels) * .95)]
    if loud < -60:
        return []  # silent draft or an empty take
    floor = sorted(levels)[int(len(levels) * .1)]
    threshold = max(loud - 30, floor + 9, -58)
    regions = []
    start = None
    for i, level in enumerate(levels + [-120.0]):
        if level >= threshold and start is None:
            start = i
        elif level < threshold and start is not None:
            regions.append([start * FRAME, i * FRAME])
            start = None
    merged = []
    for r in regions:
        if merged and r[0] - merged[-1][1] < MIN_GAP:
            merged[-1][1] = r[1]
        else:
            merged.append(r)
    return [(round(a, 3), round(b, 3)) for a, b in merged if b - a >= MIN_SPEECH]


def syllables(text: str) -> float:
    """A rough spoken weight: vowel groups per word, digits read out, and a beat for each comma or full stop."""
    weight = 0.0
    for word in text.split():
        core = re.sub(r"[^a-z0-9]", "", word.lower())
        if core.isdigit():
            weight += 1.2 * len(core)
        else:
            weight += max(1, len(re.findall(r"[aeiouy]+", core)) - (1 if core.endswith("e") and len(core) > 3 else 0))
        if word[-1:] in ",;:":
            weight += .8
        elif word[-1:] in ".?!":
            weight += 1.4
    return max(weight, 1.0)


def _warp(fraction: float, regions: list[tuple[float, float]]) -> float:
    """The moment when `fraction` of all voiced time has passed."""
    total = sum(b - a for a, b in regions)
    want = fraction * total
    for a, b in regions:
        if want <= b - a:
            return a + want
        want -= b - a
    return regions[-1][1]


def cues(chunks: list[str], pcm: bytes, rate: int, length: float) -> tuple[list[tuple[float, float, str]], str]:
    """(start, end, text) for each chunk, in seconds from the start of the take, and how they were timed:
    'speech' when the take had a voice to follow, 'estimated' when it didn't (a silent draft)."""
    regions = speech_regions(pcm, rate)
    weights = [syllables(c) for c in chunks]
    if not regions or not chunks:
        total = sum(weights) or 1
        now, out = 0.0, []
        for c, w in zip(chunks, weights):
            end = now + w / total * length
            out.append((now, end, c))
            now = end
        return out, 'estimated'
    total = sum(weights)
    cum, edges = 0.0, [regions[0][0]]
    for w in weights[:-1]:
        cum += w
        edges.append(_warp(cum / total, regions))
    edges.append(regions[-1][1])
    gaps = [(a[1], b[0]) for a, b in zip(regions, regions[1:])]
    starts, ends = [max(0.0, edges[0] - LEAD)], []
    for edge in edges[1:-1]:
        near = min(gaps, key=lambda g: min(abs(edge - g[0]), abs(edge - g[1])), default=None)
        if near and min(abs(edge - near[0]), abs(edge - near[1])) <= SNAP and near[0] > starts[-1] + .2:
            ends.append(min(near[1], near[0] + TAIL))
            starts.append(max(ends[-1], near[1] - LEAD))
        else:
            ends.append(edge)
            starts.append(edge)
    ends.append(min(length, edges[-1] + TAIL))
    out = []
    for s, e, c in zip(starts, ends, chunks):
        out.append((round(s, 3), round(max(e, s + .2), 3), c))
    for i in range(len(out) - 1):  # never overlap
        if out[i][1] > out[i + 1][0]:
            out[i] = (out[i][0], out[i + 1][0], out[i][2])
    # Balance adjacent cues in both directions. Keep breaths and take endpoints
    # fixed. A short transition gap may move with the boundary, by at most 240 ms.
    original = out.copy()
    for order in (range(1, len(out)), range(len(out)-1, 0, -1)):
        for i in order:
            a, b, left = out[i-1]
            c, d, right = out[i]
            if c - b > .15:
                continue
            limit = original[i-1][1] - b
            lo = max(limit - .24, a + max(.71, len(left)/20.8) - b)
            hi = min(limit + .24, d - max(.71, len(right)/20.8) - c)
            if lo <= hi:
                shift = max(lo, min(hi, 0))
                out[i-1] = (a, round(b + shift, 3), left)
                out[i] = (round(c + shift, 3), d, right)
    return out, 'speech'


def chunk(line: str, width: int) -> list[str]:
    """Caption chunks of at most about `width` characters, broken after a sentence ends where possible."""
    out = []
    for word in line.split():
        if out and len(out[-1]) + len(word) < width and not re.search(r'[.?!]["”’)]?$', out[-1]):
            out[-1] += ' ' + word
        else:
            out.append(word)
    merged = []  # a sentence end can leave a one-word stub: fold it back when it fits
    for c in out:
        if merged and (len(c) < 10 or len(merged[-1]) < 10) and len(merged[-1]) + len(c) < width + 8:
            merged[-1] += ' ' + c
        else:
            merged.append(c)
    return merged
