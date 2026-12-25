# GPU worker for the optional AI video clips

This folder runs on the GPU you rent, not in the app. It turns one clip request into one short
mp4 with an open-source video model through Hugging Face `diffusers`. Setup, costs and limits are
in [docs/AI_VIDEO.md](../docs/AI_VIDEO.md).

**Untested on a GPU.** The code is syntax-checked only. Video pipelines change between `diffusers`
releases, so the first run on your account may need a pinned `diffusers` version or a different
model id in the app's profile.

| File | Purpose |
|---|---|
| `generate.py` | Loads the model once per container and makes a clip; validates the request first |
| `handler.py` | RunPod Serverless entry point (`MODE=serverless`, the default) |
| `server.py` | HTTP mode for an hourly machine (`MODE=http`) |
| `Dockerfile` | CUDA 12.4 + PyTorch 2.5 image with ffmpeg |

## Request and response

The app sends `{"input": spec}`:

```json
{"model": "Wan-AI/Wan2.2-TI2V-5B-Diffusers", "prompt": "...", "negative_prompt": "...",
 "width": 1280, "height": 704, "num_frames": 121, "fps": 24, "steps": 40, "guidance": 5.0,
 "seed": 1001, "image_b64": "<optional JPEG start image>"}
```

In `http` mode, `GET /health` answers 503 with `{"loading": true}` until the models in `PRELOAD_MODELS`
have loaded, so the app sends no clip before the model is ready.

`guidance_2` is added for Wan 2.2 A14B. The worker returns `{"video_b64": "<mp4>", "seconds": <generation
time>, "load_seconds": <model load time in this job>}` (or `{"video_url": "https://..."}`); clips over
`MAX_OUTPUT_BYTES` are re-encoded smaller first. A request that can never
work comes back as `{"error": "bad input: ..."}`, which the app does not retry.

## Settings (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `MODE` | `serverless` | `serverless` (RunPod) or `http` |
| `WORKER_TOKEN` | (required for `http`) | Bearer token the app sends; set the same value as "GPU worker token" in the app |
| `ALLOWED_MODELS` | any | Comma-separated model ids this worker may load; set it so a stray request can't download other models |
| `MAX_FRAMES` | `241` | Largest `num_frames` accepted |
| `MAX_PIXELS` | `921600` | Largest width × height accepted (1280×720) |
| `CPU_OFFLOAD` | off | `1` fits larger models on smaller cards, more slowly |
| `JOB_TTL_S` | `1800` | `http` mode: how long finished clips are kept in memory |
| `PRELOAD_MODELS` | none | Comma-separated model ids loaded while a serverless worker starts, so jobs only generate (`gpu-setup` sets it) |
| `MAX_OUTPUT_BYTES` | `7000000` | Clips larger than this are re-encoded before they are returned |
| `IDLE_SHUTDOWN_MINUTES` | off | `http` mode on RunPod: the worker deletes its own pod after this long with no job (the budget profiles set it), a safety net if the app has stopped. Best effort: it uses the pod's own `RUNPOD_API_KEY` |
| `MAX_UPTIME_MINUTES` | off | `http` mode on RunPod: the worker deletes its own pod after this long in any case |
| `HF_HOME` | `/root/.cache/huggingface` | Model cache on the container disk; RunPod's model cache (`/runpod-volume/huggingface-cache`) is used instead when the endpoint has one |

The image is built by `.github/workflows/gpu-worker.yml` and deployed by `python -m creator_os.cli gpu-setup`.

The `budget` profile runs `Lightricks/LTX-Video` (LTX-Video 2B) through `LTXPipeline` and
`LTXImageToVideoPipeline`. Its licence allows commercial use below $10M yearly revenue and asks that
outputs are disclosed as AI-generated.

Some models (for example LTX-2.x) need you to accept their licence on Hugging Face and set
`HF_TOKEN` in the worker's environment. Keep that token in your provider's secret settings,
never in this repository.
