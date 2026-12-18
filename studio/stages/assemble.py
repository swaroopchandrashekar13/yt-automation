"""Turns scene frames and narration into the finished video with FFmpeg."""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

XFADE = 0.5


@dataclass
class Shot:
    still: Path
    audio: Path
    audio_len: float
    lead: float
    tail: float
    start: float = 0.0   # filled in by plan()
    motion: str = "zoom"  # zoom (in, then out) | push (always closer) | drift (slow pan); one per channel

    @property
    def length(self) -> float:
        return self.lead + self.audio_len + self.tail


def plan(shots: list[Shot]) -> float:
    """Sets each shot's start time (shots overlap by the cross-fade) and returns the total length."""
    t = 0.0
    for i, s in enumerate(shots):
        s.start = t
        t += s.length - (XFADE if i < len(shots) - 1 else 0)
    return t


TIMEOUT = 2 * 3600   # a stuck FFmpeg must not hold up the render queue for ever


def run(cmd: list[str], log=None) -> None:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"FFmpeg was still running after {TIMEOUT // 3600} hours, so it was stopped.") from exc
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-12:])
        raise RuntimeError(f"FFmpeg failed:\n{tail}")


def shot_key(shot: Shot, index: int, width: int, height: int, fps: int) -> str:
    """Identifies a rendered clip by its picture, length and motion, so unchanged scenes are reused."""
    import hashlib
    h = hashlib.sha1(Path(shot.still).read_bytes())
    h.update(f"{shot.length:.3f}|{index % 2}|{width}x{height}|{fps}|v2".encode())
    if shot.motion != "zoom":
        h.update(shot.motion.encode())
    return h.hexdigest()[:20]


def render_shot(shot: Shot, index: int, out: Path, width: int, height: int, fps: int) -> None:
    frames = max(2, round(shot.length * fps))
    x, y = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if shot.motion == "push":       # always moving in, towards the words on the left
        zoom, x = f"1.0+0.09*on/{frames}", "(iw-iw/zoom)*0.25"
    elif shot.motion == "drift":    # the page slides past, left then right
        along = f"on/{frames}" if index % 2 == 0 else f"(1-on/{frames})"
        zoom, x = "1.045", f"(iw-iw/zoom)*{along}"
    else:
        zoom = f"1.0+0.055*on/{frames}" if index % 2 == 0 else f"1.055-0.055*on/{frames}"
    vf = (f"zoompan=z='{zoom}':x='{x}':y='{y}'"
          f":d={frames}:s={width}x{height}:fps={fps},format=yuv420p")
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(shot.still), "-vf", vf, "-frames:v", str(frames),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-r", str(fps), str(out)])


def assemble(shots: list[Shot], clips: list[Path], out: Path, total: float, subtitles: Path | None,
             fonts_dir: Path, music: Path | None = None, music_volume: float = 0.18,
             transition: str = "fade") -> None:
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    for c in clips:
        cmd += ["-i", str(c)]
    for s in shots:
        cmd += ["-i", str(s.audio)]
    if music:
        cmd += ["-stream_loop", "-1", "-i", str(music)]
    n = len(shots)
    parts = []
    # video: chain of cross-fades
    prev = "[0:v]"
    for i in range(1, n):
        label = f"[v{i}]"
        parts.append(f"{prev}[{i}:v]xfade=transition={transition}:duration={XFADE}:offset={shots[i].start:.3f}{label}")
        prev = label
    video = prev
    if subtitles is not None:
        sub = str(subtitles).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
        fd = str(fonts_dir).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
        parts.append(f"{video}subtitles='{sub}':fontsdir='{fd}'[vout]")
        video = "[vout]"
    # audio: each narration placed at its shot's start plus lead-in
    mix_inputs = []
    for i, s in enumerate(shots):
        delay = int((s.start + s.lead) * 1000)
        parts.append(f"[{n + i}:a]aresample=48000,adelay={delay}|{delay}[a{i}]")
        mix_inputs.append(f"[a{i}]")
    if n == 1:
        parts.append(f"[a0]apad=whole_dur={total:.3f}[voice]")
    else:
        parts.append(f"{''.join(mix_inputs)}amix=inputs={n}:normalize=0:duration=longest,apad=whole_dur={total:.3f}[voice]")
    if music:
        # The bed dips under the narration (side-chain ducking) and rises in the pauses.
        parts.append(f"[{2 * n}:a]aresample=48000,aformat=channel_layouts=stereo,volume={music_volume},"
                     f"atrim=0:{total:.3f},afade=t=in:d=1.5,afade=t=out:st={max(0, total - 3):.3f}:d=3[bed]")
        parts.append("[voice]aformat=channel_layouts=stereo,asplit=2[vmain][vkey]")
        parts.append("[bed][vkey]sidechaincompress=threshold=0.02:ratio=6:attack=40:release=700:makeup=1[ducked]")
        parts.append("[vmain][ducked]amix=inputs=2:normalize=0:duration=first[mixed]")
        audio = "[mixed]"
    else:
        # Stereo here too: FFmpeg 9.1 hangs when loudnorm gets a mono track from amix.
        parts.append("[voice]aformat=channel_layouts=stereo[mixed]")
        audio = "[mixed]"
    parts.append(f"{audio}loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[aout]")
    cmd += ["-filter_complex", ";".join(parts), "-map", video, "-map", "[aout]",
            "-t", f"{total:.3f}", "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
    run(cmd)
