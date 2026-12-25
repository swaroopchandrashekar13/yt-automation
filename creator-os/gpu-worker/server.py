"""HTTP mode for an hourly GPU machine (for example a RunPod Pod). UNTESTED ON A GPU.

Endpoints (all need `Authorization: Bearer $WORKER_TOKEN`, except /health):
  GET  /health                -> {"ok": true, "gpu": ..., "queued": n}; 503 while PRELOAD_MODELS are still loading
  POST /jobs {"input": spec}  -> {"id": ...}
  GET  /jobs/{id}             -> {"status": queued|running|completed|failed|cancelled, "gpu_seconds", "error"}
  GET  /jobs/{id}/video       -> the mp4
  POST /jobs/{id}/cancel      -> cancels a job that has not started (a running clip finishes)

Run it behind HTTPS (RunPod's proxy URL is https). Jobs live in memory; finished clips are
kept for JOB_TTL_S seconds (default 1800), like RunPod Serverless.

Safety net for a pod the app rents (`machine: pod` profiles): with IDLE_SHUTDOWN_MINUTES set, the
worker deletes its own pod after that long without a job, and with MAX_UPTIME_MINUTES after that
long in all, using the pod-scoped key RunPod puts in every pod (RUNPOD_API_KEY, RUNPOD_POD_ID). The
app deletes the pod itself as soon as a run's clips are done; this only matters if the app went
away. If RunPod refuses the call, the worker logs it and the pod keeps running (and billing), so
check RunPod > Pods if the app stopped unexpectedly."""
from __future__ import annotations

import base64
import hmac
import os
import queue
import threading
import time
import uuid

import torch
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse, Response

from generate import BadInput, generate, preload

TOKEN = os.environ.get("WORKER_TOKEN", "")
TTL = int(os.environ.get("JOB_TTL_S", "1800"))
if not TOKEN:
    raise SystemExit("Set WORKER_TOKEN (a long random string; the same value goes in the app's GPU worker token).")

app = FastAPI()
jobs: dict[str, dict] = {}
q: "queue.Queue[str]" = queue.Queue()


def _auth(authorization: str | None):
    if not authorization or not hmac.compare_digest(authorization, f"Bearer {TOKEN}"):
        raise HTTPException(401, "bad token")


def _job(jid: str) -> dict:
    j = jobs.get(jid)
    if not j:
        raise HTTPException(404, "no such job")
    return j


def _runner():
    while True:
        jid = q.get()
        j = jobs.get(jid)
        if not j or j["status"] != "queued":
            continue
        j["status"], t0 = "running", time.time()
        try:
            out = generate(j.pop("input"))
            j.update(status="completed", video=base64.b64decode(out["video_b64"]))
        except BadInput as e:
            j.update(status="failed", error=f"bad input: {e}")
        except Exception as e:  # noqa: BLE001
            j.update(status="failed", error=f"{type(e).__name__}: {str(e)[:300]}")
        j.update(gpu_seconds=round(time.time() - t0, 1), done_at=time.time())
        for k in [k for k, v in jobs.items() if v.get("done_at", 1e18) < time.time() - TTL]:
            jobs.pop(k, None)


threading.Thread(target=_runner, daemon=True).start()

_ready = threading.Event()
_load_error = ""
_last_job = time.time()
_started = time.time()


def _preload():
    global _load_error
    try:
        if os.environ.get("PRELOAD_MODELS"):
            preload(os.environ["PRELOAD_MODELS"])
    except Exception as e:  # noqa: BLE001 - jobs load the model themselves and report the error
        _load_error = f"{type(e).__name__}: {str(e)[:300]}"
    _ready.set()


def _delete_self(why: str) -> None:
    """Delete this pod with RunPod's pod-scoped key. Best effort."""
    import json
    import urllib.request

    pod, key = os.environ.get("RUNPOD_POD_ID", ""), os.environ.get("RUNPOD_API_KEY", "")
    print(f"[worker] {why}; deleting pod {pod or '(unknown)'}", flush=True)
    if not pod or not key:
        print("[worker] RUNPOD_POD_ID or RUNPOD_API_KEY is not set; can't delete the pod", flush=True)
        return
    req = urllib.request.Request(f"https://rest.runpod.io/v1/pods/{pod}", method="DELETE", headers={"authorization": f"Bearer {key}"})
    try:
        urllib.request.urlopen(req, timeout=30)
    except Exception as e:  # noqa: BLE001
        print(f"[worker] pod delete failed: {json.dumps(str(e))[:300]}", flush=True)


def _watchdog():
    idle = float(os.environ.get("IDLE_SHUTDOWN_MINUTES") or 0) * 60
    most = float(os.environ.get("MAX_UPTIME_MINUTES") or 0) * 60
    if not idle and not most:
        return
    while True:
        time.sleep(30)
        busy = any(j["status"] in ("queued", "running") for j in list(jobs.values()))
        now = time.time()
        if busy:
            globals()["_last_job"] = now
        if most and now - _started > most:
            _delete_self(f"up for over {most / 60:.0f} minutes")
            time.sleep(600)
        elif idle and _ready.is_set() and not busy and now - _last_job > idle:
            _delete_self(f"no job for {idle / 60:.0f} minutes")
            time.sleep(600)


threading.Thread(target=_preload, daemon=True).start()
threading.Thread(target=_watchdog, daemon=True).start()


@app.get("/health")
def health():
    body = {"ok": torch.cuda.is_available() and _ready.is_set(), "loading": not _ready.is_set(), "load_error": _load_error,
            "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None, "queued": q.qsize()}
    return body if body["ok"] else JSONResponse(body, status_code=503)


@app.post("/jobs")
def submit(body: dict, authorization: str | None = Header(None)):
    _auth(authorization)
    global _last_job
    _last_job = time.time()
    jid = uuid.uuid4().hex
    jobs[jid] = {"status": "queued", "input": body.get("input") or {}, "gpu_seconds": 0}
    q.put(jid)
    return {"id": jid}


@app.get("/jobs/{jid}")
def status(jid: str, authorization: str | None = Header(None)):
    _auth(authorization)
    j = _job(jid)
    return {"status": j["status"], "gpu_seconds": j.get("gpu_seconds", 0), "error": j.get("error", "")}


@app.get("/jobs/{jid}/video")
def video(jid: str, authorization: str | None = Header(None)):
    _auth(authorization)
    j = _job(jid)
    if j["status"] != "completed":
        raise HTTPException(409, "not finished")
    return Response(j["video"], media_type="video/mp4")


@app.post("/jobs/{jid}/cancel")
def cancel(jid: str, authorization: str | None = Header(None)):
    _auth(authorization)
    j = _job(jid)
    if j["status"] == "queued":
        j.update(status="cancelled", done_at=time.time())
    return {"status": j["status"]}
