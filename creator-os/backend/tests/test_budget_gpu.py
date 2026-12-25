"""The budget AI-video option: an hourly 24 GB pod the app rents for a run and deletes when its clips
are done, and the limit on how many clips get AI footage. RunPod and the worker are faked; no test
rents anything."""
import json
from datetime import timedelta

import httpx
import pytest

from creator_os import costs, gpu_setup
from creator_os.agents import ai_video
from creator_os.config import reset_settings
from creator_os.db import CostEntry, Run, session, utcnow
from creator_os.providers import video_gen as vg

from test_ai_video import _drive, _mixed_inputs, _mock, _run_row


def _use(monkeypatch, **env):
    for k, v in env.items():
        monkeypatch.setenv(f"CREATOR_OS_{k.upper()}", str(v))
    reset_settings()


class FakeCloud:
    """rest.runpod.io/v1 pods plus the worker behind RunPod's proxy (<pod>-8000.proxy.runpod.net)."""

    def __init__(self, cost=0.34):
        self.pods, self.calls, self.ready, self.jobs, self.cost, self.made = {}, [], False, {}, cost, 0

    def handler(self, req: httpx.Request) -> httpx.Response:
        host, path = req.url.host, req.url.path
        body = json.loads(req.content) if req.content else None
        self.calls.append((req.method, host, path, body))
        if host == "rest.runpod.io":
            assert req.headers["authorization"] == "Bearer rp-key"
            parts = path.removeprefix("/v1").strip("/").split("/")
            if req.method == "POST" and parts == ["pods"]:
                self.made += 1
                pid = f"pod{self.made}"
                self.pods[pid] = {**body, "id": pid, "desiredStatus": "RUNNING", "costPerHr": self.cost,
                                  "machine": {"gpuTypeId": body["gpuTypeIds"][0]}}
                return httpx.Response(201, json=self.pods[pid])
            if req.method == "GET" and parts == ["pods"]:
                return httpx.Response(200, json=list(self.pods.values()))
            pod = self.pods.get(parts[1])
            if req.method == "GET":
                return httpx.Response(200, json=pod) if pod else httpx.Response(404)
            if req.method == "DELETE":
                self.pods.pop(parts[1], None)
                return httpx.Response(204)
            return httpx.Response(405)
        assert host.endswith("-8000.proxy.runpod.net")
        if host.split("-8000")[0] not in self.pods:
            return httpx.Response(404)
        if path == "/health":
            return httpx.Response(200 if self.ready else 503, json={"ok": self.ready})
        assert req.headers["authorization"] == "Bearer wt"
        if path == "/jobs":
            jid = f"j{len(self.jobs) + 1}"
            self.jobs[jid] = body["input"]
            return httpx.Response(200, json={"id": jid})
        if path.endswith("/video"):
            return httpx.Response(200, content=b"mp4")
        return httpx.Response(200, json={"status": "completed", "gpu_seconds": 50, "output": {}})

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def _budget(monkeypatch, **env):
    _use(monkeypatch, runpod_api_key="rp-key", video_worker_token="wt", video_gen_worker_image="ghcr.io/me/w:latest", **env)


# ----------------------------------------------------------------------------- the profile and its estimate
def test_budget_is_the_default_profile_and_prices_in_rupees(monkeypatch):
    monkeypatch.delenv("CREATOR_OS_VIDEO_GEN_DEFAULT_PROFILE", raising=False)
    reset_settings()
    name, p = vg.get_profile(None)
    assert name == "budget" and p["machine"] == "pod" and p["cloud_type"] == "COMMUNITY"
    assert p["gpu_types"][0] == "NVIDIA GeForce RTX 4090" and p["max_clips"] == 15 and p["gpu_usd_per_hour"] == 0.34
    assert vg.profiles()["budget_wan"]["pod_env"] == {"CPU_OFFLOAD": "1"}
    plan = gpu_setup.make_plan("budget")
    assert plan.rented and plan.clips_6min == 15 and plan.boot_s == 900
    assert plan.usd_6min == pytest.approx((15 * 60 + 900) * 0.34 / 3600)  # about $0.17
    text = "\n".join(plan.lines())
    assert "Community Cloud" in text and "Rs" in text and "deleted when its clips are done" in text
    assert gpu_setup.inr(0.17) == "about Rs 16" and gpu_setup.inr(0.05) == "about Rs 4.7"
    est = costs.estimate_ai_video_cost(15, "budget")  # before any setup: still priced, boot time included
    assert est["gpu_usd"] == pytest.approx(0.17, abs=0.01) and est["wall_clock_minutes"] == 30
    assert "start and download the model" in " ".join(est["assumptions"])


def test_clip_limit_keeps_key_scenes_first(monkeypatch, tmp_path):
    _mock(monkeypatch)
    clips = ai_video.plan_clips(ai_video.AIVideoIn(**_mixed_inputs(tmp_path)))
    assert ai_video.choose_within_budget(clips, 0.0, 0.0, limit=4) == ["p0#0", "p4#0", "p2#0", "p7#0"]
    assert len(ai_video.choose_within_budget(clips, 0.1, 100, limit=0)) == 13  # 0 = no limit
    assert ai_video.choose_within_budget(clips, 0.1, 0.25, limit=4) == ["p0#0", "p4#0"]  # the budget is still a limit
    _, budget = vg.get_profile("budget")
    assert ai_video.clip_limit(budget) == 15 and ai_video.clip_limit(budget, 6) == 6 and ai_video.clip_limit(budget, 0) == 0
    _, fast = vg.get_profile("fast")
    assert ai_video.clip_limit(fast) == 0
    _mock(monkeypatch, video_gen_max_ai_clips=9)
    _, fast = vg.get_profile("fast")
    assert ai_video.clip_limit(fast) == 9 and ai_video.rough_clip_count(900, 2, "fast") == 9
    assert ai_video.rough_clip_count(900, 2, "fast", limited=False) > 9


def test_run_limit_turns_the_rest_into_motion_graphics(monkeypatch, tmp_path):
    _mock(monkeypatch)
    rid = _run_row()
    summary = _drive(rid, {**_mixed_inputs(tmp_path), "max_clips": 4})
    assert summary["planned"] == summary["used"] == 4 and summary["total"] == 13
    assert any(n.startswith("Key scenes only: 4 of 13") for n in summary["notes"])
    assert {f["clip"] for f in summary["fallbacks"]} == {k for k in ai_video.plan_clips(ai_video.AIVideoIn(**_mixed_inputs(tmp_path)))
                                                          if k not in ("p0#0", "p4#0", "p2#0", "p7#0")}


# ----------------------------------------------------------------------------- the rented machine
def test_rented_pod_is_created_used_and_deleted_when_the_clips_are_done(monkeypatch):
    _budget(monkeypatch)
    cloud = FakeCloud()
    _, prof = vg.get_profile("budget")
    prov = vg.HTTPWorker(client=cloud.client(), profile=prof, profile_name="budget")
    assert prov.configured() == (True, "") and prov.billing == "uptime" and prov.hourly
    assert "No GPU machine is rented" in prov.health()["detail"]  # checks the key, rents nothing
    assert not cloud.pods
    with pytest.raises(vg.ComputeUnavailable, match="Rented a GPU machine"):
        prov.ensure_started()
    body = cloud.pods["pod1"]
    assert body["cloudType"] == "COMMUNITY" and body["gpuTypeIds"][0] == "NVIDIA GeForce RTX 4090" and body["gpuTypePriority"] == "custom"
    assert body["ports"] == ["8000/http"] and body["volumeInGb"] == 0 and body["imageName"] == "ghcr.io/me/w:latest"
    env = body["env"]
    assert env["MODE"] == "http" and env["WORKER_TOKEN"] == "wt" and env["ALLOWED_MODELS"] == "Lightricks/LTX-Video"
    assert int(env["IDLE_SHUTDOWN_MINUTES"]) >= 5 and int(env["MAX_UPTIME_MINUTES"]) >= 60
    assert "rp-key" not in json.dumps(body)  # the account key never goes into the pod
    v = vg.machine_session()
    assert v["pod"] == "pod1" and v["on_demand"] and v["profile"] == "budget" and v["usd_per_hour"] == 0.34
    again = vg.HTTPWorker(client=cloud.client(), profile=prof, profile_name="budget")  # the next pass: still booting
    assert again.pod_id == "pod1" and again.url == "https://pod1-8000.proxy.runpod.net"
    with pytest.raises(vg.ComputeUnavailable, match="starting"):
        again.ensure_started()
    cloud.ready = True
    again.ensure_started()  # up: no second pod
    assert list(cloud.pods) == ["pod1"]
    with pytest.raises(vg.ComputeUnavailable, match="busy with the 'budget' profile"):
        vg.HTTPWorker(client=cloud.client(), profile=vg.get_profile("budget_wan")[1], profile_name="budget_wan").ensure_started()
    # the run's clips are done: the poller deletes the pod at once, even while the run is still rendering
    vg.touch_active()
    monkeypatch.setattr(vg, "machine_provider", lambda: vg.HTTPWorker(client=cloud.client(), profile=prof, profile_name="budget"))
    assert not vg.stop_if_idle(busy=True, clips_busy=False)  # no stop requested yet, and the idle window hasn't passed
    vg.request_stop_when_done()
    assert not vg.stop_if_idle(busy=True, clips_busy=True)  # another run still has clips on it
    assert vg.stop_if_idle(busy=True, clips_busy=False)
    assert not cloud.pods and ("DELETE", "rest.runpod.io", "/v1/pods/pod1", None) in cloud.calls
    assert not vg.machine_session().get("charged_until")
    with session() as s:
        e = s.query(CostEntry).filter(CostEntry.provider == "gpu:http_worker").all()
    assert e and all(x.units["pod"] == "pod1" for x in e)


def test_a_pod_that_deleted_itself_is_replaced(monkeypatch):
    _budget(monkeypatch)
    cloud = FakeCloud()
    _, prof = vg.get_profile("budget")
    with pytest.raises(vg.ComputeUnavailable):
        vg.HTTPWorker(client=cloud.client(), profile=prof, profile_name="budget").ensure_started()
    cloud.pods.clear()  # its own idle timer deleted it (or someone did by hand)
    with pytest.raises(vg.ComputeUnavailable, match="Rented a GPU machine"):
        vg.HTTPWorker(client=cloud.client(), profile=prof, profile_name="budget").ensure_started()
    assert list(cloud.pods) == ["pod2"] and vg.machine_session()["pod"] == "pod2"


def test_no_gpu_free_waits_and_unset_profile_explains(monkeypatch):
    _budget(monkeypatch)

    def full(req):
        return httpx.Response(500, text="There are no longer any instances available with the requested specifications")
    _, prof = vg.get_profile("budget")
    with pytest.raises(vg.ComputeUnavailable, match="couldn't rent a Community Cloud GPU"):
        vg.HTTPWorker(client=httpx.Client(transport=httpx.MockTransport(full)), profile=prof, profile_name="budget").ensure_started()
    assert not vg.machine_session().get("charged_until")
    _use(monkeypatch, video_gen_worker_image="", video_worker_token="")
    ok, why = vg.HTTPWorker(profile=prof, profile_name="budget").configured()
    assert not ok and "gpu-setup --profile budget" in why


def test_profile_provider_and_mock_trial(monkeypatch):
    _budget(monkeypatch, video_gen_profiles=json.dumps({"budget": {"provider": "http_worker"},
                                                         "standard": {"provider": "runpod_serverless", "endpoint_id": "ep1"}}))
    assert isinstance(vg.get_provider(profile="budget"), vg.HTTPWorker) and vg.get_provider(profile="budget").on_demand
    assert vg.get_provider(profile="standard").endpoint == "ep1"
    assert vg.provider_name("budget") == "http_worker" and vg.provider_name("standard") == "runpod_serverless"
    _use(monkeypatch, video_gen_provider="mock")
    assert vg.provider_name("budget") == "mock"  # the free trial mode wins over every profile


# ----------------------------------------------------------------------------- gpu-setup
def _ghcr():
    return httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"token": "t"}) if r.url.path == "/token" else httpx.Response(200)))


def test_gpu_setup_budget_rents_one_pod_for_the_test_clip_and_deletes_it(monkeypatch, tmp_path):
    _use(monkeypatch, runpod_api_key="rp-key", video_worker_token="")
    cloud = FakeCloud(cost=0.31)
    env = tmp_path / ".env"
    env.write_text("CREATOR_OS_LLM_CHAIN=offline\n")
    made = {}

    real = vg.HTTPWorker

    def provider_for(token):
        made["token"] = token
        return real(client=cloud.client(), profile={**vg.get_profile("budget")[1], "image": "ghcr.io/me/w:latest"},
                    profile_name="budget", token="wt")

    monkeypatch.setattr(vg, "HTTPWorker", lambda profile=None, profile_name="", token=None, client=None: provider_for(token))
    monkeypatch.setattr(vg, "_check_video", lambda p: None)
    states = iter([False, False, True])
    monkeypatch.setattr(gpu_setup.time, "sleep", lambda s: setattr(cloud, "ready", next(states, True)))
    out = []
    res = gpu_setup.run_setup("budget", "ghcr.io/me/w:latest", env_file=str(env), confirm=lambda q: "y", say=out.append,
                              http=_ghcr(), poll_s=0, max_clips=12)
    assert not cloud.pods and any(c[0] == "DELETE" for c in cloud.calls)  # the test machine is gone
    assert res["test"]["usd_per_hour"] == 0.31 and res["test"]["gen_seconds"] == 50
    assert len(made["token"]) > 30  # a new worker token was made
    text = env.read_text()
    assert "CREATOR_OS_LLM_CHAIN=offline" in text and f"CREATOR_OS_VIDEO_WORKER_TOKEN={made['token']}" in text
    prof = json.loads(text.split("CREATOR_OS_VIDEO_GEN_PROFILES=")[1].splitlines()[0].strip("'"))["budget"]
    assert prof == {"provider": "http_worker", "image": "ghcr.io/me/w:latest", "usd_per_hour": 0.31, "est_gpu_s_per_clip": 50,
                    "measured": True, "max_clips": 12}
    assert "CREATOR_OS_VIDEO_GEN_PROVIDER" not in text and "CREATOR_OS_RUNPOD_ENDPOINT_ID" not in text
    assert "CREATOR_OS_VIDEO_GEN_DEFAULT_PROFILE=budget" in text  # the old default (standard) had no endpoint
    assert any("Rs" in line for line in out)
    with session() as s:
        assert s.query(CostEntry).filter(CostEntry.provider == "gpu:http_worker").count() >= 1


def test_gpu_setup_budget_declined_rents_nothing(monkeypatch, tmp_path):
    _use(monkeypatch, runpod_api_key="rp-key")
    env = tmp_path / ".env"
    with pytest.raises(gpu_setup.SetupError, match="Nothing was rented"):
        gpu_setup.run_setup("budget", "ghcr.io/me/w:latest", env_file=str(env), confirm=lambda q: "n", say=lambda s: None,
                            http=_ghcr())
    assert not env.exists() and not vg.machine_session().get("charged_until")


def test_gpu_setup_budget_deletes_the_pod_when_the_clip_fails(monkeypatch, tmp_path):
    _use(monkeypatch, runpod_api_key="rp-key", video_worker_token="wt")
    cloud = FakeCloud()
    cloud.ready = True
    plan = gpu_setup.make_plan("budget")
    prov = vg.HTTPWorker(client=cloud.client(), profile={**plan.prof, "image": "i"}, profile_name="budget", token="wt")
    monkeypatch.setattr(prov, "status", lambda jid: vg.JobStatus("failed", error="CUDA out of memory"))
    monkeypatch.setattr(gpu_setup.time, "sleep", lambda s: None)
    with pytest.raises(gpu_setup.SetupError, match="out of memory"):
        gpu_setup.test_pod_clip(plan, "i", "wt", tmp_path, say=lambda s: None, provider=prov, poll_s=0)
    assert not cloud.pods and not vg.machine_session().get("charged_until")


def test_gpu_teardown_budget_unwires_and_deletes_leftover_pods(monkeypatch, tmp_path):
    _use(monkeypatch, runpod_api_key="rp-key", video_gen_profiles=json.dumps({"budget": {"provider": "http_worker", "image": "i",
                                                                                        "usd_per_hour": 0.34, "max_clips": 10}}))
    fake = FakeCloud()
    fake.pods["podx"] = {"id": "podx", "name": "creator-os-budget", "desiredStatus": "RUNNING"}
    api = gpu_setup.RunPodAPI("rp-key", fake.client())
    env = tmp_path / ".env"
    env.write_text("X=1\n")
    gone = gpu_setup.teardown("budget", yes=True, env_file=str(env), api=api, say=lambda s: None)
    assert gone == ["podx"] and not fake.pods
    prof = json.loads(env.read_text().split("CREATOR_OS_VIDEO_GEN_PROFILES=")[1].splitlines()[0].strip("'"))
    assert prof == {"budget": {"max_clips": 10}}


# ----------------------------------------------------------------------------- API and MCP
def test_api_takes_a_clip_limit(monkeypatch):
    from fastapi.testclient import TestClient

    from creator_os.api.main import app

    _use(monkeypatch, video_gen_provider="mock")
    H = {"authorization": "Bearer test-token"}
    c = TestClient(app)
    r = c.post("/api/runs", json={"topic_slug": "tacoma-narrows-flutter", "visuals": "ai_video", "video_profile": "fast",
                                  "max_ai_clips": 5}, headers=H).json()
    assert r["estimate"]["ai_video"]["clips"] == 5 and r["estimate"]["ai_video"]["clips_without_limit"] > 5
    with session() as s:
        assert s.get(Run, r["run_id"]).params["max_ai_clips"] == 5
    assert c.post("/api/runs", json={"visuals": "ai_video", "max_ai_clips": -2}, headers=H).status_code == 400
    d = c.get("/api/video-gen", headers=H).json()
    assert d["profiles"]["budget"]["machine"] == "pod" and d["profiles"]["budget"]["max_clips"] == 15


def test_mcp_passes_the_clip_limit(monkeypatch):
    from creator_os import mcp_server

    sent = []

    def fake_call(method, path, json=None, **kw):
        if path == "/api/video-gen":
            return {"configured": True, "paid_calls_enabled": True, "provider": "http_worker", "default_visuals": "motion_graphics",
                    "default_profile": "budget", "profiles": {"budget": {"max_clips": 15}, "fast": {"max_clips": 0}}}
        if path == "/api/llm/providers":
            return {"providers": [], "active": {"web_search": True}}
        if path == "/api/runs":
            sent.append(json)
            return {"run_id": "r1"}
        raise AssertionError(path)
    monkeypatch.setattr(mcp_server, "_call", fake_call)
    monkeypatch.setattr(mcp_server, "_wait", lambda rid, w: {"status": "queued", "id": rid})
    monkeypatch.setattr(mcp_server, "_summary", lambda run: {"run_id": run["id"]})
    out = mcp_server.start_video(topic_slug="x", visuals="ai_video", wait_seconds=0)
    assert "max_ai_clips" not in sent[-1] and any("Up to 15 clips" in w for w in out["warnings"])
    mcp_server.start_video(topic_slug="x", visuals="ai_video", video_profile="fast", max_ai_clips=8, wait_seconds=0)
    assert sent[-1]["max_ai_clips"] == 8 and sent[-1]["video_profile"] == "fast"


def test_machine_session_is_charged_at_the_rented_price(monkeypatch):
    clock = {"t": utcnow()}
    monkeypatch.setattr(vg, "utcnow", lambda: clock["t"])
    vg.open_machine_session(None, restart=True, pod="p", usd_per_hour=0.36, on_demand=True, profile="budget")
    clock["t"] += timedelta(hours=1)
    secs, usd = vg.accrue_machine_time("r")
    assert secs == pytest.approx(3600) and usd == pytest.approx(0.36)
    vg.close_machine_session()
