"""FFmpeg assembly: scene rendering (frames piped to ffmpeg), concatenation,
audio mixing with ducking and loudness normalisation, subtitles, probing."""
from __future__ import annotations

import json
import subprocess
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from PIL import Image

from .graphics import Ctx, Theme, background_frame, draw_captions, draw_chrome, draw_scene

VCODEC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-profile:v", "high"]


def run(cmd: list[str]) -> str:
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"command failed: {' '.join(cmd[:6])}...\n{p.stderr[-2000:]}")
    return p.stdout


def render_scene_job(job: dict) -> str:
    """Render one scene to an mp4 (video only). Runs in a worker process."""
    W, H, fps = job["W"], job["H"], job["fps"]
    dur = job["duration"]
    theme = Theme(**job["theme"])
    ctx = Ctx(W=W, H=H, theme=theme, section=job.get("section", ""), progress=tuple(job["progress"]), seed=job.get("seed", 1), vertical=H > W)
    if H > W and job.get("words"):
        ctx.extra["content_box"] = (int(H * 0.06), int(H * 0.64))
    out = job["out"]
    n = max(1, int(round(dur * fps)))
    proc = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-", *VCODEC, "-r", str(fps), out],
        stdin=subprocess.PIPE,
    )
    words = job.get("words") or []
    # Optional AI footage as the background (already conformed to W x H, fps and duration).
    bg = None
    if job.get("bg_video"):
        bg = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-i", job["bg_video"], "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-"],
                              stdout=subprocess.PIPE)
    overlay = bool(job.get("overlay", True))
    scrim = Image.new("RGBA", (W, H), (0, 0, 0, int(255 * (0.5 if overlay else 0.12))))
    frame_bytes, last = W * H * 3, None
    try:
        for i in range(n):
            t = i / fps
            if bg:
                buf = bg.stdout.read(frame_bytes)
                if len(buf) == frame_bytes:
                    last = buf
                img = Image.frombytes("RGB", (W, H), last).convert("RGBA") if last else background_frame(ctx, job["t_offset"] + t)
                img.alpha_composite(scrim)
                if overlay:
                    draw_scene(img, job["spec"], t, dur, ctx)
                else:
                    draw_chrome(img, ctx, t, dur, 1.0)
            else:
                img = background_frame(ctx, job["t_offset"] + t)
                draw_scene(img, job["spec"], t, dur, ctx)
            if words:
                draw_captions(img, words, t, ctx)
            proc.stdin.write(img.convert("RGB").tobytes())
    finally:
        proc.stdin.close()
        proc.wait()
        if bg:
            bg.stdout.close()
            bg.kill()
            bg.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed rendering {out}")
    return out


def conform_clip(paths: list[str], out: Path, W: int, H: int, fps: int, duration: float) -> Path:
    """Fit AI clips to a scene: join them, scale to cover W x H (centre crop), set the
    frame rate, then fit the length: trim if long, slow down up to 2x if short, and
    loop beyond that. Output has exactly round(duration * fps) frames and no audio."""
    n = max(1, int(round(duration * fps)))
    total = sum(float(probe(Path(p))["format"]["duration"]) for p in paths) or 0.001
    factor = duration / total
    parts = [f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps={fps}[v{i}]" for i in range(len(paths))]
    joined = "".join(f"[v{i}]" for i in range(len(paths))) + f"concat=n={len(paths)}:v=1:a=0[c]"
    if factor <= 1:
        tail = "[c]null[o]"
    elif factor <= 2:
        tail = f"[c]setpts={factor:.4f}*PTS,fps={fps}[o]"
    else:
        loop_frames = max(1, min(32767, int(total * 2 * fps)))
        tail = f"[c]setpts=2*PTS,fps={fps},loop=loop=-1:size={loop_frames}:start=0[o]"
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    for p in paths:
        cmd += ["-i", str(p)]
    run(cmd + ["-filter_complex", ";".join([*parts, joined, tail]), "-map", "[o]", "-frames:v", str(n), "-an", *VCODEC, "-r", str(fps), str(out)])
    return out


def render_scenes(jobs: list[dict], workers: int = 4) -> list[str]:
    if workers <= 1:
        return [render_scene_job(j) for j in jobs]
    with ProcessPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(render_scene_job, jobs))


def concat_videos(paths: list[str], out: Path) -> Path:
    lst = out.with_suffix(".txt")
    lst.write_text("".join(f"file '{Path(p).resolve()}'\n" for p in paths), encoding="utf-8")
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(out)])
    return out


def build_narration_track(segments: list[dict], total: float, out: Path) -> Path:
    """segments: [{"path": wav, "start": seconds}] -> one 48k stereo wav of length total."""
    if not segments:
        run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{total:.3f}", str(out)])
        return out
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    for s in segments:
        cmd += ["-i", s["path"]]
    parts = []
    for i, s in enumerate(segments):
        ms = int(s["start"] * 1000)
        parts.append(f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={ms}|{ms}[a{i}]")
    mix_in = "".join(f"[a{i}]" for i in range(len(segments)))
    filt = ";".join(parts) + f";{mix_in}amix=inputs={len(segments)}:normalize=0:dropout_transition=0,apad=whole_dur={total:.3f}[out]"
    run(cmd + ["-filter_complex", filt, "-map", "[out]", "-t", f"{total:.3f}", str(out)])
    return out


def mix_and_mux(video: Path, narration: Path, music: Path | None, out: Path, music_db: float = -20.0,
                sfx: Path | None = None, sfx_db: float = -9.0) -> Path:
    """Duck music under narration, add sound effects (not ducked, but under the voice), normalise to -14 LUFS
    (YouTube's reference), mux."""
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-i", str(narration)]
    if music and sfx:
        cmd += ["-i", str(music), "-i", str(sfx)]
        filt = (
            f"[2:a]aresample=48000,volume={music_db}dB[m];[3:a]aresample=48000,volume={sfx_db}dB[s];"
            "[1:a]asplit=2[v1][v2];"
            "[m][v2]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[duck];"
            "[v1][duck][s]amix=inputs=3:normalize=0:duration=first,loudnorm=I=-14:TP=-1.5:LRA=11,alimiter=limit=0.79:attack=1:release=50:level=disabled[a]"
        )
    elif music:
        cmd += ["-i", str(music)]
        filt = (
            f"[2:a]aresample=48000,volume={music_db}dB[m];"
            "[1:a]asplit=2[v1][v2];"
            "[m][v2]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[duck];"
            "[v1][duck]amix=inputs=2:normalize=0:duration=first,loudnorm=I=-14:TP=-1.5:LRA=11,alimiter=limit=0.79:attack=1:release=50:level=disabled[a]"
        )
    else:
        filt = "[1:a]loudnorm=I=-14:TP=-1.5:LRA=11,alimiter=limit=0.79:attack=1:release=50:level=disabled[a]"
    run(cmd + ["-filter_complex", filt, "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest", "-movflags", "+faststart", str(out)])
    return out


def probe(path: Path) -> dict:
    out = run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)])
    return json.loads(out)


def loudness(path: Path) -> dict:
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path), "-af", "ebur128=peak=true", "-f", "null", "-"], capture_output=True, text=True)
    txt = p.stderr
    res = {}
    import re

    m = re.findall(r"I:\s+(-?[\d.]+) LUFS", txt)
    if m:
        res["integrated_lufs"] = float(m[-1])
    m = re.findall(r"Peak:\s+(-?[\d.]+) dBFS", txt)
    if m:
        res["true_peak_dbfs"] = float(m[-1])
    return res


def silence_ratio(path: Path) -> float:
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path), "-af", "silencedetect=n=-45dB:d=1.5", "-f", "null", "-"], capture_output=True, text=True)
    import re

    total = sum(float(x) for x in re.findall(r"silence_duration: ([\d.]+)", p.stderr))
    dur = float(probe(path)["format"]["duration"])
    return total / dur if dur else 0.0


def frame_png(video: Path, t: float, out: Path) -> Path:
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1", str(out)])
    return out


# --------------------------------------------------------------------------- subtitles
def srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(cues: list[tuple[float, float, str]], out: Path) -> Path:
    lines = []
    for i, (a, b, txt) in enumerate(cues, 1):
        lines += [str(i), f"{srt_time(a)} --> {srt_time(b)}", txt, ""]
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def split_cue(text: str, start: float, end: float, max_chars: int = 84) -> list[tuple[float, float, str]]:
    """Split a sentence into caption-sized cues, timing proportional to characters."""
    words = text.split()
    chunks, cur = [], ""
    for w in words:
        if len(cur) + len(w) + 1 > max_chars and cur:
            chunks.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        chunks.append(cur)
    total = sum(len(c) for c in chunks) or 1
    out, t = [], start
    for c in chunks:
        d = (end - start) * len(c) / total
        out.append((t, t + d, _two_lines(c)))
        t += d
    return out


def _two_lines(text: str, width: int = 42) -> str:
    if len(text) <= width:
        return text
    words, a = text.split(), ""
    for i, w in enumerate(words):
        if len(a) + len(w) + 1 > len(text) / 2 and a:
            return a + "\n" + " ".join(words[i:])
        a = (a + " " + w).strip()
    return text


def word_timings(text: str, start: float, end: float) -> list[tuple[str, float, float]]:
    """Approximate per-word timing inside a sentence (weights = letters + pause)."""
    words = text.split()
    weights = [len(w.strip(",.?!;:")) + 2 + (3 if w.endswith((",", ".", "?", "!", ";", ":")) else 0) for w in words]
    total = sum(weights) or 1
    out, t = [], start
    for w, wt in zip(words, weights):
        d = (end - start) * wt / total
        out.append((w, t, t + d))
        t += d
    return out
