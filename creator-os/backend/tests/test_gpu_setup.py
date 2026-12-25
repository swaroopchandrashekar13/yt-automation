"""`creator-os gpu-setup`: RunPod REST calls (faked), the .env it writes, the test clip, and the
CREATOR_OS_DEFAULT_VISUALS setting. No test reaches RunPod or GHCR."""
import json

import httpx
import pytest

from creator_os import gpu_setup
from creator_os.config import apply_default_visuals, get_settings, reset_settings
from creator_os.db import CostEntry, Run, session
from creator_os.providers import video_gen as vg


def _use(monkeypatch, **env):
    for k, v in env.items():
        monkeypatch.setenv(f"CREATOR_OS_{k.upper()}", str(v))
    reset_settings()


class FakeRunPod:
    """In-memory stand-in for rest.runpod.io/v1."""

    def __init__(self):
        self.templates, self.endpoints, self.calls = {}, {}, []

    def handler(self, req: httpx.Request) -> httpx.Response:
        assert req.headers["authorization"] == "Bearer rp-key"
        path = req.url.path.removeprefix("/v1")
        body = json.loads(req.content) if req.content else None
        self.calls.append((req.method, path, body))
        parts = path.strip("/").split("/")
        coll = {"templates": self.templates, "endpoints": self.endpoints}[parts[0]]
        if req.method == "GET" and len(parts) == 1:
            return httpx.Response(200, json=list(coll.values()))
        if req.method == "GET":
            return httpx.Response(200, json={**coll[parts[1]], "workers": []})
        if req.method == "POST":
            obj = {**body, "id": f"{parts[0][:2]}{len(coll) + 1}"}
            if parts[0] == "endpoints":
                obj["name"] = body["name"] + " -fb"  # RunPod's FlashBoot suffix
            coll[obj["id"]] = obj
            return httpx.Response(200, json=obj)
        if req.method == "PATCH":
            coll[parts[1]].update(body)
            return httpx.Response(200, json=coll[parts[1]])
        if req.method == "DELETE":
            coll.pop(parts[1])
            return httpx.Response(204)
        return httpx.Response(405)


def _api(fake=None):
    fake = fake or FakeRunPod()
    return fake, gpu_setup.RunPodAPI("rp-key", httpx.Client(transport=httpx.MockTransport(fake.handler)))


def test_plan_picks_gpu_with_model_and_prices_a_six_minute_video():
    p = gpu_setup.make_plan("standard")
    assert p.model == "Wan-AI/Wan2.2-TI2V-5B-Diffusers" and p.gpu_types[0] == "NVIDIA L40S" and p.usd_per_hour == 1.89
    assert p.name == "creator-os-wan2-2-ti2v-5b"
    assert 40 <= p.clips_6min <= 70 and 3 < p.usd_6min < 20
    high = gpu_setup.make_plan("high")
    assert "80GB" in high.gpu_types[0] and high.disk_gb >= 120 and high.clip_timeout_s >= 1200 * 2.5
    assert gpu_setup.make_plan("fast").name == p.name  # same model, same endpoint


def test_deploy_creates_then_updates_idempotently():
    fake, api = _api()
    plan = gpu_setup.make_plan("standard")
    first = gpu_setup.deploy(api, plan, "ghcr.io/me/ai-creator-os-gpu-worker:latest")
    assert first["created"]
    tpl = fake.templates[first["template_id"]]
    assert tpl["isServerless"] and tpl["env"]["MODE"] == "serverless" and tpl["env"]["PRELOAD_MODELS"] == plan.model
    ep = fake.endpoints[first["endpoint_id"]]
    assert ep["workersMin"] == 0 and ep["gpuTypeIds"] == plan.gpu_types and ep["idleTimeout"] == gpu_setup.IDLE_TIMEOUT_S
    again = gpu_setup.deploy(api, plan, "ghcr.io/me/ai-creator-os-gpu-worker:v2")
    assert not again["created"] and again["endpoint_id"] == first["endpoint_id"] and len(fake.endpoints) == 1
    assert fake.templates[first["template_id"]]["imageName"].endswith(":v2")


def test_bad_key_message_never_contains_the_key():
    api = gpu_setup.RunPodAPI("rp-secret", httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401))))
    with pytest.raises(gpu_setup.SetupError) as e:
        api.endpoints()
    assert "rp-secret" not in str(e.value) and "API key" in str(e.value)
    with pytest.raises(gpu_setup.SetupError, match="No RunPod API key"):
        gpu_setup.RunPodAPI("")


def test_update_env_keeps_other_lines(tmp_path):
    f = tmp_path / ".env"
    f.write_text("# my settings\nCREATOR_OS_LLM_CHAIN=claude_code\nCREATOR_OS_VIDEO_GEN_SERVERLESS_IDLE_S=5   # old\n")
    changed = gpu_setup.update_env(f, {"CREATOR_OS_VIDEO_GEN_SERVERLESS_IDLE_S": "60", "CREATOR_OS_RUNPOD_ENDPOINT_ID": "ep1"})
    text = f.read_text()
    assert "# my settings\nCREATOR_OS_LLM_CHAIN=claude_code\nCREATOR_OS_VIDEO_GEN_SERVERLESS_IDLE_S=60\n" in text
    assert text.endswith("CREATOR_OS_RUNPOD_ENDPOINT_ID=ep1\n") and set(changed) == {"CREATOR_OS_VIDEO_GEN_SERVERLESS_IDLE_S",
                                                                                     "CREATOR_OS_RUNPOD_ENDPOINT_ID"}
    assert gpu_setup.update_env(f, {"CREATOR_OS_RUNPOD_ENDPOINT_ID": "ep1"}) == []


def test_env_updates_share_endpoint_and_scale_measured_time():
    plan = gpu_setup.make_plan("standard")
    upd = gpu_setup.env_updates(plan, "ep9", 330.0, make_default=True, allow_paid_calls=True, max_usd_per_video=15)
    prof = json.loads(upd["CREATOR_OS_VIDEO_GEN_PROFILES"].strip("'"))
    assert prof["standard"]["endpoint_id"] == prof["fast"]["endpoint_id"] == "ep9" and "high" not in prof
    assert prof["standard"]["est_gpu_s_per_clip"] == 330 and prof["standard"]["measured"]
    assert prof["fast"]["est_gpu_s_per_clip"] < 330 and "measured" not in prof["fast"]
    assert upd["CREATOR_OS_DEFAULT_VISUALS"] == "ai_video" and upd["CREATOR_OS_ALLOW_PAID_CALLS"] == "true"
    assert upd["CREATOR_OS_RUNPOD_ENDPOINT_ID"] == "ep9" and upd["CREATOR_OS_VIDEO_GEN_MAX_USD_PER_VIDEO"] == "15"
    high = gpu_setup.env_updates(gpu_setup.make_plan("high"), "ep10", None)
    assert "CREATOR_OS_RUNPOD_ENDPOINT_ID" not in high or not get_settings().runpod_endpoint_id  # default stays on the 5B
    assert int(high["CREATOR_OS_VIDEO_GEN_CLIP_TIMEOUT_S"]) >= 3000


def test_profile_endpoint_reaches_the_provider(monkeypatch):
    _use(monkeypatch, video_gen_provider="runpod_serverless", runpod_endpoint_id="ep-default", runpod_api_key="k",
         video_gen_profiles=json.dumps({"high": {"endpoint_id": "ep-high", "usd_per_hour": 2.99}}))
    assert vg.get_provider().endpoint == "ep-default"
    assert vg.get_provider(endpoint="ep-high").endpoint == "ep-high"
    _, high = vg.get_profile("high")
    assert vg.profile_usd_per_hour(high) == 2.99 and vg.profile_usd_per_hour(vg.get_profile("fast")[1]) == 1.34
    d = vg.describe()
    assert d["profiles"]["high"]["own_endpoint"] and not d["profiles"]["fast"]["own_endpoint"]


def test_run_setup_end_to_end_with_test_clip(monkeypatch, tmp_path):
    _use(monkeypatch, video_gen_profiles=json.dumps({"standard": {"width": 320, "height": 176, "frames": 24}}))
    env = tmp_path / ".env"
    env.write_text("CREATOR_OS_LLM_CHAIN=offline\n")
    fake, api = _api()
    ghcr = httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"token": "t"}) if r.url.path == "/token" else httpx.Response(200)))
    out = []
    res = gpu_setup.run_setup("standard", "ghcr.io/me/ai-creator-os-gpu-worker:latest", env_file=str(env), api=api,
                              confirm=lambda q: "y", say=out.append, http=ghcr, provider=vg.MockProvider(), poll_s=0)
    assert res["endpoint_id"] in fake.endpoints and res["test"]["path"].endswith(".mp4")
    text = env.read_text()
    assert "CREATOR_OS_LLM_CHAIN=offline" in text and f"CREATOR_OS_RUNPOD_ENDPOINT_ID={res['endpoint_id']}" in text
    assert "CREATOR_OS_VIDEO_GEN_PROVIDER=runpod_serverless" in text and "CREATOR_OS_DEFAULT_VISUALS" not in text
    assert any("Paid calls are off" in line for line in out)  # nothing turned on paid calls
    with session() as s:
        assert s.query(CostEntry).filter(CostEntry.provider == "gpu:runpod_serverless").count() == 1


def test_run_setup_stops_before_anything_when_declined_or_image_private(tmp_path):
    fake, api = _api()
    env = tmp_path / ".env"
    public = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"token": "t"})))
    with pytest.raises(gpu_setup.SetupError, match="Nothing was created"):
        gpu_setup.run_setup("standard", "ghcr.io/me/x:latest", env_file=str(env), api=api, confirm=lambda q: "n",
                            say=lambda s: None, http=public)
    private = httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"token": "t"}) if r.url.path == "/token" else httpx.Response(401)))
    with pytest.raises(gpu_setup.SetupError, match="Public"):
        gpu_setup.run_setup("standard", "ghcr.io/me/x:latest", env_file=str(env), api=api, confirm=lambda q: "y",
                            say=lambda s: None, http=private)
    assert not fake.endpoints and not fake.templates and not env.exists()


def test_teardown_deletes_endpoint_and_unwires_it(monkeypatch, tmp_path):
    fake, api = _api()
    plan = gpu_setup.make_plan("standard")
    dep = gpu_setup.deploy(api, plan, "ghcr.io/me/x:latest")
    _use(monkeypatch, runpod_endpoint_id=dep["endpoint_id"],
         video_gen_profiles=json.dumps({"standard": {"endpoint_id": dep["endpoint_id"]}}))
    env = tmp_path / ".env"
    env.write_text(f"CREATOR_OS_RUNPOD_ENDPOINT_ID={dep['endpoint_id']}\n")
    gone = gpu_setup.teardown("standard", yes=True, env_file=str(env), api=api, say=lambda s: None)
    assert gone == [dep["endpoint_id"]] and not fake.endpoints and not fake.templates
    assert "CREATOR_OS_RUNPOD_ENDPOINT_ID=\n" in env.read_text()


def test_default_visuals_setting(monkeypatch):
    assert apply_default_visuals({}) == {}
    _use(monkeypatch, default_visuals="ai_video")
    assert apply_default_visuals({}) == {"visuals": "ai_video"}
    assert apply_default_visuals({"visuals": "motion_graphics"}) == {"visuals": "motion_graphics"}
    _use(monkeypatch, default_visuals="sora")
    assert apply_default_visuals({}) == {}  # an unknown value falls back to motion graphics


def test_api_and_scheduler_use_the_default(monkeypatch):
    from fastapi.testclient import TestClient

    from creator_os.api.main import app
    from creator_os.worker import worker

    _use(monkeypatch, default_visuals="ai_video", video_gen_provider="mock")
    H = {"authorization": "Bearer test-token"}
    c = TestClient(app)
    r = c.post("/api/runs", json={"topic_slug": "tacoma-narrows-flutter"}, headers=H).json()
    assert r["estimate"]["ai_video"]["clips"] > 0
    r2 = c.post("/api/runs", json={"topic_slug": "tacoma-narrows-flutter", "visuals": "motion_graphics"}, headers=H).json()
    rid3 = worker.enqueue({"source": "scheduler"})
    with session() as s:
        assert s.get(Run, r["run_id"]).params["visuals"] == "ai_video"
        assert s.get(Run, r2["run_id"]).params["visuals"] == "motion_graphics"
        assert s.get(Run, rid3).params["visuals"] == "ai_video"
    assert c.get("/api/video-gen", headers=H).json()["default_visuals"] == "ai_video"
