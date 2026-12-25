"""Optional AI video clips: the stand-in GPU (mock provider), per-clip and whole-run
fallbacks, cost caps, cancel, the awaiting_gpu wait, the API/MCP options, rendering
over AI footage, and one small end-to-end run. Motion-graphics runs must not change."""
import json
import subprocess
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from creator_os import costs
from creator_os.agents import ai_video
from creator_os.agents.distribution import DISCLOSURE, DISCLOSURE_AI
from creator_os.api.main import app
from creator_os.config import reset_settings
from creator_os.db import Asset, CostEntry, Run, Video, session, utcnow
from creator_os.media import render
from creator_os.orchestrator import graph as orch
from creator_os.providers import video_gen as vg
from creator_os.worker import Worker

H = {"Authorization": "Bearer test-token"}
FAST_PROFILES = json.dumps({"fast": {"frames": 24, "fps": 24}, "standard": {"frames": 24, "fps": 24}})


def _use(monkeypatch, **env):
    for k, v in env.items():
        monkeypatch.setenv(f"CREATOR_OS_{k.upper()}", str(v))
    reset_settings()


def _mock(monkeypatch, **env):
    _use(monkeypatch, **{"video_gen_provider": "mock", "video_gen_profiles": FAST_PROFILES, "video_gen_max_parallel_jobs": 50, **env})


def _run_row(params=None) -> str:
    with session() as s:
        r = Run(params=params or {}, status="running")
        s.add(r)
        s.flush()
        return r.id


def _inputs(tmp_path: Path, keyframe: bool = False) -> dict:
    sb = {"title": "The Flood", "scenes": [
        {"id": "s1", "text": "A tank of molasses burst in Boston.", "section": "The day", "visual": {"type": "dot_map", "title": "Boston"}},
        {"id": "s2", "text": "The wave moved at 35 mph.", "section": "Why", "visual": {"type": "big_stat", "title": "35 mph"}},
        {"id": "s3", "text": "A storm of syrup flattened the street.", "section": "After", "visual": {"type": "wave"}}]}
    vm = {"scenes": [{"id": "s1", "duration": 1.2}, {"id": "s2", "duration": 1.0}, {"id": "s3", "duration": 4.0}]}
    script = {"title": "The Flood", "sections": [{"beats": [{"text": "The wave moved at 35 mph.", "fact_ids": ["f1"]}]}],
              "shorts": [{"hook": "Syrup killed 21 people.", "fact_ids": ["f1"], "payoff": "Tanks are now tested."}]}
    verified = {"facts": [{"id": "f1", "claim": "The wave moved at 35 mph."}]}
    paths = {}
    for name, obj in (("storyboard", sb), ("voice", vm), ("script", script), ("verified", verified)):
        p = tmp_path / f"{name}.json"
        p.write_text(json.dumps(obj))
        paths[name] = str(p)
    kf = []
    if keyframe:
        from PIL import Image

        for i in range(3):
            k = tmp_path / f"kf{i}.png"
            Image.new("RGB", (64, 36), (40 * i, 80, 120)).save(k)
            kf.append(str(k))
    return {"storyboard_path": paths["storyboard"], "voice_manifest_path": paths["voice"], "script_path": paths["script"],
            "verified_path": paths["verified"], "keyframes": kf, "shorts": 1}


def _drive(rid: str, inp: dict, passes: int = 20):
    for _ in range(passes):
        out = ai_video.AIVideoAgent().run(inp, rid)
        if out.done:
            return out.summary
    raise AssertionError("AI clips never finished")


# ----------------------------------------------------------------------------- profiles and job specs
def test_profiles_override_and_spec(monkeypatch, tmp_path):
    _use(monkeypatch, video_gen_profiles=json.dumps({"fast": {"steps": 4}, "mine": {**vg.DEFAULT_PROFILES["standard"], "width": 832}}))
    assert vg.get_profile("fast")[1]["steps"] == 4 and vg.get_profile("fast")[1]["model"] == vg.DEFAULT_PROFILES["fast"]["model"]
    assert vg.get_profile("mine")[1]["width"] == 832
    assert vg.get_profile(None)[0] == "standard"
    with pytest.raises(ValueError):
        vg.get_profile("best")
    for p in vg.DEFAULT_PROFILES.values():  # every default carries a licence record compliance can check
        assert p["license"]["license"] and p["license"]["commercial_use"] is True
    from PIL import Image

    img = tmp_path / "k.png"
    Image.new("RGB", (100, 50)).save(img)
    _, prof = vg.get_profile("standard")  # Wan 2.2 TI2V-5B: one checkpoint for text and image starts
    spec = vg.clip_spec(prof, "a harbour", "text", True, str(img), 7)
    assert (spec["width"], spec["height"]) == (prof["height"], prof["width"])  # vertical Shorts swap the frame
    assert spec["model"] == prof["model"] and spec["image_b64"]
    _, high = vg.get_profile("high")  # text-to-video only: the start image is dropped, the second guidance scale sent
    spec = vg.clip_spec(high, "a harbour", "", False, str(img), 7)
    assert spec["model"] == high["model"] and "image_b64" not in spec and spec["guidance_2"] == high["guidance_2"]
    prof_i2v = {**high, "model_i2v": "Wan-AI/Wan2.2-I2V-A14B-Diffusers"}  # a custom profile with its own image model
    assert vg.clip_spec(prof_i2v, "a harbour", "", False, str(img), 7)["model"] == prof_i2v["model_i2v"]


def test_plan_clips_start_image_and_shorts(monkeypatch, tmp_path):
    _mock(monkeypatch)
    inp = ai_video.AIVideoIn(**_inputs(tmp_path, keyframe=True), profile="fast")
    clips = ai_video.plan_clips(inp)
    assert clips["s1#0"]["image"]  # picture scene (map): starts from its keyframe
    assert clips["s2#0"]["image"] is None  # data scene: text prompt; the chart is drawn over it
    assert {"s3#0", "s3#1", "s3#2"} <= set(clips)  # a long scene gets up to three clips
    assert {"short1:hook", "short1:fact:f1", "short1:payoff"} <= set(clips) and clips["short1:hook"]["vertical"]
    inp.start_from = "text"
    assert all(c["image"] is None for c in ai_video.plan_clips(inp).values())
    _mock(monkeypatch, video_gen_ai_shorts="false")
    assert not any(k.startswith("short") for k in ai_video.plan_clips(inp))


# ----------------------------------------------------------------------------- the clip step
def test_mock_gpu_makes_every_clip(monkeypatch, tmp_path):
    _mock(monkeypatch)
    rid = _run_row()
    summary = _drive(rid, {**_inputs(tmp_path, keyframe=True), "profile": "fast"})
    assert summary["used"] == summary["total"] > 0 and not summary["fallbacks"]
    assert summary["usd"] == 0.0 and summary["long_scenes_ai"] == summary["long_scenes"] == 3
    assert len(summary["clips"]["s3"]) == 3 and all(Path(p).exists() for ps in summary["clips"].values() for p in ps)
    with session() as s:
        a = s.query(Asset).filter_by(run_id=rid, kind="video").one()
        assert a.provider.startswith("ai_video:") and a.license["commercial_use"] is True
        assert s.query(CostEntry).filter(CostEntry.provider == "gpu:mock").count() == summary["total"]
    # a later pass (for example after a restart) reads the manifest and submits nothing new
    jobs = len(list((vg.get_settings().data_dir / "mock_gpu").glob("*.json")))
    assert ai_video.AIVideoAgent().run({**_inputs(tmp_path), "profile": "fast"}, rid).done
    assert len(list((vg.get_settings().data_dir / "mock_gpu").glob("*.json"))) == jobs


def test_failed_clips_fall_back_one_by_one(monkeypatch, tmp_path):
    _mock(monkeypatch, video_gen_mock_fail="storm", video_gen_clip_retries=1)
    summary = _drive(_run_row(), {**_inputs(tmp_path), "profile": "fast"})
    failed = {f["clip"] for f in summary["fallbacks"]}
    assert failed == {"s3#0", "s3#1", "s3#2"}  # only the scene whose prompt fails
    assert all("after 2 attempts" in f["reason"] for f in summary["fallbacks"])
    assert "s1" in summary["clips"] and "s3" not in summary["clips"]


def test_bad_input_is_not_retried(monkeypatch, tmp_path):
    _mock(monkeypatch)
    rid = _run_row()
    calls = {"n": 0}
    real = vg.MockProvider.status

    def status(self, job_id):
        calls["n"] += 1
        return vg.JobStatus("failed", gpu_seconds=0.5, error="bad input: num_frames must be 1..241")

    monkeypatch.setattr(vg.MockProvider, "status", status)
    summary = _drive(rid, {**_inputs(tmp_path), "profile": "fast"})
    assert summary["used"] == 0 and all(f["reason"].startswith("bad input") for f in summary["fallbacks"])
    assert calls["n"] == summary["total"]  # one submit and one check each, no retries
    monkeypatch.setattr(vg.MockProvider, "status", real)


def test_spending_cap_stops_sending(monkeypatch, tmp_path):
    _mock(monkeypatch, allow_paid_calls="true", daily_budget_usd=100, monthly_budget_usd=100,
          video_gen_max_usd_per_video="0.25", video_gen_max_parallel_jobs=1)
    monkeypatch.setattr(ai_video, "_clip_usd", lambda m, gpu_s: 0.1)  # pretend each clip costs $0.10
    summary = _drive(_run_row(), {**_inputs(tmp_path), "profile": "fast"})
    assert summary["used"] == 2 and summary["usd"] == pytest.approx(0.2)
    assert any("Per-video GPU cap $0.25" in n for n in summary["notes"])
    assert all(f["reason"].startswith("Per-video GPU cap") for f in summary["fallbacks"])


def test_paid_calls_off_means_no_gpu_job(monkeypatch, tmp_path):
    _mock(monkeypatch)  # allow_paid_calls defaults to false
    monkeypatch.setattr(ai_video, "_clip_usd", lambda m, gpu_s: 0.1)
    for call in ("ensure_started", "health", "submit"):  # an hourly machine would start billing here
        monkeypatch.setattr(vg.MockProvider, call, lambda self, *a, _c=call: pytest.fail(f"{_c} called with paid calls off"))
    summary = _drive(_run_row(), {**_inputs(tmp_path), "profile": "fast"})
    assert summary["used"] == 0 and any("Paid provider calls are disabled" in n for n in summary["notes"])
    assert costs.spent_this_month() == 0  # nothing sent, nothing billed


def test_no_provider_or_unreachable_gpu_falls_back(monkeypatch, tmp_path):
    _use(monkeypatch, video_gen_provider="")
    summary = _drive(_run_row(), _inputs(tmp_path))
    assert summary["used"] == 0 and "GPU unavailable" in summary["notes"][0]
    # configured provider that can't be reached: waits first, then falls back
    _use(monkeypatch, video_gen_provider="runpod_serverless", video_gen_wait_for_gpu_minutes=15)
    rid = _run_row()
    assert ai_video.AIVideoAgent().run(_inputs(tmp_path), rid).done is False
    m = json.loads(ai_video.manifest_path(rid).read_text())
    assert "CREATOR_OS_RUNPOD_ENDPOINT_ID" in m["waiting_reason"]
    m["gpu_unavailable_since"] = (utcnow() - timedelta(minutes=16)).isoformat()
    ai_video.manifest_path(rid).write_text(json.dumps(m))
    out = ai_video.AIVideoAgent().run(_inputs(tmp_path), rid)
    assert out.done and out.summary["used"] == 0 and "GPU unavailable" in out.summary["notes"][0]


def test_wrong_key_falls_back_without_retrying(monkeypatch, tmp_path):
    _mock(monkeypatch)

    def refuse(self, spec):
        raise vg.VideoGenError("The GPU provider rejected the key (HTTP 401). Check it in Settings.", retryable=False)

    monkeypatch.setattr(vg.MockProvider, "submit", refuse)
    summary = _drive(_run_row(), {**_inputs(tmp_path), "profile": "fast"})
    assert summary["used"] == 0 and "rejected the key" in summary["notes"][0]


def test_timeout_and_time_limit(monkeypatch, tmp_path):
    _mock(monkeypatch, video_gen_clip_retries=0)
    rid = _run_row()
    monkeypatch.setattr(vg.MockProvider, "status", lambda self, j: vg.JobStatus("running"))
    inp = {**_inputs(tmp_path), "profile": "fast"}
    assert not ai_video.AIVideoAgent().run(inp, rid).done
    m = json.loads(ai_video.manifest_path(rid).read_text())
    for c in m["clips"].values():
        c["submitted_at"] = (utcnow() - timedelta(hours=1)).isoformat()
    ai_video.manifest_path(rid).write_text(json.dumps(m))
    out = ai_video.AIVideoAgent().run(inp, rid)
    assert out.done and all("timed out" in f["reason"] for f in out.summary["fallbacks"])
    # the whole-step time limit cancels what's still running
    rid2 = _run_row()
    assert not ai_video.AIVideoAgent().run(inp, rid2).done
    m = json.loads(ai_video.manifest_path(rid2).read_text())
    m["deadline"] = (utcnow() - timedelta(minutes=1)).isoformat()
    ai_video.manifest_path(rid2).write_text(json.dumps(m))
    out = ai_video.AIVideoAgent().run(inp, rid2)
    assert out.done and any("Time limit" in n for n in out.summary["notes"])
    jobs = [json.loads(p.read_text()) for p in (vg.get_settings().data_dir / "mock_gpu").glob("*.json")]
    assert any(j.get("cancelled") for j in jobs)


def test_cancel_run_cancels_jobs_in_flight(monkeypatch, tmp_path):
    _mock(monkeypatch)
    rid = _run_row()
    assert not ai_video.AIVideoAgent().run({**_inputs(tmp_path), "profile": "fast"}, rid).done
    m = json.loads(ai_video.manifest_path(rid).read_text())
    ids = {c["job_id"] for c in m["clips"].values()}
    assert orch.cancel_gpu_jobs(rid) == len(ids)
    for j in ids:
        assert json.loads((vg.get_settings().data_dir / "mock_gpu" / f"{j}.json").read_text())["cancelled"]
    assert orch.cancel_gpu_jobs("no-such-run") == 0  # never raises


# ----------------------------------------------------------------------------- clips already on the GPU, and what is billed
def _manifest(rid: str) -> dict:
    return json.loads(ai_video.manifest_path(rid).read_text())


def _paid(monkeypatch, **env):
    _mock(monkeypatch, **{"allow_paid_calls": "true", "daily_budget_usd": 100, "monthly_budget_usd": 100, **env})


def test_cap_keeps_clips_already_on_the_gpu(monkeypatch, tmp_path):
    # Clips cost more than planned ($0.10 estimated, $0.30 billed), so the cap is reached while a
    # job is still running. That job is paid for, so it is collected, not dropped.
    _paid(monkeypatch, video_gen_max_usd_per_video="0.45", video_gen_max_parallel_jobs=2)
    monkeypatch.setattr(ai_video, "_clip_usd", lambda m, s: 0.1 if s >= 90 else 0.3 if s > 0 else 0.0)
    slow = {"on": True}
    real = vg.MockProvider.status

    def status(self, job_id):  # the storm scene's first clip is still running
        spec = json.loads((self.dir / f"{job_id}.json").read_text(encoding="utf-8"))["spec"]
        return vg.JobStatus("running") if slow["on"] and "storm" in spec["prompt"] else real(self, job_id)

    monkeypatch.setattr(vg.MockProvider, "status", status)
    rid = _run_row()
    inp = {**_inputs(tmp_path), "profile": "fast"}
    assert not ai_video.AIVideoAgent().run(inp, rid).done  # s1#0 and s3#0 sent
    assert not ai_video.AIVideoAgent().run(inp, rid).done  # s1#0 billed $0.30; sending s3#1 would pass the cap
    clips = _manifest(rid)["clips"]
    assert clips["s3#0"]["state"] == "submitted"
    assert clips["s3#1"]["state"] == clips["s3#2"]["state"] == "skipped" and clips["s3#1"]["error"].startswith("Per-video GPU cap")
    slow["on"] = False
    summary = _drive(rid, inp)
    sent = [c for c in _manifest(rid)["clips"].values() if c.get("job_id")]
    assert len(sent) == 2 and all(c["state"] == "done" for c in sent)
    assert summary["used"] == 2 and summary["usd"] == pytest.approx(0.6)
    with session() as s:
        assert s.query(CostEntry).filter(CostEntry.provider == "gpu:mock").count() == 2  # both are in the ledger


def _mixed_inputs(tmp_path: Path) -> dict:
    """Eight scenes, picture (p) and data (d), one Short. p5 is long enough for three clips."""
    kinds = [("p0", "dot_map", 1.0), ("d1", "big_stat", 1.0), ("p2", "wave", 1.0), ("d3", "timeline", 1.0),
             ("p4", "orbit", 1.0), ("p5", "dot_map", 4.0), ("d6", "compare", 1.0), ("p7", "wave", 1.0)]
    sb = {"title": "Mixed", "scenes": [{"id": i, "text": f"Scene {i}.", "section": "", "visual": {"type": t}} for i, t, _ in kinds]}
    vm = {"scenes": [{"id": i, "duration": d} for i, _, d in kinds]}
    script = {"title": "Mixed", "sections": [{"beats": [{"text": "A fact.", "fact_ids": ["f1"]}]}],
              "shorts": [{"hook": "A hook.", "fact_ids": ["f1"], "payoff": "A payoff."}]}
    verified = {"facts": [{"id": "f1", "claim": "A fact."}]}
    paths = {}
    for name, obj in (("storyboard", sb), ("voice", vm), ("script", script), ("verified", verified)):
        p = tmp_path / f"mixed_{name}.json"
        p.write_text(json.dumps(obj))
        paths[name] = str(p)
    return {"storyboard_path": paths["storyboard"], "voice_manifest_path": paths["voice"], "script_path": paths["script"],
            "verified_path": paths["verified"], "keyframes": [], "shorts": 1, "profile": "fast"}


def test_plan_puts_ai_footage_where_it_shows_and_spreads_it(monkeypatch, tmp_path):
    _mock(monkeypatch)
    clips = ai_video.plan_clips(ai_video.AIVideoIn(**_mixed_inputs(tmp_path)))
    assert len(clips) == 13  # 7 picture clips (p5 has 3), 3 data clips, 3 for the Short
    pick = lambda budget: ai_video.choose_within_budget(clips, 0.1, budget)  # noqa: E731
    # 4 clips: picture scenes spread through the video; p5 needs 3 clips and only 1 is left, so it isn't split
    assert pick(0.45) == ["p0#0", "p4#0", "p2#0", "p7#0"]
    # 9 clips: every picture scene, then data scenes with what's left (the Short needs 3, only 2 are left)
    assert set(pick(0.95)) == {"p0#0", "p2#0", "p4#0", "p5#0", "p5#1", "p5#2", "p7#0", "d1#0", "d3#0"}
    # 10 clips: every picture scene and the whole Short; no data scene
    assert set(pick(1.05)) == {k for k in clips if k.startswith(("p", "short1:"))}
    assert pick(0.05) == [] and len(pick(100)) == 13 and len(ai_video.choose_within_budget(clips, 0.0, 0)) == 13
    assert sorted(ai_video._spread(7)) == list(range(7)) and ai_video._spread(1) == [0] and ai_video._spread(0) == []


def test_short_budget_is_planned_before_anything_is_sent(monkeypatch, tmp_path):
    _paid(monkeypatch, video_gen_max_usd_per_video="0.45")
    monkeypatch.setattr(ai_video, "_clip_usd", lambda m, s: 0.1 if s > 0 else 0.0)
    rid = _run_row()
    summary = _drive(rid, _mixed_inputs(tmp_path))
    sent = {k for k, c in _manifest(rid)["clips"].items() if c.get("job_id")}
    assert sent == {"p0#0", "p2#0", "p4#0", "p7#0"}  # nothing outside the plan was sent
    assert summary["planned"] == summary["used"] == 4 and summary["usd"] == pytest.approx(0.4)
    assert all(f["reason"].startswith("Per-video GPU cap $0.45 covers about 4 of 13") for f in summary["fallbacks"])


def test_provider_refusal_keeps_clips_already_on_the_gpu(monkeypatch, tmp_path):
    _mock(monkeypatch)
    real, calls = vg.MockProvider.submit, {"n": 0}

    def submit(self, spec):
        calls["n"] += 1
        if calls["n"] > 2:
            raise vg.VideoGenError("submit: request rejected (422): too many jobs", retryable=False)
        return real(self, spec)

    monkeypatch.setattr(vg.MockProvider, "submit", submit)
    summary = _drive(_run_row(), {**_inputs(tmp_path), "profile": "fast"})
    assert summary["used"] == 2 and "refused the job" in summary["notes"][0]


def test_time_limit_keeps_clips_that_finished(monkeypatch, tmp_path):
    _mock(monkeypatch)
    real = vg.MockProvider.status

    def status(self, job_id):  # the storm scene's clips are still running; the rest have finished
        spec = json.loads((self.dir / f"{job_id}.json").read_text(encoding="utf-8"))["spec"]
        return vg.JobStatus("running") if "storm" in spec["prompt"] else real(self, job_id)

    monkeypatch.setattr(vg.MockProvider, "status", status)
    rid = _run_row()
    inp = {**_inputs(tmp_path), "profile": "fast"}
    assert not ai_video.AIVideoAgent().run(inp, rid).done  # everything sent
    m = _manifest(rid)
    m["deadline"] = (utcnow() - timedelta(minutes=1)).isoformat()  # the time limit passes before the next check
    ai_video.manifest_path(rid).write_text(json.dumps(m))
    out = ai_video.AIVideoAgent().run(inp, rid)
    assert out.done and any("Time limit" in n for n in out.summary["notes"])
    states = {k: c["state"] for k, c in _manifest(rid)["clips"].items()}
    assert {k for k, v in states.items() if v != "done"} == {"s3#0", "s3#1", "s3#2"}
    assert out.summary["used"] == len(states) - 3


def test_jobs_the_app_stops_are_charged_for_the_time_they_ran(monkeypatch, tmp_path):
    _paid(monkeypatch, video_gen_max_usd_per_video=100)
    monkeypatch.setattr(ai_video, "_clip_usd", lambda m, s: s * 0.01)  # $0.01 per billed second
    monkeypatch.setattr(vg.MockProvider, "status", lambda self, j: vg.JobStatus("running"))
    rid = _run_row()
    inp = {**_inputs(tmp_path), "profile": "fast"}
    assert not ai_video.AIVideoAgent().run(inp, rid).done
    m = _manifest(rid)
    for c in m["clips"].values():
        c["submitted_at"] = (utcnow() - timedelta(seconds=100)).isoformat()
    ai_video.manifest_path(rid).write_text(json.dumps(m))
    assert not ai_video.AIVideoAgent().run(inp, rid).done  # every job is seen running
    n = len(m["clips"])
    assert orch.cancel_gpu_jobs(rid) == n
    with session() as s:
        usd = sum(e.usd for e in s.query(CostEntry).filter(CostEntry.provider == "gpu:mock", CostEntry.run_id == rid))
    assert usd == pytest.approx(n * 1.0, rel=0.05)  # about 100 s each at $0.01 a second


def test_runpod_serverless_bills_cold_start_and_idle_window(monkeypatch):
    _use(monkeypatch, video_gen_provider="runpod_serverless", runpod_endpoint_id="ep1", runpod_api_key="k",
         video_gen_usd_per_hour=3600, video_gen_serverless_idle_s=5)  # $1 a second keeps the sums readable

    def handler(req):
        return httpx.Response(200, json={"id": "j1", "status": "COMPLETED", "executionTime": 30000, "delayTime": 12000,
                                         "output": {"video_b64": ""}})

    prov = vg.RunPodServerless(client=httpx.Client(transport=httpx.MockTransport(handler)))
    js = prov.status("j1")
    assert (js.state, js.gpu_seconds, js.delay_seconds) == ("completed", 30.0, 12.0)
    rid = _run_row()
    m = {"provider": "runpod_serverless", "model": "wan", "spent_usd": 0.0, "gpu_seconds": 0.0}
    ai_video._charge(m, {"scene_id": "s1"}, js.gpu_seconds, rid, js.delay_seconds)
    assert m["spent_usd"] == pytest.approx(30 + 12 + 5)  # the clip + cold start (and queue) + idle window
    with session() as s:
        e = s.query(CostEntry).filter_by(run_id=rid).one()
        assert e.provider == "gpu:runpod_serverless" and e.units["billed_seconds"] == 47 and e.units["gpu_seconds"] == 30


class _Clock:
    def __init__(self):
        self.t = utcnow()

    def __call__(self):
        return self.t

    def add(self, **kw):
        self.t += timedelta(**kw)


def test_hourly_machine_is_charged_for_its_running_time(monkeypatch):
    _use(monkeypatch, video_gen_provider="http_worker", video_worker_url="https://gpu.example", runpod_pod_id="pod1",
         runpod_api_key="k", video_gen_usd_per_hour=3600, video_gen_pod_lease_minutes=70, video_gen_idle_stop_minutes=10)
    clock = _Clock()
    monkeypatch.setattr(vg, "utcnow", clock)
    actions, up = [], {"v": False}

    def handler(req):
        if req.url.path.endswith("/health"):
            return httpx.Response(200 if up["v"] else 503, json={})
        actions.append(json.loads(req.content)["action"])
        return httpx.Response(200, json={})

    prov = vg.HTTPWorker(client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert prov.billing == "uptime"
    prov.ensure_started()  # down: the app starts it and the meter starts now
    assert actions == ["start"]
    up["v"] = True
    clock.add(seconds=120)
    assert vg.accrue_machine_time("run1") == (pytest.approx(120), pytest.approx(120))  # booting counts
    clock.add(seconds=30)
    assert vg.accrue_machine_time("run1", min_seconds=60) == (0.0, 0.0)  # too little to write down yet
    prov.ensure_started()  # already up: same meter, no second start
    assert actions == ["start"]
    clock.add(hours=2)  # RunPod's own stop time (one 70-minute lease after the start, never moved here) has passed
    secs, _ = vg.accrue_machine_time()
    assert secs == pytest.approx(70 * 60 - 120)  # counted only up to RunPod's stop time
    up["v"] = False
    prov.ensure_started()  # RunPod stopped it; the app starts it again with a new meter
    assert actions == ["start", "start"]
    clock.add(minutes=15)
    vg.touch_active()
    clock.add(minutes=11)
    monkeypatch.setattr(vg, "get_provider", lambda name=None: prov)
    assert vg.stop_if_idle(busy=False) and actions[-1] == "stop"  # idle: stopped, last stretch settled
    with session() as s:
        total = sum(e.usd for e in s.query(CostEntry).filter(CostEntry.provider == "gpu:http_worker"))
    assert total == pytest.approx(120 + (70 * 60 - 120) + 26 * 60)
    clock.add(hours=1)
    assert vg.accrue_machine_time() == (0.0, 0.0)  # stopped: nothing more is counted


def _pod(monkeypatch, handler):
    _use(monkeypatch, video_gen_provider="http_worker", video_worker_url="https://gpu.example", runpod_pod_id="pod1",
         runpod_api_key="k", video_gen_pod_lease_minutes=30)
    clock = _Clock()
    monkeypatch.setattr(vg, "utcnow", clock)
    return vg.HTTPWorker(client=httpx.Client(transport=httpx.MockTransport(handler))), clock


def test_pod_stop_time_moves_forward_while_it_is_used(monkeypatch):
    calls, state = [], {"up": False, "patch_status": 200}

    def handler(req):
        if req.url.path.endswith("/health"):
            return httpx.Response(200 if state["up"] else 503, json={})
        body = json.loads(req.content)
        calls.append((req.method, body.get("action"), body.get("stopAt")))
        return httpx.Response(state["patch_status"] if req.method == "PATCH" else 200, json={})

    prov, clock = _pod(monkeypatch, handler)
    t0 = clock.t
    at = lambda minutes: vg._rfc3339(t0 + timedelta(minutes=minutes))  # noqa: E731
    prov.ensure_started()  # down: started with its own stop time one lease ahead
    assert calls == [("POST", "start", at(30))]
    state["up"] = True
    clock.add(minutes=10)
    prov.ensure_started()  # a pass 10 minutes in: 20 minutes left, nothing to do
    assert len(calls) == 1
    clock.add(minutes=6)
    prov.ensure_started()  # 14 minutes left, under half a lease: moved to a lease from now
    assert calls[-1] == ("PATCH", None, at(46))
    clock.add(minutes=24)  # say a second run starts on the pod that is still on
    state["patch_status"] = 500
    prov.ensure_started()  # the move fails: no error, the old stop time stands, the next pass tries again
    assert calls[-1] == ("PATCH", None, at(70)) and vg.machine_session()["stop_at"] == (t0 + timedelta(minutes=46)).isoformat()
    state["patch_status"] = 200
    prov.ensure_started()
    assert calls[-1] == ("PATCH", None, at(70)) and len(calls) == 4
    clock.add(minutes=16)  # 56 minutes after the start: past the first two stop times, still on
    secs, _ = vg.accrue_machine_time()
    assert secs == pytest.approx(56 * 60)  # counted up to now, not cut off at an old stop time


def test_pod_started_by_hand_gets_a_stop_time(monkeypatch):
    calls = []

    def handler(req):
        if req.url.path.endswith("/health"):
            return httpx.Response(200, json={})
        calls.append((req.method, json.loads(req.content)))
        return httpx.Response(200, json={})

    prov, clock = _pod(monkeypatch, handler)
    prov.ensure_started()  # already on, with no stop time the app knows of
    assert calls == [("PATCH", {"stopAt": vg._rfc3339(clock.t + timedelta(minutes=30))})]
    assert vg.machine_session()["charged_until"]  # and its running time is counted from now


def test_poller_keeps_the_pod_on_only_while_a_run_has_clips_on_it(monkeypatch):
    kept = []
    monkeypatch.setattr(vg, "keep_pod_alive", lambda: kept.append(1))
    monkeypatch.setattr(vg, "stop_if_idle", lambda busy, clips_busy=None: False)

    def run_with(status, visuals, clip_state):
        with session() as s:
            r = Run(params={"visuals": visuals} if visuals else {}, status=status, updated_at=utcnow())
            s.add(r)
            s.flush()
            rid = r.id
        if clip_state:
            ai_video.manifest_path(rid).parent.mkdir(parents=True, exist_ok=True)
            ai_video.manifest_path(rid).write_text(json.dumps({"clips": {"s1#0": {"state": clip_state}}}))
        return rid

    run_with("running", None, None)  # a motion-graphics run
    run_with("paused", "ai_video", "submitted")  # paused: its clips wait for you, so it doesn't keep the pod on
    run_with("queued", "ai_video", "done")  # its clips are all back
    Worker.gpu_tick()
    assert kept == []
    run_with("awaiting_gpu", "ai_video", "submitted")
    Worker.gpu_tick()
    assert kept == [1]


def test_machine_time_counts_toward_the_cap_and_jobs_are_not_charged_twice(monkeypatch, tmp_path):
    _paid(monkeypatch, video_gen_max_usd_per_video=5)
    monkeypatch.setattr(vg.MockProvider, "billing", "uptime")  # stand-in for a pod the app starts and stops
    monkeypatch.setattr(vg, "accrue_machine_time", lambda run_id=None, min_seconds=0: (600.0, 6.0))  # 10 minutes, $6
    monkeypatch.setattr(ai_video, "_clip_usd", lambda m, s: 0.1 if s > 0 else 0.0)
    summary = _drive(_run_row(), {**_inputs(tmp_path), "profile": "fast"})
    assert summary["used"] == 0 and summary["usd"] == pytest.approx(6.0) and summary["machine_seconds"] == 600
    assert all(f["reason"].startswith("Per-video GPU cap") for f in summary["fallbacks"])
    _paid(monkeypatch, video_gen_max_usd_per_video=50)
    summary = _drive(_run_row(), {**_inputs(tmp_path), "profile": "fast"})
    assert summary["used"] == summary["total"] and summary["usd"] == pytest.approx(12.0)  # two passes of machine time only


# ----------------------------------------------------------------------------- worker, API, MCP
def test_worker_requeues_runs_waiting_for_the_gpu():
    with session() as s:
        old = Run(params={"visuals": "ai_video"}, status="awaiting_gpu", updated_at=utcnow() - timedelta(minutes=5))
        new = Run(params={}, status="awaiting_gpu", updated_at=utcnow())
        paused = Run(params={}, status="paused", updated_at=utcnow() - timedelta(minutes=5))
        s.add_all([old, new, paused])
        s.flush()
        ids = old.id, new.id, paused.id
    assert Worker.requeue_gpu_waits(min_age_s=60) == [ids[0]]
    with session() as s:
        assert s.get(Run, ids[0]).status == "queued" and s.get(Run, ids[0]).params["_resume"] is True
        assert s.get(Run, ids[1]).status == "awaiting_gpu" and s.get(Run, ids[2]).status == "paused"


def test_api_default_run_is_unchanged_and_ai_is_opt_in(monkeypatch):
    _mock(monkeypatch)
    c = TestClient(app)
    r = c.post("/api/runs", json={"topic_slug": "tacoma-narrows-flutter"}, headers=H).json()
    assert "ai_video" not in r["estimate"]
    with session() as s:
        assert "visuals" not in s.get(Run, r["run_id"]).params
    assert c.post("/api/runs", json={"visuals": "sora"}, headers=H).status_code == 400
    assert c.post("/api/runs", json={"visuals": "ai_video", "video_profile": "best"}, headers=H).status_code == 400
    assert c.post("/api/runs", json={"visuals": "ai_video", "video_start_from": "photo"}, headers=H).status_code == 400
    r = c.post("/api/runs", json={"visuals": "ai_video", "video_profile": "fast", "video_start_from": "text"}, headers=H).json()
    assert r["estimate"]["ai_video"]["clips"] > 0 and r["estimate"]["ai_video"]["assumptions"]
    with session() as s:
        p = s.get(Run, r["run_id"]).params
        assert (p["visuals"], p["video_profile"], p["video_start_from"]) == ("ai_video", "fast", "text")
    vg_info = c.get("/api/video-gen", headers=H).json()
    assert vg_info["provider"] == "mock" and vg_info["configured"] and "fast" in vg_info["profiles"]
    assert c.post("/api/video-gen/test", headers=H).json()["ok"] is True
    assert any(p["name"] == "ai_video" for p in c.get("/api/overview", headers=H).json()["providers"]["video"])


def test_api_pause_and_cancel_while_waiting_for_gpu(monkeypatch, tmp_path):
    _mock(monkeypatch)
    c = TestClient(app)
    rid = _run_row()
    assert not ai_video.AIVideoAgent().run({**_inputs(tmp_path), "profile": "fast"}, rid).done
    with session() as s:
        s.get(Run, rid).status = "awaiting_gpu"
    assert c.post(f"/api/runs/{rid}/pause", headers=H).json()["status"] == "paused"
    assert c.post(f"/api/runs/{rid}/resume", headers=H).json()["status"] == "queued"
    with session() as s:
        s.get(Run, rid).status = "awaiting_gpu"
    assert c.post(f"/api/runs/{rid}/cancel", headers=H).json()["status"] == "cancelled"
    m = json.loads(ai_video.manifest_path(rid).read_text())
    j = next(iter(m["clips"].values()))["job_id"]
    assert json.loads((vg.get_settings().data_dir / "mock_gpu" / f"{j}.json").read_text())["cancelled"]


def test_gpu_secrets_are_write_only(monkeypatch):
    _use(monkeypatch, video_gen_provider="runpod_serverless", runpod_endpoint_id="abc123")
    c = TestClient(app)
    assert c.put("/api/secrets/runpod_api_key", json={"value": "rpa_SECRET"}, headers=H).json()["configured"] is True
    body = c.get("/api/settings", headers=H).text + c.get("/api/video-gen", headers=H).text
    assert "rpa_SECRET" not in body and "runpod_api_key" in c.get("/api/settings", headers=H).json()["secrets_configured"]
    assert c.get("/api/video-gen", headers=H).json()["configured"] is True


def test_mcp_start_video_visuals_option(monkeypatch):
    from creator_os import mcp_server

    sent = []

    def fake_call(method, path, **kw):
        if method == "POST" and path == "/api/runs":
            sent.append(kw["json"])
            return {"run_id": "r1"}
        if path == "/api/video-gen":
            return {"configured": True, "paid_calls_enabled": True, "provider": "mock", "profiles": {"fast": {}, "standard": {}}}
        if path == "/api/llm/providers":
            return {"providers": [], "active": {"text": "offline"}}
        return {"id": "r1", "status": "queued"}

    monkeypatch.setattr(mcp_server, "_call", fake_call)
    monkeypatch.setattr(mcp_server, "MAX_WAIT_S", 0)
    mcp_server.start_video(topic_slug="x", visuals="AI", video_profile="fast", video_start_from="image", wait_seconds=0)
    mcp_server.start_video(topic_slug="x", wait_seconds=0)
    assert sent[0]["visuals"] == "ai_video" and sent[0]["video_profile"] == "fast" and sent[0]["video_start_from"] == "keyframe"
    assert "visuals" not in sent[1] and "video_profile" not in sent[1]
    with pytest.raises(Exception, match="visuals must be"):
        mcp_server.start_video(topic_slug="x", visuals="sora", wait_seconds=0)
    with pytest.raises(Exception, match="Unknown video_profile"):
        mcp_server.start_video(topic_slug="x", visuals="ai_video", video_profile="best", wait_seconds=0)


def test_ai_disclosure_text():
    assert "AI voice" in DISCLOSURE_AI and "AI-generated footage" in DISCLOSURE_AI
    assert "AI-generated" not in DISCLOSURE


# ----------------------------------------------------------------------------- rendering over AI footage
def _testclip(path: Path, seconds: float, size="320x240", rate=30):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate={rate}:duration={seconds}",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)
    return str(path)


@pytest.mark.parametrize("duration", [0.5, 1.5, 4.0])  # trim, slow down, loop
def test_conform_clip_hits_exact_frames(tmp_path, duration):
    a = _testclip(tmp_path / "a.mp4", 1.0)
    out = render.conform_clip([a], tmp_path / "out.mp4", 160, 90, 24, duration)
    info = render.probe(out)
    v = [s for s in info["streams"] if s["codec_type"] == "video"][0]
    assert (v["width"], v["height"]) == (160, 90)
    assert int(v.get("nb_frames") or round(float(info["format"]["duration"]) * 24)) == round(duration * 24)
    assert not [s for s in info["streams"] if s["codec_type"] == "audio"]


def test_unusable_clip_renders_as_motion_graphics(tmp_path):
    from creator_os.agents.production import _attach_ai

    class A:
        import logging
        log = logging.getLogger("t")

    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"not a video")
    job = {"W": 160, "H": 90, "fps": 24, "duration": 1.0, "spec": {"type": "wave"}}
    assert _attach_ai(job, [str(bad)], "auto", tmp_path / "o.mp4", A()) == 0 and "bg_video" not in job
    good = _testclip(tmp_path / "g.mp4", 1.0)
    assert _attach_ai(job, [good], "auto", tmp_path / "o.mp4", A()) == 1 and job["overlay"] is False
    job2 = {**job, "spec": {"type": "big_stat"}}
    assert _attach_ai(job2, [good], "auto", tmp_path / "o2.mp4", A()) == 1 and job2["overlay"] is True


# ----------------------------------------------------------------------------- end to end
def _drive_run(rid, fresh=True, passes=30):
    out = orch.execute(rid, fresh=fresh)
    for _ in range(passes):
        if out["status"] != "awaiting_gpu":
            return out
        out = orch.execute(rid)  # what the worker's poller does
    return out


def test_motion_graphics_run_never_touches_the_gpu(monkeypatch):
    _use(monkeypatch, video_gen_provider="runpod_serverless")
    monkeypatch.setattr(vg, "get_provider", lambda *a, **k: (_ for _ in ()).throw(AssertionError("GPU code called")))
    rid = orch.create_run({"topic_slug": "tacoma-narrows-flutter"})
    assert orch.n_ai_clips({"run_id": rid, "params": {"topic_slug": "tacoma-narrows-flutter"}}) == {"ai_clips": {"enabled": False}}
    assert orch._ai({"ai_clips": {"enabled": False}}) == {}
    assert not ai_video.manifest_path(rid).exists()


def test_ai_step_error_never_fails_the_run(monkeypatch):
    _mock(monkeypatch)
    rid = orch.create_run({"visuals": "ai_video"})
    monkeypatch.setattr(ai_video.AIVideoAgent, "run", lambda self, inp, run_id: (_ for _ in ()).throw(RuntimeError("boom")))
    state = {"run_id": rid, "params": {"visuals": "ai_video"}, "storyboard": {"storyboard_path": "x"}, "voice": {"manifest_path": "x"},
             "script": {"script_path": "x"}, "fact_check": {"verified_path": "x"}, "keyframes": {"keyframes": []}}
    out = orch.n_ai_clips(state)["ai_clips"]
    assert out["used"] == 0 and "boom" in out["notes"][0]
    assert orch._ai({"ai_clips": out}).get("clips") == {}


@pytest.mark.slow
def test_ai_video_run_end_to_end(monkeypatch):
    _mock(monkeypatch, video_gen_mock_fail="Afterwards")
    rid = orch.create_run({"topic_slug": "mars-climate-orbiter-units", "visuals": "ai_video", "video_profile": "fast", "shorts": 1})
    out = _drive_run(rid)
    assert out["status"] == "awaiting_approval", out
    ai = orch.run_state(rid)["values"]["ai_clips"]
    assert ai["enabled"] and ai["used"] > 0 and ai["usd"] == 0.0
    with session() as s:
        vids = s.query(Video).filter_by(run_id=rid).all()
        assert len(vids) == 2
        for v in vids:
            assert Path(v.path).exists() and v.qa["passed"], v.qa
            assert v.compliance["passed"], v.compliance
            assert v.metadata_["contains_synthetic_media"] is True and "AI-generated footage" in v.metadata_["description"]
            assert any(c["check"] == "ai_footage_disclosure" and c["passed"] for c in v.compliance["checks"])
            assert not v.approved  # approval is still the owner's
    assert orch.run_state(rid)["next"] == ("await_approval",) or "await_approval" in orch.run_state(rid)["next"]
