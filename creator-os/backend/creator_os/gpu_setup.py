"""One-command GPU setup for the optional AI video clips on RunPod.

    python -m creator_os.cli gpu-setup [--profile budget] [--yes] ...
    python -m creator_os.cli gpu-status
    python -m creator_os.cli gpu-teardown [--profile standard] [--yes]

gpu-setup reads the RunPod API key from backend/.env (CREATOR_OS_RUNPOD_API_KEY) or the key saved in
Settings, then:

1. checks that the worker image (gpu-worker/, built by .github/workflows/gpu-worker.yml) can be
   pulled without a login, since RunPod pulls it anonymously;
2. shows the plan (model, GPU, price, estimated cost of a 6-minute video) and asks before spending;
3. creates or updates a RunPod template and a scale-to-zero Serverless endpoint for the profile's
   model (no workers run, and nothing is billed, until a job arrives);
4. sends one test clip through the same code the pipeline uses, checks it plays, records its cost
   in the ledger and measures the GPU seconds a clip really takes;
5. writes the endpoint, the GPU price and the measured time into backend/.env, keeping every other
   line as it was.

Nothing here prints the key. Spending happens only in step 4 and in the runs that use AI video;
the endpoint itself costs nothing while it is idle (workersMin is 0).

The budget profiles (`"machine": "pod"`, the recommended start) work differently: there is no
endpoint. A run rents an hourly 24 GB pod on RunPod's Community Cloud, makes its clips on it and
deletes it when they are done. For those, gpu-setup checks the image, makes a worker token, rents one
pod for a test clip, measures it, deletes the pod and writes the profile into backend/.env.
"""
from __future__ import annotations

import json
import math
import re
import secrets
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import httpx

from .config import get_settings, reset_settings
from .logging_setup import get_logger

log = get_logger("gpu_setup")

REST = "https://rest.runpod.io/v1"
NAME_PREFIX = "creator-os-"
IMAGE_NAME = "ai-creator-os-gpu-worker"  # the package .github/workflows/gpu-worker.yml pushes to GHCR
IDLE_TIMEOUT_S = 60  # longer than the app's poll interval, so a worker stays warm between a run's clips
SIX_MIN_WORDS = 900  # narration at about 150 words a minute
INR_PER_USD = 93.0  # for the rupee figures only; Bank of England rate on 2026-12-10 was 92.76
TEST_PROMPT = ("Slow aerial shot over a misty harbour at dawn, old fishing boats at anchor, soft golden light, "
               "cinematic documentary footage")


class SetupError(RuntimeError):
    """A step failed; the message says what to do. It never contains the key."""


# --------------------------------------------------------------------------- RunPod REST
class RunPodAPI:
    """The few RunPod REST v1 calls the setup needs (https://docs.runpod.io/api-reference)."""

    def __init__(self, key: str, client: httpx.Client | None = None):
        if not key:
            raise SetupError("No RunPod API key. Put CREATOR_OS_RUNPOD_API_KEY=... in backend/.env "
                             "(or save it in the dashboard under Settings > AI video), then run this again.")
        self._key = key
        self.client = client or httpx.Client(timeout=60)

    def _req(self, method: str, path: str, body: dict | None = None, params: dict | None = None):
        try:
            r = self.client.request(method, f"{REST}{path}", json=body, params=params,
                                    headers={"authorization": f"Bearer {self._key}", "content-type": "application/json"})
        except httpx.HTTPError as e:
            raise SetupError(f"Could not reach RunPod ({type(e).__name__}). Check your internet connection.") from e
        if r.status_code in (401, 403):
            raise SetupError("RunPod refused the API key. Make a new key with read/write access in RunPod > Settings > API Keys.")
        if r.status_code >= 400:
            raise SetupError(f"RunPod said {r.status_code} to {method} {path}: {r.text[:300]}")
        return r.json() if r.content else {}

    def templates(self) -> list[dict]:
        out = self._req("GET", "/templates")
        return out if isinstance(out, list) else out.get("templates", [])

    def create_template(self, body: dict) -> dict:
        return self._req("POST", "/templates", body)

    def update_template(self, tid: str, body: dict) -> dict:
        return self._req("PATCH", f"/templates/{tid}", body)

    def delete_template(self, tid: str) -> None:
        self._req("DELETE", f"/templates/{tid}")

    def endpoints(self) -> list[dict]:
        out = self._req("GET", "/endpoints")
        return out if isinstance(out, list) else out.get("endpoints", [])

    def endpoint(self, eid: str) -> dict:
        return self._req("GET", f"/endpoints/{eid}", params={"includeWorkers": "true"})

    def create_endpoint(self, body: dict) -> dict:
        return self._req("POST", "/endpoints", body)

    def update_endpoint(self, eid: str, body: dict) -> dict:
        return self._req("PATCH", f"/endpoints/{eid}", body)

    def delete_endpoint(self, eid: str) -> None:
        self._req("DELETE", f"/endpoints/{eid}")

    def pods(self) -> list[dict]:
        out = self._req("GET", "/pods")
        return out if isinstance(out, list) else out.get("pods", [])

    def delete_pod(self, pid: str) -> None:
        self._req("DELETE", f"/pods/{pid}")


# --------------------------------------------------------------------------- worker image
def default_image() -> str:
    """CREATOR_OS_VIDEO_GEN_WORKER_IMAGE, or the GHCR image this repository's workflow builds."""
    st = get_settings()
    if st.video_gen_worker_image:
        return st.video_gen_worker_image
    try:
        url = subprocess.run(["git", "remote", "get-url", "origin"], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        url = ""
    m = re.search(r"github\.com[:/]([^/]+)/", url)
    if not m:
        raise SetupError("Can't tell which worker image to use. Pass --image ghcr.io/<you>/ai-creator-os-gpu-worker:latest "
                         "or set CREATOR_OS_VIDEO_GEN_WORKER_IMAGE.")
    return f"ghcr.io/{m.group(1).lower()}/{IMAGE_NAME}:latest"


def image_pullable(image: str, client: httpx.Client | None = None) -> bool | None:
    """True if anyone can pull the image (RunPod pulls without a login), False if not, None when
    the registry isn't one this check knows (the deploy then finds out)."""
    m = re.match(r"^ghcr\.io/([^:@]+)(?::([\w.\-]+))?$", image)
    if not m:
        return None
    repo, tag = m.group(1), m.group(2) or "latest"
    c = client or httpx.Client(timeout=30)
    try:
        t = c.get("https://ghcr.io/token", params={"scope": f"repository:{repo}:pull", "service": "ghcr.io"})
        if t.status_code != 200:
            return False
        token = t.json().get("token", "")
        r = c.head(f"https://ghcr.io/v2/{repo}/manifests/{tag}", headers={
            "authorization": f"Bearer {token}",
            "accept": ", ".join(["application/vnd.oci.image.index.v1+json", "application/vnd.oci.image.manifest.v1+json",
                                 "application/vnd.docker.distribution.manifest.list.v2+json",
                                 "application/vnd.docker.distribution.manifest.v2+json"])})
        return r.status_code == 200
    except httpx.HTTPError:
        return None


# --------------------------------------------------------------------------- plan
@dataclass
class Plan:
    profile: str
    prof: dict
    model: str
    name: str
    gpu_types: list[str]
    disk_gb: int
    usd_per_hour: float
    clip_timeout_s: int
    clips_6min: int
    usd_per_clip: float
    usd_6min: float
    boot_s: float = 0.0  # a rented pod: time to start and download the model, billed

    @property
    def rented(self) -> bool:
        return self.prof.get("machine") == "pod"

    def lines(self) -> list[str]:
        if self.rented:
            lim = self.prof.get("max_clips")
            return [
                f"Profile:   {self.profile} ({self.prof.get('label', '')})",
                f"Model:     {self.model} ({self.prof['license']['license']})",
                f"GPU:       {self.gpu_types[0]} (then {', '.join(self.gpu_types[1:]) or 'none'}) on RunPod "
                f"{str(self.prof.get('cloud_type', 'COMMUNITY')).title()} Cloud, about ${self.usd_per_hour:.2f}/hour "
                f"({inr(self.usd_per_hour)}). Rented when a run needs it and deleted when its clips are done.",
                (f"Clips:     up to {lim} clips a video get AI footage (key scenes first); the rest use motion graphics."
                 if lim else "Clips:     every scene gets AI footage, within the spending caps."),
                f"Estimate:  about ${self.usd_6min:.2f} ({inr(self.usd_6min)}) for a 6-minute video: {self.clips_6min} clips at about "
                f"{self.prof['est_gpu_s_per_clip']} s each plus about {round(self.boot_s / 60)} minutes to start. A planning figure; "
                "the test clip measures it.",
            ]
        return [
            f"Profile:   {self.profile} ({self.prof.get('label', '')})",
            f"Model:     {self.model} ({self.prof['license']['license']})",
            f"GPU:       {self.gpu_types[0]} (then {', '.join(self.gpu_types[1:]) or 'none'}) at about ${self.usd_per_hour:.2f}/hour, "
            "billed per second only while a clip is being made",
            f"Endpoint:  {self.name}, 0 workers when idle (costs nothing), up to {get_settings().video_gen_max_parallel_jobs} at once",
            f"Estimate:  about ${self.usd_per_clip:.2f} a clip, about ${self.usd_6min:.2f} for a 6-minute video "
            f"({self.clips_6min} clips with Shorts). A planning figure; the test clip measures the real one.",
        ]


def inr(usd: float) -> str:
    return f"about Rs {usd * INR_PER_USD:,.0f}" if usd * INR_PER_USD >= 10 else f"about Rs {usd * INR_PER_USD:.1f}"


def endpoint_name(model: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", model.split("/")[-1].lower()).strip("-").replace("-diffusers", "")
    return f"{NAME_PREFIX}{slug}"[:60]


def make_plan(profile: str | None) -> Plan:
    from .agents.ai_video import rough_clip_count
    from .providers import video_gen as vg

    name, prof = vg.get_profile(profile)
    gpus = list(prof.get("gpu_types") or [])
    if not gpus:
        raise SetupError(f"Profile '{name}' has no gpu_types, so the setup doesn't know which GPU to rent. "
                         "Add them to the profile in CREATOR_OS_VIDEO_GEN_PROFILES.")
    rate = float(prof.get("usd_per_hour") or prof.get("gpu_usd_per_hour") or get_settings().video_gen_usd_per_hour)
    est = float(prof["est_gpu_s_per_clip"])
    clips = rough_clip_count(SIX_MIN_WORDS, 2, name)
    timeout = max(get_settings().video_gen_clip_timeout_s, int(math.ceil(est * 2.5 / 60) * 60))
    if prof.get("machine") == "pod":
        boot = float(prof.get("boot_estimate_s") or 900)
        per_clip = est * rate / 3600
        return Plan(name, prof, prof["model"], f"{NAME_PREFIX}{name}"[:60], gpus, int(prof.get("container_disk_gb") or 80), rate,
                    timeout, clips, per_clip, per_clip * clips + boot * rate / 3600, boot)
    per_clip = (est + IDLE_TIMEOUT_S / 3) * rate / 3600  # a little idle time between clips, shared by the clips
    return Plan(name, prof, prof["model"], endpoint_name(prof["model"]), gpus, int(prof.get("container_disk_gb") or 60), rate,
                timeout, clips, per_clip, per_clip * clips)


# --------------------------------------------------------------------------- deploy
def _models_for(prof: dict) -> list[str]:
    return [m for m in (prof["model"], prof.get("model_i2v")) if m]


def deploy(api: RunPodAPI, plan: Plan, image: str) -> dict:
    """Create or update the template and the endpoint. Returns {"endpoint_id", "template_id", "created"}."""
    st = get_settings()
    models = ",".join(_models_for(plan.prof))
    tpl_body = {"name": plan.name, "imageName": image, "isServerless": True, "containerDiskInGb": plan.disk_gb,
                "env": {"MODE": "serverless", "ALLOWED_MODELS": models, "PRELOAD_MODELS": plan.model},
                "readme": "AI Creator OS video worker (gpu-worker/). Managed by `creator-os gpu-setup`."}
    tpl = next((t for t in api.templates() if t.get("name") == plan.name), None)
    if tpl:
        api.update_template(tpl["id"], {k: v for k, v in tpl_body.items() if k != "isServerless"})
    else:
        tpl = api.create_template(tpl_body)
    ep_body = {"name": plan.name, "templateId": tpl["id"], "gpuTypeIds": plan.gpu_types, "gpuCount": 1,
               "workersMin": 0, "workersMax": max(1, st.video_gen_max_parallel_jobs), "idleTimeout": IDLE_TIMEOUT_S,
               "executionTimeoutMs": plan.clip_timeout_s * 1000, "flashboot": True, "scalerType": "QUEUE_DELAY", "scalerValue": 4}
    # RunPod may add a suffix (" -fb") to a FlashBoot endpoint's name, so match on the start.
    ep = next((e for e in api.endpoints() if str(e.get("name", "")).startswith(plan.name)), None)
    created = ep is None
    if ep:
        api.update_endpoint(ep["id"], ep_body)
    else:
        ep = api.create_endpoint(ep_body)
    return {"endpoint_id": ep["id"], "template_id": tpl["id"], "created": created}


# --------------------------------------------------------------------------- test clip
def test_clip(plan: Plan, endpoint_id: str, out_dir: Path, say: Callable[[str], None] = print,
              provider=None, poll_s: float = 10.0, timeout_s: float | None = None) -> dict:
    """Send one real clip through the pipeline's own provider code and wait for it. The first
    clip on a new endpoint includes pulling the image and downloading the model (RunPod doesn't
    bill the image pull; the download is billed while the worker runs)."""
    from . import costs
    from .providers import video_gen as vg

    st = get_settings()
    prov = provider or vg.get_provider("runpod_serverless", endpoint=endpoint_id)
    spec = vg.clip_spec(plan.prof, TEST_PROMPT, st.video_gen_negative, False, None, 7)
    t0 = time.time()
    jid = prov.submit(spec)
    say(f"Test clip sent (job {jid}). A new endpoint first pulls the image and downloads the model, "
        "so this can take 10-30 minutes. Ctrl+C cancels the job.")
    deadline = t0 + (timeout_s or max(2700, plan.clip_timeout_s + 1800))
    last = ""
    try:
        while True:
            s = prov.status(jid)
            if s.state != last:
                say(f"  {time.strftime('%H:%M:%S')}  {s.state}")
                last = s.state
            if s.state in vg.TERMINAL:
                break
            if time.time() > deadline:
                prov.cancel(jid)
                raise SetupError("The test clip took too long and was cancelled. Check the endpoint's logs in the RunPod console "
                                 "(Serverless > the endpoint > Logs), then run gpu-setup again.")
            time.sleep(poll_s)
    except KeyboardInterrupt:
        prov.cancel(jid)
        raise SetupError("Cancelled. The job was cancelled on RunPod too.") from None
    billed_s = s.gpu_seconds + s.delay_seconds + IDLE_TIMEOUT_S  # cold start + run + idle: errs high
    usd = billed_s * plan.usd_per_hour / 3600
    costs.record("gpu:runpod_serverless", plan.model, {"gpu_seconds": round(billed_s, 1), "test_clip": True}, usd)
    if s.state != "completed":
        raise SetupError(f"The test clip {s.state}: {s.error or 'no detail'}. Check the endpoint's logs in the RunPod console.")
    out = prov.fetch(jid, s, out_dir / "gpu_setup_test_clip.mp4")  # checks it plays
    gen_s = float(s.output.get("seconds") or s.gpu_seconds)
    return {"path": str(out), "gen_seconds": round(gen_s, 1), "job_seconds": round(s.gpu_seconds, 1),
            "start_seconds": round(s.delay_seconds, 1), "usd": round(usd, 3), "wall_seconds": round(time.time() - t0)}


# --------------------------------------------------------------------------- test clip on a rented pod
def test_pod_clip(plan: Plan, image: str, token: str, out_dir: Path, say: Callable[[str], None] = print,
                  provider=None, poll_s: float = 15.0, boot_timeout_s: float | None = None) -> dict:
    """Rent one pod the way a run does, make one clip on it and delete the pod, whatever happens
    (Ctrl+C included). Its running time is recorded in the ledger as machine time."""
    from .providers import video_gen as vg

    st = get_settings()
    prov = provider or vg.HTTPWorker(profile={**plan.prof, "image": image}, profile_name=plan.profile, token=token)
    spec = vg.clip_spec(plan.prof, TEST_PROMPT, st.video_gen_negative, False, None, 7)
    t0 = time.time()
    boot_deadline = t0 + (boot_timeout_s or float(plan.prof.get("boot_minutes") or 30) * 60 + 600)
    last, rate, boot_s = "", plan.usd_per_hour, 0.0
    try:
        say("Renting a GPU machine for the test clip. It pulls the worker image and downloads the model first, "
            "which usually takes 10-20 minutes. Ctrl+C stops and deletes it.")
        while True:
            try:
                prov.ensure_started()
                break
            except vg.ComputeUnavailable as e:
                if str(e) != last:
                    say(f"  {time.strftime('%H:%M:%S')}  {e}")
                    last = str(e)
                if time.time() > boot_deadline:
                    raise SetupError("The GPU machine didn't become ready in time. Its logs are in the RunPod console "
                                     "(Pods > the creator-os pod > Logs) until it is deleted; run gpu-setup again to retry.") from None
                time.sleep(poll_s)
        boot_s = time.time() - t0
        rate = float(vg.machine_session().get("usd_per_hour") or rate)
        say(f"  Machine ready after {boot_s / 60:.1f} minutes ({getattr(prov, 'pod_id', '')}, ${rate:.2f}/hour).")
        jid = prov.submit(spec)
        deadline = time.time() + plan.clip_timeout_s + 600
        while True:
            js = prov.status(jid)
            if js.state != last:
                say(f"  {time.strftime('%H:%M:%S')}  clip {js.state}")
                last = js.state
            if js.state in vg.TERMINAL:
                break
            if time.time() > deadline:
                prov.cancel(jid)
                raise SetupError("The test clip took too long. Check the pod's logs in the RunPod console, then run gpu-setup again.")
            time.sleep(min(poll_s, 10))
        if js.state != "completed":
            raise SetupError(f"The test clip {js.state}: {js.error or 'no detail'}. Check the pod's logs in the RunPod console.")
        out = prov.fetch(jid, js, out_dir / "gpu_setup_test_clip.mp4")  # checks it plays
        gen_s = float(js.output.get("seconds") or js.gpu_seconds)
    except KeyboardInterrupt:
        raise SetupError("Cancelled. The GPU machine is being deleted.") from None
    finally:
        pod = getattr(prov, "pod_id", "")
        try:
            prov.stop()
        except Exception as e:  # noqa: BLE001
            say(f"  Could not delete the GPU machine ({type(e).__name__}). Delete pod {pod} in the RunPod console "
                "(Pods) so it stops billing.")
        v = vg.machine_session()
        vg.close_machine_session()  # records the machine time in Costs
    secs = max(0.0, time.time() - t0)
    usd = secs * float(v.get("usd_per_hour") or rate) / 3600
    return {"path": str(out), "gen_seconds": round(gen_s, 1), "boot_seconds": round(boot_s), "usd": round(usd, 3),
            "usd_per_hour": rate, "wall_seconds": round(secs)}


# --------------------------------------------------------------------------- .env
def update_env(path: Path, updates: dict[str, str]) -> list[str]:
    """Set KEY=value lines in an .env file, keeping every other line (and comment) as it was.
    Returns the keys that changed."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    changed, seen = [], set()
    for i, line in enumerate(lines):
        m = re.match(r"^\s*([A-Z0-9_]+)\s*=(.*)$", line)
        if m and m.group(1) in updates:
            key = m.group(1)
            new = f"{key}={updates[key]}"
            if line.strip() != new:
                lines[i] = new
                changed.append(key)
            seen.add(key)
    missing = [k for k in updates if k not in seen]
    if missing:
        lines += ["", "# --- written by `creator-os gpu-setup` (AI video on RunPod Serverless) ---"]
        lines += [f"{k}={updates[k]}" for k in missing]
        changed += missing
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return changed


def _env_json(d: dict) -> str:
    """A JSON value for .env, single-quoted so python-dotenv keeps it literally."""
    return "'" + json.dumps(d, separators=(",", ":")).replace("'", "\\u0027") + "'"


def _scaled_est(measured_s: float, base: dict, other: dict) -> int:
    """Seconds for a sibling profile on the same model, scaled by pixels x frames x steps (errs high:
    attention grows faster than linearly, so smaller clips are cheaper than this says)."""
    def work(p):
        return p["width"] * p["height"] * p["frames"] * p.get("steps", 30)
    return max(10, int(round(measured_s * work(other) / work(base))))


def env_updates(plan: Plan, endpoint_id: str, measured_s: float | None, *, make_default: bool = False,
                allow_paid_calls: bool = False, daily_budget: float | None = None, monthly_budget: float | None = None,
                max_usd_per_video: float | None = None, gpu_monthly_budget: float | None = None) -> dict[str, str]:
    """The backend/.env lines that wire the endpoint into the pipeline. Every profile that runs the
    same model gets the endpoint, so "fast" and "standard" share one."""
    from .providers import video_gen as vg

    st = get_settings()
    over = {k: dict(v) for k, v in (st.video_gen_profiles or {}).items()}
    all_profiles = vg.profiles()
    for pname, p in all_profiles.items():
        if p.get("model") != plan.model:
            continue
        o = over.setdefault(pname, {})
        o.update(endpoint_id=endpoint_id, usd_per_hour=plan.usd_per_hour)
        if measured_s:
            if pname == plan.profile:
                o.update(est_gpu_s_per_clip=int(round(measured_s)), measured=True)
            else:
                o.update(est_gpu_s_per_clip=_scaled_est(measured_s, plan.prof, p))
                o.pop("measured", None)
    upd = {"CREATOR_OS_VIDEO_GEN_PROVIDER": "runpod_serverless",
           "CREATOR_OS_VIDEO_GEN_PROFILES": _env_json(over),
           "CREATOR_OS_VIDEO_GEN_SERVERLESS_IDLE_S": str(IDLE_TIMEOUT_S)}
    if plan.clip_timeout_s > st.video_gen_clip_timeout_s:
        upd["CREATOR_OS_VIDEO_GEN_CLIP_TIMEOUT_S"] = str(plan.clip_timeout_s)
    if not st.runpod_endpoint_id or make_default or plan.profile == st.video_gen_default_profile:
        upd["CREATOR_OS_RUNPOD_ENDPOINT_ID"] = endpoint_id
        upd["CREATOR_OS_VIDEO_GEN_USD_PER_HOUR"] = f"{plan.usd_per_hour:g}"
    if make_default:
        upd["CREATOR_OS_DEFAULT_VISUALS"] = "ai_video"
        upd["CREATOR_OS_VIDEO_GEN_DEFAULT_PROFILE"] = plan.profile
    if allow_paid_calls:
        upd["CREATOR_OS_ALLOW_PAID_CALLS"] = "true"
    for key, val in (("CREATOR_OS_DAILY_BUDGET_USD", daily_budget), ("CREATOR_OS_MONTHLY_BUDGET_USD", monthly_budget),
                     ("CREATOR_OS_VIDEO_GEN_MAX_USD_PER_VIDEO", max_usd_per_video),
                     ("CREATOR_OS_VIDEO_GEN_MONTHLY_BUDGET_USD", gpu_monthly_budget)):
        if val is not None:
            upd[key] = f"{val:g}"
    return upd


def pod_env_updates(plan: Plan, image: str, usd_per_hour: float, measured_s: float | None, token: str | None, *,
                    make_default: bool = False, max_clips: int | None = None, allow_paid_calls: bool = False,
                    daily_budget: float | None = None, monthly_budget: float | None = None,
                    max_usd_per_video: float | None = None, gpu_monthly_budget: float | None = None) -> dict[str, str]:
    """The backend/.env lines for a rented-pod profile: its provider, image, price and measured time.
    `token` is written only when it is new (gpu-setup made it)."""
    st = get_settings()
    over = {k: dict(v) for k, v in (st.video_gen_profiles or {}).items()}
    o = over.setdefault(plan.profile, {})
    o.update(provider="http_worker", image=image, usd_per_hour=round(usd_per_hour, 4))
    if measured_s:
        o.update(est_gpu_s_per_clip=int(round(measured_s)), measured=True)
    if max_clips is not None:
        o["max_clips"] = max(0, int(max_clips))
    upd = {"CREATOR_OS_VIDEO_GEN_PROFILES": _env_json(over)}
    if token:
        upd["CREATOR_OS_VIDEO_WORKER_TOKEN"] = token
    if plan.clip_timeout_s > st.video_gen_clip_timeout_s:
        upd["CREATOR_OS_VIDEO_GEN_CLIP_TIMEOUT_S"] = str(plan.clip_timeout_s)
    if make_default:
        upd["CREATOR_OS_DEFAULT_VISUALS"] = "ai_video"
        upd["CREATOR_OS_VIDEO_GEN_DEFAULT_PROFILE"] = plan.profile
    else:
        cur = st.video_gen_default_profile
        cur_o = over.get(cur, {})
        cur_set_up = bool(cur_o.get("provider") or cur_o.get("endpoint_id") or st.runpod_endpoint_id or st.video_gen_provider)
        if cur != plan.profile and not cur_set_up:
            upd["CREATOR_OS_VIDEO_GEN_DEFAULT_PROFILE"] = plan.profile  # the old default has nothing to run on
    if allow_paid_calls:
        upd["CREATOR_OS_ALLOW_PAID_CALLS"] = "true"
    for key, val in (("CREATOR_OS_DAILY_BUDGET_USD", daily_budget), ("CREATOR_OS_MONTHLY_BUDGET_USD", monthly_budget),
                     ("CREATOR_OS_VIDEO_GEN_MAX_USD_PER_VIDEO", max_usd_per_video),
                     ("CREATOR_OS_VIDEO_GEN_MONTHLY_BUDGET_USD", gpu_monthly_budget)):
        if val is not None:
            upd[key] = f"{val:g}"
    return upd


def budget_warnings(plan: Plan, updates: dict[str, str]) -> list[str]:
    """What would stop an AI-video run from sending clips once the setup is done."""
    st = get_settings()

    def val(key, cur):
        return updates.get(key, cur)
    w = []
    if str(val("CREATOR_OS_ALLOW_PAID_CALLS", str(st.allow_paid_calls))).lower() not in ("true", "1"):
        w.append("Paid calls are off (CREATOR_OS_ALLOW_PAID_CALLS), so AI-video runs will use motion graphics. "
                 "Run again with --allow-paid-calls when you're ready to spend.")
    for key, cur, label in (("CREATOR_OS_VIDEO_GEN_MAX_USD_PER_VIDEO", st.video_gen_max_usd_per_video, "per-video GPU cap"),
                            ("CREATOR_OS_DAILY_BUDGET_USD", st.daily_budget_usd, "daily budget"),
                            ("CREATOR_OS_VIDEO_GEN_MONTHLY_BUDGET_USD", st.video_gen_monthly_budget_usd, "monthly GPU budget"),
                            ("CREATOR_OS_MONTHLY_BUDGET_USD", st.monthly_budget_usd, "monthly budget")):
        if float(val(key, cur)) < plan.usd_6min:
            w.append(f"The {label} (${float(val(key, cur)):.2f}, {key}) is below the ${plan.usd_6min:.2f} estimate for a 6-minute "
                     "video, so later scenes of a long video will use motion graphics.")
    return w


# --------------------------------------------------------------------------- commands
def _ask(confirm: Callable[[str], str], q: str) -> bool:
    return confirm(q).strip().lower() in ("y", "yes")


def run_setup(profile: str | None = None, image: str | None = None, *, yes: bool = False, skip_test: bool = False,
              env_file: str = ".env", make_default: bool = False, allow_paid_calls: bool = False,
              daily_budget: float | None = None, monthly_budget: float | None = None, max_usd_per_video: float | None = None,
              gpu_monthly_budget: float | None = None, max_clips: int | None = None, api: RunPodAPI | None = None,
              confirm: Callable[[str], str] = input, say: Callable[[str], None] = print, http: httpx.Client | None = None,
              provider=None, poll_s: float = 10.0) -> dict:
    from .providers.video_gen import _runpod_key

    env_path = Path(env_file)
    if not env_path.exists() and Path("backend/.env").exists():
        raise SetupError("Run this from the backend folder (cd backend), where your .env file is.")
    plan = make_plan(profile)
    if plan.rented:
        return _run_pod_setup(plan, image, yes=yes, skip_test=skip_test, env_path=env_path, make_default=make_default,
                              max_clips=max_clips, allow_paid_calls=allow_paid_calls, daily_budget=daily_budget,
                              monthly_budget=monthly_budget, max_usd_per_video=max_usd_per_video,
                              gpu_monthly_budget=gpu_monthly_budget, confirm=confirm, say=say, http=http, provider=provider,
                              poll_s=poll_s)
    if max_clips is not None:
        raise SetupError("--max-ai-clips is for the budget profiles; for this one set CREATOR_OS_VIDEO_GEN_MAX_AI_CLIPS.")
    api = api or RunPodAPI(_runpod_key())
    image = image or default_image()
    say("AI video GPU setup (RunPod Serverless)\n")
    for line in plan.lines():
        say("  " + line)
    say(f"  Image:     {image}\n")
    _check_image(image, http, say)
    cost_line = "" if skip_test else f" and make one test clip (about ${plan.usd_per_clip:.2f}, plus the first start's model download)"
    if not yes and not _ask(confirm, f"Create the endpoint on your RunPod account{cost_line}? [y/N] "):
        raise SetupError("Stopped. Nothing was created on RunPod and nothing was spent.")
    dep = deploy(api, plan, image)
    say(f"Endpoint {'created' if dep['created'] else 'updated'}: {dep['endpoint_id']} (idle, costs nothing until a job arrives).")
    measured = None
    result = {"endpoint_id": dep["endpoint_id"], "profile": plan.profile, "estimate_6min_usd": round(plan.usd_6min, 2)}
    if not skip_test:
        t = test_clip(plan, dep["endpoint_id"], get_settings().data_dir, say=say, provider=provider, poll_s=poll_s)
        measured = t["gen_seconds"]
        say(f"Test clip OK: {t['path']}\n  {t['gen_seconds']} s to make, {t['start_seconds']} s to start, about ${t['usd']:.2f} "
            "(recorded in Costs).")
        plan.usd_per_clip = (measured + IDLE_TIMEOUT_S / 3) * plan.usd_per_hour / 3600
        plan.usd_6min = plan.usd_per_clip * plan.clips_6min
        say(f"  Measured: about ${plan.usd_per_clip:.2f} a clip, about ${plan.usd_6min:.2f} for a 6-minute video.")
        result.update(test=t, estimate_6min_usd=round(plan.usd_6min, 2))
    upd = env_updates(plan, dep["endpoint_id"], measured, make_default=make_default, allow_paid_calls=allow_paid_calls,
                      daily_budget=daily_budget, monthly_budget=monthly_budget, max_usd_per_video=max_usd_per_video,
                      gpu_monthly_budget=gpu_monthly_budget)
    changed = update_env(env_path, upd)
    reset_settings()
    say(f"\nWired into the pipeline ({env_path}): {', '.join(changed) or 'no changes'}.")
    for w in budget_warnings(plan, upd):
        say("  Note: " + w)
    say("\nRestart the app to pick up the changes. Then choose Visuals: AI video clips in the dashboard's Home page"
        + (" (it is now the default for new runs)." if make_default else ", or run gpu-setup with --make-default."))
    result["env_changed"] = changed
    return result


def _check_image(image: str, http: httpx.Client | None, say: Callable[[str], None]) -> None:
    ok = image_pullable(image, http)
    if ok is False:
        raise SetupError(f"RunPod can't pull {image}: it doesn't exist yet or it's private. Build it with the "
                         "'GPU worker image' GitHub Action (Actions tab > Run workflow), then on GitHub open the package "
                         "(your profile > Packages > ai-creator-os-gpu-worker > Package settings) and set it to Public. "
                         "Then run this again.")
    if ok is None:
        say("  (Couldn't check the image from here; RunPod will report it if it can't pull it.)\n")


def _run_pod_setup(plan: Plan, image: str | None, *, yes: bool, skip_test: bool, env_path: Path, make_default: bool,
                   max_clips: int | None, allow_paid_calls: bool, daily_budget: float | None, monthly_budget: float | None,
                   max_usd_per_video: float | None, gpu_monthly_budget: float | None, confirm: Callable[[str], str],
                   say: Callable[[str], None], http: httpx.Client | None, provider, poll_s: float) -> dict:
    """Budget profiles: no endpoint to create. Check the image, make a worker token, rent one pod for
    a test clip (then delete it) and write the profile into .env."""
    from .providers.video_gen import _runpod_key, _worker_token

    if not _runpod_key():
        RunPodAPI("")  # raises the "No RunPod API key" message
    if max_clips is not None:
        plan.prof = {**plan.prof, "max_clips": max(0, int(max_clips))}
    image = image or plan.prof.get("image") or default_image()
    say("AI video GPU setup (budget: an hourly GPU rented per run)\n")
    for line in plan.lines():
        say("  " + line)
    say(f"  Image:     {image}\n")
    _check_image(image, http, say)
    token = _worker_token()
    new_token = None
    if not token:
        token = new_token = secrets.token_urlsafe(32)
    test_usd = (plan.boot_s + float(plan.prof["est_gpu_s_per_clip"]) + 120) * plan.usd_per_hour / 3600
    if not skip_test:
        q = (f"Rent one GPU machine now for a test clip (about ${test_usd:.2f}, {inr(test_usd)}: starting it, downloading the "
             "model and one clip), then delete it? [y/N] ")
        if not yes and not _ask(confirm, q):
            raise SetupError("Stopped. Nothing was rented and nothing was spent.")
    measured, rate, result = None, plan.usd_per_hour, {"profile": plan.profile, "estimate_6min_usd": round(plan.usd_6min, 2)}
    if not skip_test:
        t = test_pod_clip(plan, image, token, get_settings().data_dir, say=say, provider=provider, poll_s=poll_s)
        measured, rate = t["gen_seconds"], t["usd_per_hour"]
        plan.usd_per_hour, plan.boot_s = rate, max(300.0, float(t["boot_seconds"]))
        plan.usd_per_clip = measured * rate / 3600
        plan.usd_6min = plan.usd_per_clip * plan.clips_6min + plan.boot_s * rate / 3600
        say(f"Test clip OK: {t['path']}\n  {t['gen_seconds']} s to make after {t['boot_seconds'] / 60:.0f} minutes to start; the "
            f"machine was deleted. It cost about ${t['usd']:.2f} ({inr(t['usd'])}), recorded in Costs.")
        say(f"  Measured: about ${plan.usd_6min:.2f} ({inr(plan.usd_6min)}) for a 6-minute video with {plan.clips_6min} AI clips.")
        result.update(test=t, estimate_6min_usd=round(plan.usd_6min, 2))
    upd = pod_env_updates(plan, image, rate, measured, new_token, make_default=make_default, max_clips=max_clips,
                          allow_paid_calls=allow_paid_calls, daily_budget=daily_budget, monthly_budget=monthly_budget,
                          max_usd_per_video=max_usd_per_video, gpu_monthly_budget=gpu_monthly_budget)
    changed = update_env(env_path, upd)
    reset_settings()
    say(f"\nWired into the pipeline ({env_path}): {', '.join(changed) or 'no changes'}.")
    for w in budget_warnings(plan, upd):
        say("  Note: " + w)
    say("\nRestart the app to pick up the changes. Then choose Visuals: AI video clips in the dashboard's Home page"
        + (" (it is now the default for new runs)." if make_default else ", or run gpu-setup with --make-default."))
    result["env_changed"] = changed
    return result


def status(api: RunPodAPI | None = None, say: Callable[[str], None] = print) -> list[dict]:
    from .providers import video_gen as vg
    from .providers.video_gen import _runpod_key

    api = api or RunPodAPI(_runpod_key())
    mine = [e for e in api.endpoints() if str(e.get("name", "")).startswith(NAME_PREFIX)]
    used = {p.get("endpoint_id") or get_settings().runpod_endpoint_id: n for n, p in vg.profiles().items()}
    pods = [p for p in api.pods() if str(p.get("name", "")).startswith(NAME_PREFIX)]
    for p in pods:
        say(f"GPU machine {p.get('name')}  {p.get('id')}  {p.get('desiredStatus')}  ${float(p.get('costPerHr') or 0):.2f}/hour"
            "  (a run rented it; the app deletes it when the run's clips are done)")
    rented = [n for n, p in vg.profiles().items() if p.get("machine") == "pod" and p.get("provider")]
    if rented:
        say(f"Budget profiles set up (rent a machine per run, nothing kept between runs): {', '.join(rented)}")
    if not mine:
        say("No AI Creator OS endpoints on this RunPod account" + (" (the budget profiles don't need one)." if rented else
                                                                     ". Run gpu-setup to set up AI video."))
    for e in mine:
        d = api.endpoint(e["id"])
        workers = d.get("workers") or []
        say(f"{e['name']}  {e['id']}  GPUs {', '.join(d.get('gpuTypeIds') or [])}  workers now {len(workers)} "
            f"(max {d.get('workersMax')})  idle {d.get('idleTimeout')} s"
            + (f"  used by profile {used[e['id']]}" if e["id"] in used else "  not used by any profile"))
    return mine


def teardown(profile: str | None = None, *, yes: bool = False, env_file: str = ".env", api: RunPodAPI | None = None,
             confirm: Callable[[str], str] = input, say: Callable[[str], None] = print) -> list[str]:
    """Delete the profile's endpoint and template. Runs then use motion graphics until gpu-setup runs again."""
    from .providers.video_gen import _runpod_key

    plan = make_plan(profile)
    api = api or RunPodAPI(_runpod_key())
    if plan.rented:
        return _teardown_pods(plan, api, yes=yes, env_file=env_file, confirm=confirm, say=say)
    eps = [e for e in api.endpoints() if str(e.get("name", "")).startswith(plan.name)]
    tpls = [t for t in api.templates() if t.get("name") == plan.name]
    if not eps and not tpls:
        say(f"Nothing to delete: no endpoint named {plan.name}.")
        return []
    if not yes and not _ask(confirm, f"Delete {plan.name} ({', '.join(e['id'] for e in eps) or 'template only'}) from RunPod? [y/N] "):
        raise SetupError("Stopped. Nothing was deleted.")
    for e in eps:
        api.update_endpoint(e["id"], {"workersMin": 0, "workersMax": 0})  # RunPod deletes an endpoint only with no workers
        api.delete_endpoint(e["id"])
    for t in tpls:
        api.delete_template(t["id"])
    gone = [e["id"] for e in eps]
    st = get_settings()
    over = {k: dict(v) for k, v in (st.video_gen_profiles or {}).items()}
    for o in over.values():
        if o.get("endpoint_id") in gone:
            o.pop("endpoint_id")
    upd = {"CREATOR_OS_VIDEO_GEN_PROFILES": _env_json(over)}
    if st.runpod_endpoint_id in gone:
        upd["CREATOR_OS_RUNPOD_ENDPOINT_ID"] = ""
    update_env(Path(env_file), upd)
    reset_settings()
    say(f"Deleted {plan.name}. AI-video runs on this model use motion graphics until you run gpu-setup again.")
    return gone


def _teardown_pods(plan: Plan, api: RunPodAPI, *, yes: bool, env_file: str, confirm: Callable[[str], str],
                   say: Callable[[str], None]) -> list[str]:
    """A budget profile: delete any machine it still has (normally none) and unwire it from .env."""
    pods = [p for p in api.pods() if p.get("name") == plan.name]
    st = get_settings()
    over = {k: dict(v) for k, v in (st.video_gen_profiles or {}).items()}
    wired = bool(over.get(plan.profile, {}).get("provider"))
    if not pods and not wired:
        say(f"Nothing to remove: profile {plan.profile} isn't set up and has no GPU machine.")
        return []
    what = f"{len(pods)} GPU machine(s) and the profile's setup" if pods else "the profile's setup"
    if not yes and not _ask(confirm, f"Delete {what} for {plan.profile}? [y/N] "):
        raise SetupError("Stopped. Nothing was deleted.")
    for p in pods:
        api.delete_pod(p["id"])
    o = over.get(plan.profile, {})
    for k in ("provider", "image", "usd_per_hour", "measured"):
        o.pop(k, None)
    update_env(Path(env_file), {"CREATOR_OS_VIDEO_GEN_PROFILES": _env_json(over)})
    reset_settings()
    say(f"Removed {plan.profile}{' and deleted ' + ', '.join(p['id'] for p in pods) if pods else ''}. Runs on it use motion "
        "graphics until you run gpu-setup again.")
    return [p["id"] for p in pods]
