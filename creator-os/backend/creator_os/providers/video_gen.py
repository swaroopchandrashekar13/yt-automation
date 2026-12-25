"""AI video generation providers (optional, opt-in per run).

Everything that knows about a GPU provider or a video model lives in this module.
The default motion-graphics workflow never imports it, so it keeps working with
no GPU, no network and no key.

A provider runs one clip per job and exposes four calls:

    submit(spec)  -> job id          (spec: prompt, size, frames, optional start image)
    status(id)    -> JobStatus       (queued | running | completed | failed | cancelled)
    fetch(id, out)-> path of the mp4 (only after `completed`)
    cancel(id)    -> None            (best effort)

plus `health()` (free, no GPU time) and, for hourly machines, `ensure_started()`
and `stop()`.

Providers (CREATOR_OS_VIDEO_GEN_PROVIDER):

* ``runpod_serverless``: a RunPod Serverless endpoint running gpu-worker/ (pay per second,
  scales to zero). Uses https://api.runpod.ai/v2/<endpoint>/{run,status,cancel,health}.
* ``http_worker``: any machine running gpu-worker/ in server mode (an hourly GPU
  machine, your own box). Optional RunPod pod id lets the app start the machine
  when a run needs it and stop it when idle. A profile with ``"machine": "pod"``
  (the budget profiles) instead has the app rent a fresh RunPod pod when a run needs
  one and delete it as soon as the run's clips are done, so nothing is left billing.
* ``mock``: a stand-in that makes short synthetic clips with ffmpeg, for tests and
  for trying the workflow without renting anything. Costs nothing.

Quality profiles (CREATOR_OS_VIDEO_GEN_PROFILES) name the model, size, steps and
the licence record that Compliance checks. Profiles are data, not code: add or edit
one in the environment without touching this file."""
from __future__ import annotations

import base64
import json
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx

from .. import secrets_store
from ..config import default_visuals, get_settings
from ..db import CostEntry, Setting, session, utcnow
from ..logging_setup import get_logger

log = get_logger("video_gen")

MAX_CLIP_BYTES = 200_000_000  # a 10 s clip is a few MB; anything this large is wrong

# --------------------------------------------------------------------------- profiles
# The licence records are what Compliance checks before upload. Check them against the
# model's own licence page before you rely on them; they were read on 2026-12-14.
#
# Model and GPU are picked together (see docs/AI_VIDEO.md, "Picking the model and the GPU"):
# `gpu_types` is the RunPod GPU priority list `creator-os gpu-setup` deploys the profile on,
# `container_disk_gb` leaves room for the weights, and `gpu_usd_per_hour` is that GPU tier's
# serverless price, read from runpod.io/pricing on 2026-12-14 (gpu-setup copies it into the
# profile's `usd_per_hour` once it deploys the profile; until then the global price applies). "fast" and "standard" run the
# same model, so they share one endpoint; "high" needs an 80 GB card and gets its own endpoint
# (its `endpoint_id`, written by gpu-setup into CREATOR_OS_VIDEO_GEN_PROFILES).
# The budget profiles rent an hourly 24 GB card on RunPod's Community Cloud (RTX 4090 at $0.34/hour on
# runpod.io/gpu-models/rtx-4090, read 2026-12-14; the pod's own price is read back when it is created) and
# only for the key scenes (`max_clips`), with the rest in motion graphics.
_BUDGET_GPUS = ["NVIDIA GeForce RTX 4090", "NVIDIA GeForce RTX 3090", "NVIDIA RTX A5000", "NVIDIA L4"]
_BUDGET_POD = {"machine": "pod", "cloud_type": "COMMUNITY", "gpu_types": _BUDGET_GPUS, "container_disk_gb": 80,
               "gpu_usd_per_hour": 0.34, "max_clips": 15, "boot_minutes": 30}
_WAN_5B_GPUS = ["NVIDIA L40S", "NVIDIA RTX 6000 Ada Generation", "NVIDIA L40", "NVIDIA RTX A6000", "NVIDIA A40"]
_WAN_5B_LICENSE = {"license": "Apache-2.0", "commercial_use": True, "url": "https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B"}
DEFAULT_PROFILES: dict[str, dict] = {
    "budget": {
        "label": "Budget (LTX-Video 2B on an hourly 24 GB GPU, key scenes only)",
        "model": "Lightricks/LTX-Video",
        "width": 768, "height": 512, "frames": 121, "fps": 24, "steps": 30, "guidance": 3.0,
        "est_gpu_s_per_clip": 60,  # planning figure for an RTX 4090, not measured; gpu-setup's test clip measures it
        **_BUDGET_POD,
        "license": {"license": "LTX-Video Open Weights License", "commercial_use": True,
                    "conditions": "free below $10M yearly revenue; outputs must be disclosed as AI-generated",
                    "url": "https://huggingface.co/Lightricks/LTX-Video"},
    },
    "budget_wan": {
        "label": "Budget, Wan (Wan 2.2 5B on an hourly 24 GB GPU, slower, key scenes only)",
        "model": "Wan-AI/Wan2.2-TI2V-5B-Diffusers",
        "width": 960, "height": 544, "frames": 121, "fps": 24, "steps": 20, "guidance": 5.0,
        "est_gpu_s_per_clip": 180,  # planning figure: 5.6 min measured on a 3090 at 1280x704, 20 steps (insiderllm.com), scaled
        **_BUDGET_POD,
        "pod_env": {"CPU_OFFLOAD": "1"},  # 5B with its text encoder needs offloading to fit in 24 GB
        "license": _WAN_5B_LICENSE,
    },
    "fast": {
        "label": "Fast (Wan 2.2 5B, 960x544, fewer steps)",
        "model": "Wan-AI/Wan2.2-TI2V-5B-Diffusers",
        "width": 960, "height": 544, "frames": 121, "fps": 24, "steps": 25, "guidance": 5.0,
        "est_gpu_s_per_clip": 150,
        "gpu_types": _WAN_5B_GPUS, "container_disk_gb": 60, "gpu_usd_per_hour": 1.89,
        "license": _WAN_5B_LICENSE,
    },
    "standard": {
        "label": "Standard (Wan 2.2 5B, 1280x704)",
        "model": "Wan-AI/Wan2.2-TI2V-5B-Diffusers",
        "width": 1280, "height": 704, "frames": 121, "fps": 24, "steps": 40, "guidance": 5.0,
        "est_gpu_s_per_clip": 300,
        "gpu_types": _WAN_5B_GPUS, "container_disk_gb": 60, "gpu_usd_per_hour": 1.89,
        "license": _WAN_5B_LICENSE,
    },
    "high": {
        "label": "High (Wan 2.2 14B, 1280x720, needs an 80 GB GPU)",
        "model": "Wan-AI/Wan2.2-T2V-A14B-Diffusers",
        "width": 1280, "height": 720, "frames": 81, "fps": 16, "steps": 40, "guidance": 4.0, "guidance_2": 3.0,
        "image_input": False,  # text-to-video only; image-to-video A14B would need a second 80 GB endpoint
        "est_gpu_s_per_clip": 1200,
        "gpu_types": ["NVIDIA A100 80GB PCIe", "NVIDIA A100-SXM4-80GB", "NVIDIA H100 80GB HBM3", "NVIDIA H100 PCIe"],
        "container_disk_gb": 140, "gpu_usd_per_hour": 2.99,
        "license": {"license": "Apache-2.0", "commercial_use": True, "url": "https://huggingface.co/Wan-AI/Wan2.2-T2V-A14B"},
    },
}


def profile_usd_per_hour(profile: dict) -> float:
    """The GPU price for a profile's estimates and ledger: its own `usd_per_hour` (gpu-setup
    writes it for the profile it deploys), then a rented-machine profile's listed GPU price, or else
    CREATOR_OS_VIDEO_GEN_USD_PER_HOUR."""
    listed = profile.get("gpu_usd_per_hour") if profile.get("machine") == "pod" else None
    return float(profile.get("usd_per_hour") or listed or get_settings().video_gen_usd_per_hour)


# Scene types whose keyframe is a picture rather than a chart: good start images ("auto").
PICTURE_SCENES = {"dot_map", "wave", "orbit"}

TERMINAL = {"completed", "failed", "cancelled"}


class VideoGenError(RuntimeError):
    """A provider call failed. `retryable` says whether trying again may help."""

    def __init__(self, msg: str, retryable: bool = True):
        super().__init__(msg)
        self.retryable = retryable


class ComputeUnavailable(VideoGenError):
    """No usable GPU: not configured, unreachable, or the machine would not start."""

    def __init__(self, msg: str):
        super().__init__(msg, retryable=True)


@dataclass
class JobStatus:
    state: str  # queued | running | completed | failed | cancelled
    gpu_seconds: float = 0.0
    error: str = ""
    output: dict = field(default_factory=dict)
    delay_seconds: float = 0.0  # time before the job ran: queue wait plus the worker's cold start (RunPod's delayTime)


def profiles() -> dict[str, dict]:
    """Built-in profiles, overridden or extended by CREATOR_OS_VIDEO_GEN_PROFILES."""
    out = {k: dict(v) for k, v in DEFAULT_PROFILES.items()}
    for name, p in (get_settings().video_gen_profiles or {}).items():
        out[name] = {**out.get(name, {}), **p}
    return out


def get_profile(name: str | None) -> tuple[str, dict]:
    ps = profiles()
    name = name or get_settings().video_gen_default_profile
    if name not in ps:
        raise ValueError(f"Unknown video profile '{name}'. Choose one of: {', '.join(sorted(ps))}")
    p = ps[name]
    missing = [k for k in ("model", "width", "height", "frames", "fps", "est_gpu_s_per_clip", "license") if k not in p]
    if missing:
        raise ValueError(f"Video profile '{name}' is missing {missing}")
    return name, p


def clip_spec(profile: dict, prompt: str, negative: str, vertical: bool, image_path: str | None, seed: int) -> dict:
    """The job input sent to the GPU worker (see gpu-worker/README.md)."""
    w, h = int(profile["width"]), int(profile["height"])
    if vertical:
        w, h = h, w
    if profile.get("image_input") is False and not profile.get("model_i2v"):
        image_path = None  # a text-only model: the clip starts from the prompt
    spec = {"model": profile.get("model_i2v") if image_path and profile.get("model_i2v") else profile["model"],
            "prompt": prompt, "negative_prompt": negative, "width": w, "height": h, "num_frames": int(profile["frames"]),
            "fps": int(profile["fps"]), "steps": int(profile.get("steps", 30)), "guidance": float(profile.get("guidance", 5.0)), "seed": seed}
    if profile.get("guidance_2") is not None:
        spec["guidance_2"] = float(profile["guidance_2"])
    if image_path:
        spec["image_b64"] = _image_b64(image_path, w, h)
    return spec


def _image_b64(path: str, w: int, h: int) -> str:
    """Resize/crop the start image to the clip size and send it as JPEG (well under the 10 MB request limit)."""
    from io import BytesIO

    from PIL import Image, ImageOps

    img = ImageOps.fit(Image.open(path).convert("RGB"), (w, h))
    buf = BytesIO()
    img.save(buf, "JPEG", quality=90)
    return base64.b64encode(buf.getvalue()).decode()


def _save_output(output: dict, out: Path, client: httpx.Client, headers: dict | None = None) -> Path:
    """Worker output is {"video_b64": ...} or {"video_url": "https://..."}."""
    out.parent.mkdir(parents=True, exist_ok=True)
    if output.get("video_b64"):
        data = base64.b64decode(output["video_b64"])
    elif output.get("video_url"):
        url = output["video_url"]
        if urlparse(url).scheme != "https":
            raise VideoGenError("Worker returned a non-https video URL", retryable=False)
        r = client.get(url, headers=headers or {}, follow_redirects=True, timeout=300)
        r.raise_for_status()
        data = r.content
    else:
        raise VideoGenError("Worker finished without a video in its output", retryable=True)
    if not data or len(data) > MAX_CLIP_BYTES:
        raise VideoGenError(f"Clip size {len(data)} bytes is out of range", retryable=True)
    out.write_bytes(data)
    _check_video(out)
    return out


def _check_video(path: Path) -> None:
    p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "json", str(path)],
                       capture_output=True, text=True)
    try:
        ok = p.returncode == 0 and json.loads(p.stdout)["streams"]
    except (ValueError, KeyError):
        ok = False
    if not ok:
        path.unlink(missing_ok=True)
        raise VideoGenError("The returned file is not a playable video", retryable=True)


def _http_error(e: Exception, what: str) -> VideoGenError:
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        if code in (401, 403):
            return VideoGenError(f"{what}: the GPU provider refused the key ({code}). Check it in Settings.", retryable=False)
        if code in (400, 404, 413, 422):
            return VideoGenError(f"{what}: request rejected ({code}): {e.response.text[:300]}", retryable=False)
        return VideoGenError(f"{what}: provider error {code}", retryable=True)
    return VideoGenError(f"{what}: {type(e).__name__}: {e}", retryable=True)


# --------------------------------------------------------------------------- providers
class Provider:
    name = "base"
    hourly = False  # billed while the machine runs (needs ensure_started/stop)
    # per_job: the app charges each job's billed seconds. uptime: the app charges the machine's
    # running time instead (a pod it starts and stops), so jobs themselves are not charged again.
    billing = "per_job"

    def configured(self) -> tuple[bool, str]:
        return True, ""

    def health(self) -> dict:  # pragma: no cover - interface
        raise NotImplementedError

    def ensure_started(self) -> None:
        return None

    def stop(self) -> None:
        return None

    def submit(self, spec: dict) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    def status(self, job_id: str) -> JobStatus:  # pragma: no cover - interface
        raise NotImplementedError

    def fetch(self, job_id: str, st: JobStatus, out: Path) -> Path:  # pragma: no cover - interface
        raise NotImplementedError

    def cancel(self, job_id: str) -> None:
        return None


class MockProvider(Provider):
    """Synthetic clips made locally with ffmpeg: no GPU, no network, $0. Set
    CREATOR_OS_VIDEO_GEN_MOCK_FAIL to a comma list of prompt substrings to make those
    jobs fail (used by the tests to exercise the fallback)."""

    name = "mock"

    def __init__(self):
        self.dir = get_settings().data_dir / "mock_gpu"
        self.dir.mkdir(parents=True, exist_ok=True)

    def health(self) -> dict:
        return {"ok": True, "detail": "stand-in GPU (local ffmpeg)"}

    def submit(self, spec: dict) -> str:
        jid = f"mock-{int(time.time() * 1000)}-{abs(hash(spec['prompt'])) % 10**8}-{spec['seed']}"
        fails = [s for s in get_settings().video_gen_mock_fail.split(",") if s.strip()]
        meta = {"spec": {k: v for k, v in spec.items() if k != "image_b64"}, "fail": any(s.strip() in spec["prompt"] for s in fails)}
        (self.dir / f"{jid}.json").write_text(json.dumps(meta), encoding="utf-8")
        return jid

    def status(self, job_id: str) -> JobStatus:
        f = self.dir / f"{job_id}.json"
        if not f.exists():
            return JobStatus("failed", error="unknown job")
        meta = json.loads(f.read_text(encoding="utf-8"))
        if meta.get("cancelled"):
            return JobStatus("cancelled")
        if meta["fail"]:
            return JobStatus("failed", error="mock failure")
        return JobStatus("completed", gpu_seconds=1.0)

    def fetch(self, job_id: str, st: JobStatus, out: Path) -> Path:
        spec = json.loads((self.dir / f"{job_id}.json").read_text(encoding="utf-8"))["spec"]
        out.parent.mkdir(parents=True, exist_ok=True)
        w, h = spec["width"] // 4 * 2, spec["height"] // 4 * 2  # small, even sizes keep tests fast
        dur = spec["num_frames"] / spec["fps"]
        hue = spec["seed"] * 37 % 360
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate={spec['fps']}:duration={dur:.3f}",
                        "-vf", f"hue=h={hue}", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(out)], check=True)
        return out

    def cancel(self, job_id: str) -> None:
        f = self.dir / f"{job_id}.json"
        if f.exists():
            meta = json.loads(f.read_text(encoding="utf-8"))
            meta["cancelled"] = True
            f.write_text(json.dumps(meta), encoding="utf-8")


RUNPOD_STATES = {"IN_QUEUE": "queued", "IN_PROGRESS": "running", "COMPLETED": "completed", "FAILED": "failed",
                 "CANCELLED": "cancelled", "TIMED_OUT": "failed"}


def _runpod_key() -> str:
    return secrets_store.resolve("runpod_api_key", get_settings().runpod_api_key.get_secret_value())


def _worker_token() -> str:
    return secrets_store.resolve("video_worker_token", get_settings().video_worker_token.get_secret_value())


RUNPOD_REST = "https://rest.runpod.io/v1"


def _pod_url(pod_id: str) -> str:
    """RunPod's HTTPS proxy address for port 8000 of a pod."""
    return f"https://{pod_id}-8000.proxy.runpod.net"


class RunPodServerless(Provider):
    """RunPod Serverless queue endpoint (pay per second while a worker runs)."""

    name = "runpod_serverless"

    def __init__(self, client: httpx.Client | None = None, endpoint: str | None = None):
        st = get_settings()
        self.endpoint = (endpoint or st.runpod_endpoint_id).strip()
        self.base = f"https://api.runpod.ai/v2/{self.endpoint}"
        self.client = client or httpx.Client(timeout=60)

    def configured(self) -> tuple[bool, str]:
        if not self.endpoint:
            return False, "Set CREATOR_OS_RUNPOD_ENDPOINT_ID to your serverless endpoint id."
        if not _runpod_key():
            return False, "Add a RunPod API key (Settings, or CREATOR_OS_RUNPOD_API_KEY)."
        return True, ""

    def _h(self) -> dict:
        return {"authorization": _runpod_key(), "content-type": "application/json"}

    def health(self) -> dict:
        ok, why = self.configured()
        if not ok:
            raise ComputeUnavailable(why)
        try:
            r = self.client.get(f"{self.base}/health", headers=self._h())
            r.raise_for_status()
        except Exception as e:  # noqa: BLE001
            err = _http_error(e, "health check")
            raise ComputeUnavailable(str(err)) from e
        j = r.json()
        return {"ok": True, "detail": f"workers {j.get('workers', {})}, jobs {j.get('jobs', {})}", "raw": j}

    def submit(self, spec: dict) -> str:
        try:
            r = self.client.post(f"{self.base}/run", headers=self._h(), json={"input": spec})
            r.raise_for_status()
        except Exception as e:  # noqa: BLE001
            raise _http_error(e, "submit") from e
        jid = r.json().get("id")
        if not jid:
            raise VideoGenError("RunPod did not return a job id")
        return jid

    def status(self, job_id: str) -> JobStatus:
        try:
            r = self.client.get(f"{self.base}/status/{job_id}", headers=self._h())
            r.raise_for_status()
        except Exception as e:  # noqa: BLE001
            raise _http_error(e, "status") from e
        j = r.json()
        state = RUNPOD_STATES.get(j.get("status", ""), "queued")
        out = j.get("output") if isinstance(j.get("output"), dict) else {}
        if state == "completed" and out.get("error"):
            state = "failed"
        err = str(j.get("error") or out.get("error") or "")[:500]
        return JobStatus(state, gpu_seconds=float(j.get("executionTime") or 0) / 1000.0, error=err, output=out,
                         delay_seconds=float(j.get("delayTime") or 0) / 1000.0)

    def fetch(self, job_id: str, st: JobStatus, out: Path) -> Path:
        return _save_output(st.output, out, self.client)

    def cancel(self, job_id: str) -> None:
        try:
            self.client.post(f"{self.base}/cancel/{job_id}", headers=self._h())
        except Exception as e:  # noqa: BLE001
            log.warning("cancel failed", extra={"data": {"job": job_id, "error": str(e)}})


class HTTPWorker(Provider):
    """gpu-worker/ in server mode on any machine.

    * With CREATOR_OS_RUNPOD_POD_ID set (or a profile's `pod_id`), the app starts that RunPod pod
      when a run needs it (with a hard stop time as a safety net) and stops it after
      CREATOR_OS_VIDEO_GEN_IDLE_STOP_MINUTES idle.
    * With a profile's `"machine": "pod"` (the budget profiles), the app rents a fresh pod for the
      run (RunPod REST `POST /pods`, Community Cloud by default) and deletes it as soon as no run has
      clips on it. Nothing stays on the account, so nothing bills between runs, and a stopped
      Community pod can't get stuck on a host whose GPU someone else took."""

    name = "http_worker"

    def __init__(self, client: httpx.Client | None = None, profile: dict | None = None, profile_name: str = "",
                 token: str | None = None):
        st = get_settings()
        prof = profile or {}
        self.profile_name = profile_name
        self._token = token  # gpu-setup passes the token it just made; otherwise Settings or the environment
        self.client = client or httpx.Client(timeout=60)
        self.on_demand = prof.get("machine") == "pod"
        self.prof = prof
        if self.on_demand:
            v = machine_session()
            live = bool(v.get("charged_until")) and v.get("on_demand")
            self.pod_id = v.get("pod", "") if live else ""
            self.url = _pod_url(self.pod_id) if self.pod_id else ""
            self.hourly, self.billing = True, "uptime"
            return
        self.url = (prof.get("worker_url") or st.video_worker_url).rstrip("/")
        self.pod_id = (prof.get("pod_id") or st.runpod_pod_id).strip()
        self.hourly = bool(self.pod_id) or st.video_gen_hourly
        self.billing = "uptime" if self.pod_id else "per_job"  # without a pod id the app can't see when the machine is on

    def configured(self) -> tuple[bool, str]:
        if self.on_demand:
            if not _runpod_key():
                return False, "Renting the GPU machine needs a RunPod API key (Settings, or CREATOR_OS_RUNPOD_API_KEY)."
            if not (self.prof.get("image") or get_settings().video_gen_worker_image):
                return False, "Run `creator-os gpu-setup --profile budget` first: it sets the worker image this profile rents."
            if not self.token():
                return False, "The GPU machine needs a worker token; `creator-os gpu-setup --profile budget` makes one."
            return True, ""
        if not self.url:
            return False, "Set CREATOR_OS_VIDEO_WORKER_URL to the GPU worker's https address."
        if urlparse(self.url).scheme != "https" and urlparse(self.url).hostname not in ("127.0.0.1", "localhost"):
            return False, "The GPU worker address must be https (or localhost)."
        if self.pod_id and not _runpod_key():
            return False, "Starting and stopping the pod needs a RunPod API key."
        return True, ""

    def token(self) -> str:
        return self._token if self._token is not None else _worker_token()

    def _h(self) -> dict:
        tok = self.token()
        return {"authorization": f"Bearer {tok}"} if tok else {}

    def _pod_headers(self) -> dict:
        return {"authorization": f"Bearer {_runpod_key()}", "content-type": "application/json"}

    def _pod_action(self, action: str, **extra) -> dict | None:
        """None when RunPod says the pod is already in that state (409)."""
        r = self.client.post(f"https://api.runpod.io/v2/pods/{self.pod_id}/action", json={"action": action, **extra},
                             headers=self._pod_headers())
        if r.status_code == 409:
            return None
        r.raise_for_status()
        return r.json() if r.content else {}

    def keep_alive(self) -> None:
        """Keep RunPod's own stop time at least half a lease ahead while the app uses the pod, so a
        run that starts on a pod that is already on isn't stopped partway through, while the pod
        still stops by itself within one lease if the app goes away. Never raises. A rented pod
        (`machine: pod`) has no RunPod stop time: its worker deletes the pod itself after
        IDLE_SHUTDOWN_MINUTES without a job, which is its safety net instead."""
        if not self.pod_id or self.on_demand:
            return
        lease = timedelta(minutes=max(1, get_settings().video_gen_pod_lease_minutes))
        now = utcnow()
        v = machine_session()
        if not v.get("charged_until"):  # the app isn't counting it as on (stopped, or never seen running)
            return
        if v.get("stop_at") and datetime.fromisoformat(v["stop_at"]) - now > lease / 2:
            return
        new = now + lease
        try:
            r = self.client.patch(f"https://api.runpod.io/v2/pods/{self.pod_id}", json={"stopAt": _rfc3339(new)}, headers=self._pod_headers())
            r.raise_for_status()
        except Exception as e:  # noqa: BLE001 - the next pass tries again; the old stop time still stands
            log.warning("could not move the pod's stop time; will retry", extra={"data": {"pod": self.pod_id, "error": str(e)[:300]}})
            return
        set_machine_stop_at(new)
        log.info("gpu machine stop time moved", extra={"data": {"pod": self.pod_id, "stop_at": _rfc3339(new)}})

    # ---------------------------------------------------------------- a rented pod (machine: pod)
    def _rest(self, method: str, path: str, body: dict | None = None) -> httpx.Response:
        return self.client.request(method, f"{RUNPOD_REST}{path}", json=body, headers=self._pod_headers())

    def pod_body(self) -> dict:
        """The RunPod `POST /pods` request for this profile (no secrets but the worker token)."""
        st = get_settings()
        p = self.prof
        models = ",".join(m for m in (p.get("model"), p.get("model_i2v")) if m)
        env = {"MODE": "http", "WORKER_TOKEN": self.token(), "ALLOWED_MODELS": models, "PRELOAD_MODELS": p.get("model", ""),
               "IDLE_SHUTDOWN_MINUTES": str(max(5, st.video_gen_idle_stop_minutes * 2)),
               "MAX_UPTIME_MINUTES": str(max(60, st.video_gen_max_minutes_per_video + int(p.get("boot_minutes") or 30))),
               **{k: str(v) for k, v in (p.get("pod_env") or {}).items()}}
        return {"name": f"creator-os-{self.profile_name or 'budget'}"[:60], "imageName": p.get("image") or st.video_gen_worker_image,
                "cloudType": p.get("cloud_type", "COMMUNITY"), "gpuTypeIds": list(p.get("gpu_types") or _BUDGET_GPUS),
                "gpuTypePriority": "custom", "gpuCount": 1, "containerDiskInGb": int(p.get("container_disk_gb") or 80),
                "volumeInGb": 0, "ports": ["8000/http"], "env": env}

    def _create_pod(self) -> None:
        try:
            r = self._rest("POST", "/pods", self.pod_body())
            r.raise_for_status()
        except Exception as e:  # noqa: BLE001
            err = _http_error(e, "rent a GPU machine")
            if isinstance(e, httpx.HTTPStatusError) and e.response.status_code in (400, 404, 409, 500, 503):
                raise ComputeUnavailable(f"RunPod couldn't rent a {self.prof.get('cloud_type', 'COMMUNITY').title()} Cloud GPU of the "
                                         f"profile's types right now ({e.response.status_code}: {e.response.text[:200]}); "
                                         "will try again.") from e
            raise ComputeUnavailable(f"Could not rent the GPU machine: {err}") from e
        j = r.json()
        self.pod_id = str(j.get("id") or "")
        if not self.pod_id:
            raise ComputeUnavailable("RunPod did not return a pod id")
        self.url = _pod_url(self.pod_id)
        rate = float(j.get("adjustedCostPerHr") or j.get("costPerHr") or 0) or profile_usd_per_hour(self.prof)
        # Billed from this moment (image pull and model download included), not from the first clip.
        open_machine_session(None, restart=True, pod=self.pod_id, usd_per_hour=rate, on_demand=True, profile=self.profile_name)
        log.info("gpu machine rented", extra={"data": {"pod": self.pod_id, "usd_per_hour": rate, "gpu": (j.get("machine") or {}).get("gpuTypeId")}})

    def _pod_state(self) -> str:
        """RUNNING | EXITED | TERMINATED | GONE | UNKNOWN (when RunPod can't be asked)."""
        try:
            r = self._rest("GET", f"/pods/{self.pod_id}")
        except httpx.HTTPError:
            return "UNKNOWN"
        if r.status_code == 404:
            return "GONE"
        if r.status_code >= 400:
            return "UNKNOWN"
        return str((r.json() or {}).get("desiredStatus") or "UNKNOWN")

    def _ensure_rented(self) -> None:
        v = machine_session()
        if self.pod_id and v.get("profile") not in ("", None, self.profile_name):
            raise ComputeUnavailable(f"The rented GPU machine is busy with the '{v['profile']}' profile; waiting for it to finish.")
        if self.pod_id:
            try:
                self.client.get(f"{self.url}/health", headers=self._h(), timeout=10).raise_for_status()
                return  # up and serving
            except Exception:  # noqa: BLE001 - still booting, or gone
                pass
            state = self._pod_state()
            if state in ("RUNNING", "UNKNOWN"):
                raise ComputeUnavailable("The rented GPU machine is starting (pulling the worker image and the model).")
            close_machine_session()  # it stopped or was deleted (its own idle timer, or by hand): rent a new one
            self.pod_id, self.url = "", ""
        self._create_pod()
        raise ComputeUnavailable("Rented a GPU machine; waiting for it to start.")

    def ensure_started(self) -> None:
        ok, why = self.configured()
        if not ok:
            raise ComputeUnavailable(why)
        if self.on_demand:
            self._ensure_rented()
            return
        if not self.pod_id:
            return
        try:
            self.client.get(f"{self.url}/health", headers=self._h(), timeout=10).raise_for_status()
            up = True
        except Exception:  # noqa: BLE001 - not up yet: start it
            up = False
        if up:
            open_machine_session(None, restart=False, pod=self.pod_id, usd_per_hour=self.prof.get("usd_per_hour"))
            self.keep_alive()  # a run starting on a pod that is already on moves its stop time forward
            return
        stop_dt = utcnow() + timedelta(minutes=max(1, get_settings().video_gen_pod_lease_minutes))
        stop_at = _rfc3339(stop_dt)
        try:
            started = self._pod_action("start", stopAt=stop_at) is not None  # RunPod stops it at stop_at even if this app dies
        except Exception as e:  # noqa: BLE001
            raise ComputeUnavailable(f"Could not start the GPU machine: {_http_error(e, 'start')}") from e
        # The machine bills from this moment (booting and the model download included), not from its first clip.
        open_machine_session(stop_dt if started else None, restart=started, pod=self.pod_id, usd_per_hour=self.prof.get("usd_per_hour"))
        if not started:
            self.keep_alive()  # it was already starting: make sure its stop time is ahead too
        log.info("gpu machine starting", extra={"data": {"pod": self.pod_id, "stop_at": stop_at, "already_starting": not started}})

    def stop(self) -> None:
        if not self.pod_id:
            return
        if self.on_demand:
            r = self._rest("DELETE", f"/pods/{self.pod_id}")
            if r.status_code not in (200, 204, 404):
                r.raise_for_status()
            log.info("gpu machine deleted", extra={"data": {"pod": self.pod_id}})
            return
        self._pod_action("stop")
        log.info("gpu machine stopped", extra={"data": {"pod": self.pod_id}})

    def health(self) -> dict:
        ok, why = self.configured()
        if not ok:
            raise ComputeUnavailable(why)
        if self.on_demand and not self.pod_id:  # nothing rented: check the key without renting anything (free)
            try:
                self._rest("GET", "/pods").raise_for_status()
            except Exception as e:  # noqa: BLE001
                raise ComputeUnavailable(f"RunPod not reachable: {_http_error(e, 'check the key')}") from e
            return {"ok": True, "detail": "RunPod key works. No GPU machine is rented now; a run rents one when it needs it."}
        try:
            r = self.client.get(f"{self.url}/health", headers=self._h(), timeout=15)
            r.raise_for_status()
        except Exception as e:  # noqa: BLE001
            raise ComputeUnavailable(f"GPU worker not reachable: {_http_error(e, 'health')}") from e
        return {"ok": True, "detail": json.dumps(r.json())[:300]}

    def submit(self, spec: dict) -> str:
        try:
            r = self.client.post(f"{self.url}/jobs", headers=self._h(), json={"input": spec})
            r.raise_for_status()
        except Exception as e:  # noqa: BLE001
            raise _http_error(e, "submit") from e
        jid = r.json().get("id")
        if not jid:
            raise VideoGenError("Worker did not return a job id")
        return jid

    def status(self, job_id: str) -> JobStatus:
        try:
            r = self.client.get(f"{self.url}/jobs/{job_id}", headers=self._h())
            r.raise_for_status()
        except Exception as e:  # noqa: BLE001
            raise _http_error(e, "status") from e
        j = r.json()
        state = j.get("status", "queued")
        if state not in TERMINAL | {"queued", "running"}:
            state = "queued"
        return JobStatus(state, gpu_seconds=float(j.get("gpu_seconds") or 0), error=str(j.get("error") or "")[:500], output=j.get("output") or {})

    def fetch(self, job_id: str, st: JobStatus, out: Path) -> Path:
        if st.output.get("video_b64") or st.output.get("video_url"):
            return _save_output(st.output, out, self.client)
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            r = self.client.get(f"{self.url}/jobs/{job_id}/video", headers=self._h(), timeout=300)
            r.raise_for_status()
        except Exception as e:  # noqa: BLE001
            raise _http_error(e, "download") from e
        if len(r.content) > MAX_CLIP_BYTES:
            raise VideoGenError("Clip too large")
        out.write_bytes(r.content)
        _check_video(out)
        return out

    def cancel(self, job_id: str) -> None:
        try:
            self.client.post(f"{self.url}/jobs/{job_id}/cancel", headers=self._h())
        except Exception as e:  # noqa: BLE001
            log.warning("cancel failed", extra={"data": {"job": job_id, "error": str(e)}})


PROVIDERS = {"mock": MockProvider, "runpod_serverless": RunPodServerless, "http_worker": HTTPWorker}


def get_provider(name: str | None = None, endpoint: str | None = None, profile: str | None = None) -> Provider:
    """`endpoint` picks a RunPod Serverless endpoint other than CREATOR_OS_RUNPOD_ENDPOINT_ID,
    for a profile that runs on its own endpoint (its `endpoint_id`). `profile` names the run's
    profile, whose own `provider`, `endpoint_id`, `worker_url`, `pod_id` or `machine` win over the
    global settings (so a budget profile can rent an hourly pod while "standard" stays on
    Serverless). CREATOR_OS_VIDEO_GEN_PROVIDER=mock always wins: it's the free trial mode."""
    glob = get_settings().video_gen_provider.strip()
    pname, prof = "", {}
    if profile:
        try:
            pname, prof = get_profile(profile)
        except ValueError:
            pname, prof = "", {}
    if glob == "mock":
        name = "mock"
    else:
        name = (name or prof.get("provider") or glob).strip()
        if not name and prof.get("machine") == "pod":
            name = "http_worker"
    if not name:
        raise ComputeUnavailable("No GPU provider is set up (CREATOR_OS_VIDEO_GEN_PROVIDER is empty).")
    if name not in PROVIDERS:
        raise ComputeUnavailable(f"Unknown GPU provider '{name}'. Choose one of: {', '.join(PROVIDERS)}")
    if name == "runpod_serverless" and (endpoint or prof.get("endpoint_id")):
        return RunPodServerless(endpoint=endpoint or prof.get("endpoint_id"))
    if name == "http_worker" and prof:
        return HTTPWorker(profile=prof, profile_name=pname)
    return PROVIDERS[name]()


def provider_name(profile: str | None) -> str:
    """The provider a run on this profile uses ("none" when no GPU is set up). Never raises."""
    try:
        return get_provider(profile=profile).name
    except ComputeUnavailable:
        return "none"


def machine_provider() -> Provider | None:
    """The provider of the hourly machine the app is counting (a rented pod's profile, or the
    global one). None when there's no such machine."""
    v = machine_session()
    try:
        if v.get("profile"):
            return get_provider(profile=v["profile"])
        return get_provider()
    except ComputeUnavailable:
        return None


def describe() -> dict:
    """What the dashboard shows: provider, whether it is set up, profiles, limits. No secrets."""
    st = get_settings()
    info = {"provider": st.video_gen_provider or None, "configured": False, "detail": "", "hourly": False,
            "profiles": {k: {"label": v.get("label", k), "model": v.get("model"), "license": v.get("license", {}).get("license"),
                             "est_gpu_s_per_clip": v.get("est_gpu_s_per_clip"), "usd_per_hour": profile_usd_per_hour(v),
                             "own_endpoint": bool(v.get("endpoint_id")), "max_clips": int(v.get("max_clips") or 0),
                             "machine": v.get("machine") or ("serverless" if v.get("endpoint_id") else ""),
                             "measured": bool(v.get("measured"))} for k, v in profiles().items()},
            "default_visuals": default_visuals(),
            "default_profile": st.video_gen_default_profile, "start_from": st.video_gen_start_from, "overlay": st.video_gen_overlay,
            "limits": {"usd_per_hour": st.video_gen_usd_per_hour, "max_usd_per_video": st.video_gen_max_usd_per_video,
                       "monthly_budget_usd": st.video_gen_monthly_budget_usd, "max_minutes_per_video": st.video_gen_max_minutes_per_video,
                       "clip_timeout_s": st.video_gen_clip_timeout_s, "clip_retries": st.video_gen_clip_retries,
                       "max_parallel_jobs": st.video_gen_max_parallel_jobs, "idle_stop_minutes": st.video_gen_idle_stop_minutes,
                       "max_ai_clips": st.video_gen_max_ai_clips},
            "paid_calls_enabled": st.allow_paid_calls}
    try:
        p = get_provider(profile=st.video_gen_default_profile)
        ok, why = p.configured()
        info.update(configured=ok, detail=why, hourly=p.hourly, provider=p.name)
    except ComputeUnavailable as e:
        info["detail"] = str(e)
    return info


# --------------------------------------------------------------------------- idle stop (hourly machines)
_ACTIVE_KEY = "video_gen:last_active"


def touch_active() -> None:
    with session() as s:
        rec = s.get(Setting, _ACTIVE_KEY)
        val = {"at": utcnow().isoformat(), "stopped": False}
        if rec:
            rec.value = val
        else:
            s.add(Setting(key=_ACTIVE_KEY, value=val))


def request_stop_when_done() -> None:
    """A run's clips are all back and its profile stops the machine when done (the budget profiles):
    ask the poller to stop the machine at its next pass, as soon as no run has clips on it, instead
    of waiting out the idle window. Another run that starts using it clears the request."""
    with session() as s:
        rec = s.get(Setting, _ACTIVE_KEY)
        if rec and not rec.value.get("stopped"):
            rec.value = {**rec.value, "stop_now": True}


def stop_if_idle(busy: bool, clips_busy: bool | None = None) -> bool:
    """Called by the worker's poller. Stops an hourly machine after the idle window, or straight
    away when a run asked for it (request_stop_when_done) and no run has clips on the GPU
    (`clips_busy`; other steps of a run, like rendering, don't need the GPU). Returns True when it
    sent a stop."""
    st = get_settings()
    v = machine_session()
    if not st.video_gen_provider and not v.get("charged_until"):
        return False
    accrue_machine_time(min_seconds=300)  # idle time between runs is billed too; runs charge their own passes
    with session() as s:
        rec = s.get(Setting, _ACTIVE_KEY)
        val = dict(rec.value) if rec else None
    if not val or val.get("stopped"):
        return False
    now_ok = val.get("stop_now") and not (busy if clips_busy is None else clips_busy)
    if not now_ok:
        if busy or datetime.fromisoformat(val["at"]) > utcnow() - timedelta(minutes=st.video_gen_idle_stop_minutes):
            return False
    try:
        p = machine_provider() if v.get("charged_until") else get_provider()
        if p is None or not p.hourly:
            return False
        p.stop()
    except Exception as e:  # noqa: BLE001
        log.warning("idle stop failed; will retry", extra={"data": {"error": str(e)}})
        return False  # still running, so its time keeps being counted
    close_machine_session()
    with session() as s:
        s.get(Setting, _ACTIVE_KEY).value = {**val, "stopped": True, "stop_now": False}
    return True


# --------------------------------------------------------------------------- hourly machine time
# A pod the app starts bills for every second it is on: booting, downloading the model, making
# clips and idling until it is stopped. The app counts that running time, from the start request
# until it stops the pod (or RunPod's own stop time passes), as `gpu:http_worker` machine time,
# so the per-video cap, the monthly GPU budget and the global budgets all see it.
_MACHINE_KEY = "video_gen:machine"
_machine_lock = threading.Lock()  # the run worker and the poller both charge machine time


def _rfc3339(d: datetime) -> str:
    """RunPod's stopAt format: RFC 3339 in UTC, e.g. 2026-12-15T18:30:00Z."""
    return d.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def machine_session() -> dict:
    """What the app knows about the hourly machine it counts: started_at, charged_until (None once
    stopped), stop_at (RunPod's own stop time, if set) and the hourly price."""
    with session() as s:
        rec = s.get(Setting, _MACHINE_KEY)
        return dict(rec.value) if rec else {}


def set_machine_stop_at(stop_at: datetime) -> None:
    with _machine_lock, session() as s:
        rec = s.get(Setting, _MACHINE_KEY)
        if rec and rec.value.get("charged_until"):
            rec.value = {**rec.value, "stop_at": stop_at.isoformat()}


def keep_pod_alive() -> None:
    """Called by the poller while a run has clips on the GPU (it may be queued behind other runs, so
    its own passes can't renew the pod's stop time). Never raises."""
    try:
        p = machine_provider()
        if isinstance(p, HTTPWorker) and p.pod_id and p.configured()[0]:
            p.keep_alive()
    except Exception as e:  # noqa: BLE001
        log.warning("keep-alive failed", extra={"data": {"error": str(e)[:300]}})


def _machine_end(v: dict, now: datetime) -> datetime:
    return min(now, datetime.fromisoformat(v["stop_at"])) if v.get("stop_at") else now


def _charge_machine(s, v: dict, now: datetime, run_id: str | None) -> tuple[float, float, dict]:
    """Add a cost entry for the running time since the last charge, inside session `s`, so the
    entry and the new charged-until time are saved together. Returns (seconds, usd, new value)."""
    end = _machine_end(v, now)
    secs = max(0.0, (end - datetime.fromisoformat(v["charged_until"])).total_seconds())
    if secs <= 0:
        return 0.0, 0.0, v
    usd = secs * float(v.get("usd_per_hour") or get_settings().video_gen_usd_per_hour) / 3600.0
    s.add(CostEntry(provider="gpu:http_worker", model="machine time", units={"uptime_seconds": round(secs, 1), "pod": v.get("pod", "")},
                    usd=round(usd, 6), run_id=run_id))
    return secs, usd, {**v, "charged_until": end.isoformat()}


def open_machine_session(stop_at: datetime | None, restart: bool, pod: str = "", usd_per_hour: float | None = None,
                         on_demand: bool = False, profile: str = "") -> None:
    """Start counting the machine's running time. restart=True: the app has just started it
    (count from now; any earlier count is settled first). restart=False: it is already up; keep
    the count going, or start one now if there is none (for example a pod you started by hand).
    `on_demand`: a pod the app rented for `profile` and deletes when done."""
    now = utcnow()
    with _machine_lock, session() as s:
        rec = s.get(Setting, _MACHINE_KEY)
        v = dict(rec.value) if rec else {}
        counting = bool(v.get("charged_until")) and _machine_end(v, now) == now  # open and not past RunPod's stop time
        if counting and not restart:
            return
        if v.get("charged_until"):
            _charge_machine(s, v, now, None)
        val = {"pod": pod, "started_at": now.isoformat(), "charged_until": now.isoformat(),
               "stop_at": stop_at.isoformat() if stop_at else None,
               "usd_per_hour": float(usd_per_hour or get_settings().video_gen_usd_per_hour), "on_demand": on_demand, "profile": profile}
        if rec:
            rec.value = val
        else:
            s.add(Setting(key=_MACHINE_KEY, value=val))


def accrue_machine_time(run_id: str | None = None, min_seconds: float = 0.0) -> tuple[float, float]:
    """Charge the machine's running time since the last charge (to `run_id` when a run's pass
    calls it). Waits until at least `min_seconds` have built up, to keep the ledger short.
    Returns (seconds, usd); (0, 0) when no hourly machine is being counted."""
    now = utcnow()
    with _machine_lock, session() as s:
        rec = s.get(Setting, _MACHINE_KEY)
        v = dict(rec.value) if rec else {}
        if not v.get("charged_until"):
            return 0.0, 0.0
        pending = (_machine_end(v, now) - datetime.fromisoformat(v["charged_until"])).total_seconds()
        if pending <= 0 or pending < min_seconds:
            return 0.0, 0.0
        secs, usd, rec.value = _charge_machine(s, v, now, run_id)
        return secs, usd


def close_machine_session() -> None:
    """The machine was stopped: charge its last stretch and stop counting."""
    now = utcnow()
    with _machine_lock, session() as s:
        rec = s.get(Setting, _MACHINE_KEY)
        v = dict(rec.value) if rec else {}
        if not v.get("charged_until"):
            return
        _, _, v = _charge_machine(s, v, now, None)
        rec.value = {**v, "charged_until": None, "stopped_at": _machine_end(v, now).isoformat()}
