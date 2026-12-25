"""Shared clip generator for the optional AI video worker (runs on the rented GPU, not in the app).

Input (the app's providers/video_gen.py clip_spec):
  model, prompt, negative_prompt, width, height, num_frames, fps, steps, guidance, seed, image_b64 (optional)
  guidance_2 (optional; the second guidance scale of Wan 2.2 A14B's low-noise expert)
Output: {"video_b64": <mp4 bytes, base64>, "seconds": <generation time>, "load_seconds": <model load time
         in this job, 0 when it was already loaded>, "model": <model id>}

Weights come from RunPod's model cache when the endpoint has one (/runpod-volume/huggingface-cache),
otherwise they download to the container disk on the worker's first start.

UNTESTED ON A GPU. Written against the Hugging Face diffusers API (DiffusionPipeline,
export_to_video). Video pipelines change between diffusers releases; if a model will not
load, pin a diffusers version that supports it or point the profile at a model that does.
"""
from __future__ import annotations

import base64
import io
import os
import tempfile
import threading
import time

# RunPod's model cache (the endpoint's "Model" field) puts weights here; use them instead of downloading.
_RUNPOD_CACHE = "/runpod-volume/huggingface-cache/hub"
if os.path.isdir(_RUNPOD_CACHE) and not os.environ.get("HF_HUB_CACHE"):
    os.environ["HF_HUB_CACHE"] = _RUNPOD_CACHE

import subprocess  # noqa: E402

import torch  # noqa: E402
from diffusers import DiffusionPipeline  # noqa: E402
from diffusers.utils import export_to_video  # noqa: E402
from PIL import Image  # noqa: E402

ALLOWED_MODELS = {m.strip() for m in os.environ.get("ALLOWED_MODELS", "").split(",") if m.strip()}  # empty = any
MAX_FRAMES = int(os.environ.get("MAX_FRAMES", "241"))
MAX_PIXELS = int(os.environ.get("MAX_PIXELS", str(1280 * 720)))
MAX_OUTPUT_BYTES = int(os.environ.get("MAX_OUTPUT_BYTES", str(7_000_000)))  # re-encode above this (job results are size-limited)
I2V_CLASSES = ("WanImageToVideoPipeline", "LTXConditionPipeline", "LTXImageToVideoPipeline", "HunyuanVideoImageToVideoPipeline")
_pipes: dict[tuple[str, bool], object] = {}
_lock = threading.Lock()  # one generation at a time per GPU


class BadInput(ValueError):
    """The request can never succeed as sent (the app does not retry these)."""


def _validate(spec: dict) -> dict:
    model = str(spec.get("model") or "")
    if not model or (ALLOWED_MODELS and model not in ALLOWED_MODELS):
        raise BadInput(f"model {model!r} is not allowed on this worker")
    w, h, n = int(spec.get("width", 0)), int(spec.get("height", 0)), int(spec.get("num_frames", 0))
    if w <= 0 or h <= 0 or w * h > MAX_PIXELS or w % 16 or h % 16:
        raise BadInput("width and height must be positive multiples of 16 within MAX_PIXELS")
    if not 1 <= n <= MAX_FRAMES:
        raise BadInput(f"num_frames must be 1..{MAX_FRAMES}")
    if not str(spec.get("prompt") or "").strip():
        raise BadInput("prompt is empty")
    return spec


def _load(model: str, i2v: bool):
    key = (model, i2v)
    if key in _pipes:
        return _pipes[key]
    import diffusers

    kw = {"torch_dtype": torch.bfloat16}
    pipe = None
    other = _pipes.get((model, not i2v))  # the same checkpoint loaded the other way: share its weights
    if other is not None:
        names = I2V_CLASSES if i2v else ("WanPipeline", "LTXPipeline", "HunyuanVideoPipeline")
        for cls in names:
            if hasattr(diffusers, cls) and hasattr(getattr(diffusers, cls), "from_pipe"):
                try:
                    pipe = getattr(diffusers, cls).from_pipe(other)
                    break
                except Exception:  # noqa: BLE001 - wrong family; try the next
                    pipe = None
    if pipe is None and i2v:  # some families keep image-to-video in a separate pipeline class on the same checkpoint
        for cls in I2V_CLASSES:
            if hasattr(diffusers, cls):
                try:
                    pipe = getattr(diffusers, cls).from_pretrained(model, **kw)
                    break
                except Exception:  # noqa: BLE001 - wrong family; try the next
                    pipe = None
    if pipe is None:
        pipe = DiffusionPipeline.from_pretrained(model, **kw)
    if other is None:
        if os.environ.get("CPU_OFFLOAD") == "1":
            pipe.enable_model_cpu_offload()  # fits bigger models on smaller cards, slower
        else:
            pipe.to("cuda")
    _pipes[key] = pipe
    return pipe


def preload(models: str) -> None:
    """Load models while the worker starts (PRELOAD_MODELS), so a job's time is generation only."""
    for m in (x.strip() for x in models.split(",")):
        if m:
            with _lock:
                _load(m, False)


def _shrink(path: str) -> None:
    """Re-encode a clip that is too big to return in a job result."""
    if os.path.getsize(path) <= MAX_OUTPUT_BYTES:
        return
    small = path + ".small.mp4"
    for crf in (23, 28, 32):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", path, "-c:v", "libx264", "-preset", "medium", "-crf", str(crf),
                        "-pix_fmt", "yuv420p", "-an", small], check=True)
        if os.path.getsize(small) <= MAX_OUTPUT_BYTES:
            break
    os.replace(small, path)


def generate(spec: dict) -> dict:
    spec = _validate(spec)
    image = None
    if spec.get("image_b64"):
        image = Image.open(io.BytesIO(base64.b64decode(spec["image_b64"]))).convert("RGB")
    with _lock:
        t_load = time.time()
        pipe = _load(spec["model"], image is not None)
        load_s = time.time() - t_load
        t0 = time.time()
        args = dict(prompt=spec["prompt"], negative_prompt=spec.get("negative_prompt") or None, width=int(spec["width"]),
                    height=int(spec["height"]), num_frames=int(spec["num_frames"]), num_inference_steps=int(spec.get("steps", 30)),
                    guidance_scale=float(spec.get("guidance", 5.0)),
                    generator=torch.Generator("cuda").manual_seed(int(spec.get("seed", 0))))
        if image is not None:
            args["image"] = image
        if spec.get("guidance_2") is not None:
            args["guidance_scale_2"] = float(spec["guidance_2"])
        try:
            frames = pipe(**args).frames[0]
        except TypeError:
            args.pop("negative_prompt", None)  # a few pipelines take no negative prompt
            frames = pipe(**args).frames[0]
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "clip.mp4")
        export_to_video(frames, path, fps=int(spec.get("fps", 24)))
        gen_s = time.time() - t0
        _shrink(path)
        with open(path, "rb") as f:
            data = f.read()
    return {"video_b64": base64.b64encode(data).decode(), "seconds": round(gen_s, 1), "load_seconds": round(load_s, 1),
            "model": spec["model"]}
