"""AI clips agent: optional AI-generated footage for a run that opted in.

The orchestrator calls this agent once per pass. A pass submits clip jobs, checks
the ones in flight, downloads finished clips and retries failed ones, then returns
straight away. If jobs are still running, the run waits in `awaiting_gpu` (which
frees the worker for other runs) and the worker's poller queues it again a little
later. Everything is recorded in `ai_video/manifest.json` in the run folder, so a
restart picks the same jobs up again and never submits (or pays for) a clip twice.

It never breaks a run. A clip that fails after its retries, times out, would cross
a cost limit or can't reach a GPU is simply rendered as motion graphics, and the
reason is listed for the approval page."""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta

from pydantic import BaseModel, Field

from .. import costs
from ..config import get_settings
from ..db import Asset, session, utcnow
from ..providers import video_gen as vg
from .base import Agent
from .common import load_json, run_dir, save_json
from .production import DATA_SCENES

ACTIVE = {"pending", "submitted"}


class AIVideoIn(BaseModel):
    storyboard_path: str
    voice_manifest_path: str
    script_path: str
    verified_path: str = ""
    keyframes: list[str] = Field(default_factory=list)
    profile: str | None = None
    start_from: str | None = None  # auto | keyframe | text
    shorts: int = 2
    max_clips: int | None = None  # how many clips get AI footage at most; None = the profile's or the setting's limit


class AIVideoOut(BaseModel):
    done: bool
    summary: dict = Field(default_factory=dict)


def manifest_path(run_id: str):
    return run_dir(run_id) / "ai_video" / "manifest.json"


def _safe(key: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", key)


def _prompt(subject: str, context: str) -> str:
    st = get_settings()
    subject = re.sub(r"\s+", " ", subject).strip()[:400]
    return f"{subject} Setting: {context}. Style: {st.video_gen_style}".strip()


def plan_clips(p: AIVideoIn) -> dict[str, dict]:
    """One entry per clip: long-form scenes (longer scenes get up to three clips so
    they don't need heavy slow-motion) and, if enabled, the Shorts' lines."""
    st = get_settings()
    _, prof = vg.get_profile(p.profile)
    native = prof["frames"] / prof["fps"]
    sb = load_json(p.storyboard_path)
    vm = {s["id"]: s for s in load_json(p.voice_manifest_path)["scenes"]}
    script = load_json(p.script_path)
    title = script.get("title") or sb.get("title") or ""
    start = p.start_from or st.video_gen_start_from
    clips: dict[str, dict] = {}
    for i, sc in enumerate(sb["scenes"]):
        dur = vm[sc["id"]]["duration"]
        vtype = sc["visual"].get("type", "")
        subject = sc["text"] or sc.get("section") or sc["visual"].get("title") or title
        ctx = f"{title}{' / ' + sc['section'] if sc.get('section') else ''}"
        use_image = start == "keyframe" or (start == "auto" and vtype in vg.PICTURE_SCENES)
        image = p.keyframes[i] if use_image and i < len(p.keyframes) else None
        n = max(1, min(3, math.ceil(dur / (native * 1.6))))
        for j in range(n):
            key = f"{sc['id']}#{j}"
            clips[key] = {"kind": "long", "scene_id": sc["id"], "part": j, "prompt": _prompt(subject, ctx), "image": image if j == 0 else None,
                          "vertical": False, "seed": 1000 + i * 10 + j, "state": "pending", "attempts": 0, "vtype": vtype}
    if st.video_gen_ai_shorts:
        facts = {f["id"]: f for f in load_json(p.verified_path)["facts"]} if p.verified_path else {}
        beats = {fid: b["text"] for s in script["sections"] for b in s["beats"] for fid in b.get("fact_ids", [])}
        for k, plan in enumerate(script.get("shorts", [])[: p.shorts]):
            lines = [("hook", plan.get("hook", ""))] + [(f"fact:{f}", beats.get(f) or facts.get(f, {}).get("narration") or facts.get(f, {}).get("claim", ""))
                                                       for f in plan.get("fact_ids", [])] + [("payoff", plan.get("payoff", ""))]
            for li, (name, text) in enumerate(lines):
                if not text:
                    continue
                key = f"short{k + 1}:{name}"
                clips[key] = {"kind": "short", "scene_id": key, "part": 0, "prompt": _prompt(text, f"{title}, vertical framing"), "image": None,
                              "vertical": True, "seed": 5000 + k * 50 + li, "state": "pending", "attempts": 0}
    return clips


# ----------------------------------------------------------------------------- what the budget covers
# Decided before anything is sent, so a short budget doesn't simply run out partway through the
# video (AI footage for the first scenes, motion graphics for the end and every Short).
def _spread(n: int) -> list[int]:
    """0..n-1 in an order whose every prefix is spread evenly through the range:
    the first, the middle, then the quarters, the eighths, ..."""
    order, seen, j = [], set(), 0
    while len(order) < n and j < 8 * n + 8:
        f, half, k = 0.0, 0.5, j  # j-th term of the base-2 van der Corput sequence: 0, 1/2, 1/4, 3/4, 1/8, ...
        while k:
            f, k, half = f + half * (k & 1), k >> 1, half / 2
        i = int(f * n)
        if i not in seen:
            seen.add(i)
            order.append(i)
        j += 1
    return order + [i for i in range(n) if i not in seen]


def clip_limit(prof: dict, override: int | None = None) -> int:
    """How many clips of a run may get AI footage (0 = no limit): the run's own choice, else the
    profile's `max_clips` (the budget profiles: the key scenes), else CREATOR_OS_VIDEO_GEN_MAX_AI_CLIPS."""
    if override is not None and int(override) >= 0:
        return int(override)
    if prof.get("max_clips") is not None:
        return max(0, int(prof["max_clips"]))
    return max(0, get_settings().video_gen_max_ai_clips)


def choose_within_budget(clips: dict[str, dict], est_clip: float, budget: float, limit: int = 0) -> list[str]:
    """The clips to make with AI, in the order to send them. Each scene and each Short gets all of
    its clips or none. First the scenes where the footage is the picture (not data scenes, which
    draw their chart over it), then whole Shorts, then data scenes. Within each group the picks
    are spread through the video instead of taken from the start. `limit` (0 = none) caps the
    number of clips as well as the budget does."""
    if est_clip <= 0 and not limit:
        return list(clips)
    units: dict[str, list[str]] = {}
    tier: dict[str, int] = {}
    for key, c in clips.items():
        unit = key.split(":")[0] if c["kind"] == "short" else c["scene_id"]
        units.setdefault(unit, []).append(key)
        tier[unit] = 1 if c["kind"] == "short" else 2 if c.get("vtype") in DATA_SCENES else 0
    slots = int(budget / est_clip + 1e-9) if est_clip > 0 else len(clips)  # whole clips the budget covers
    if limit:
        slots = min(slots, limit)
    chosen: list[str] = []
    for t in (0, 1, 2):
        group = [keys for u, keys in units.items() if tier[u] == t]  # timeline order (Shorts in their own order)
        for i in (range(len(group)) if t == 1 else _spread(len(group))):
            if len(group[i]) <= slots:
                chosen += group[i]
                slots -= len(group[i])
    return chosen


def _plan(m: dict) -> None:
    """Mark the clips the budget can't cover as motion graphics before any job is sent, and give
    the rest their sending order. Paid calls switched off means no clip is planned, so the GPU
    (or an hourly machine) is never contacted."""
    st = get_settings()
    _, prof = vg.get_profile(m["profile"])
    est_clip = _clip_usd(m, _billable_s(m, prof["est_gpu_s_per_clip"]))
    limit = int(m.get("max_clips") or 0)
    try:
        prov = _provider(m)
        set_up = prov.configured()[0]
    except vg.ComputeUnavailable:
        set_up = False
    if not set_up:  # no GPU to ask: the pass reports why and falls back
        chosen, why = list(m["clips"]), ""
    elif est_clip <= 0:  # free (the stand-in GPU): only the clip limit applies
        chosen = choose_within_budget(m["clips"], 0.0, 0.0, limit)
        why = _limit_note(limit, len(chosen), len(m["clips"]))
    else:
        try:
            costs.check_paid_call(est_clip)
        except (costs.PaidCallsDisabled, costs.BudgetExceeded) as e:
            chosen, why = [], f"{e} The AI scenes used motion graphics instead."
        else:
            limits = [("Per-video GPU cap", st.video_gen_max_usd_per_video, m.get("spent_usd", 0.0)),
                      ("Monthly GPU budget", st.video_gen_monthly_budget_usd, costs.gpu_spent_this_month()),
                      ("Daily budget", st.daily_budget_usd, costs.spent_today()),
                      ("Monthly budget", st.monthly_budget_usd, costs.spent_this_month())]
            label, cap, spent = min(limits, key=lambda x: x[1] - x[2])
            by_budget = choose_within_budget(m["clips"], est_clip, max(0.0, cap - spent))
            chosen = choose_within_budget(m["clips"], est_clip, max(0.0, cap - spent), limit)
            if limit and len(chosen) < len(by_budget):
                why = _limit_note(limit, len(chosen), len(m["clips"]))
            else:
                why = (f"{label} ${cap:.2f} covers about {len(chosen)} of {len(m['clips'])} AI clips at about ${est_clip:.2f} each: "
                       "AI footage went to picture scenes first, then whole Shorts, then data scenes, spread through the video.")
    order = {k: i for i, k in enumerate(chosen)}
    for key, c in m["clips"].items():
        if key in order:
            c["order"] = order[key]
        else:
            c.update(state="skipped", error=why)
    m["planned"] = len(chosen)
    if len(chosen) < len(m["clips"]):
        _note(m, why)


def _limit_note(limit: int, chosen: int, total: int) -> str:
    if not limit or chosen >= total:
        return ""
    return (f"Key scenes only: {chosen} of {total} clips got AI footage (limit {limit} a video). Picture scenes came first, "
            "then whole Shorts, then data scenes, spread through the video; the rest used motion graphics.")


def rough_clip_count(script_words: int, shorts: int, profile: str | None = None, max_clips: int | None = None,
                     limited: bool = True) -> int:
    """Pre-run planning figure (the real plan needs the storyboard): narration at about
    150 words a minute, one clip per 1.6x the model's native clip length, plus about five
    lines per Short when AI Shorts are on. With `limited`, capped at the run's clip limit."""
    _, prof = vg.get_profile(profile)
    native = prof["frames"] / prof["fps"]
    long_clips = math.ceil(script_words / 150 * 60 / (native * 1.6))
    n = long_clips + (5 * shorts if get_settings().video_gen_ai_shorts else 0)
    lim = clip_limit(prof, max_clips) if limited else 0
    return min(n, lim) if lim else n


def _now() -> datetime:
    return utcnow()


def _iso(d: datetime) -> str:
    return d.isoformat()


def _summary(m: dict, run_id: str) -> dict:
    done = {k: c for k, c in m["clips"].items() if c["state"] == "done"}
    by_scene: dict[str, list[str]] = {}
    for k, c in sorted(done.items(), key=lambda kv: (kv[1]["scene_id"], kv[1]["part"])):
        by_scene.setdefault(c["scene_id"], []).append(c["path"])
    fallbacks = [{"clip": k, "reason": c.get("error") or c["state"]} for k, c in m["clips"].items() if c["state"] != "done"]
    long_total = len({c["scene_id"] for c in m["clips"].values() if c["kind"] == "long"})
    long_ai = len({c["scene_id"] for c in done.values() if c["kind"] == "long"})
    return {"enabled": True, "profile": m["profile"], "provider": m["provider"], "model": m.get("model"), "clips": by_scene,
            "used": len(done), "total": len(m["clips"]), "planned": m.get("planned", len(m["clips"])),
            "long_scenes_ai": long_ai, "long_scenes": long_total,
            "fallbacks": fallbacks, "usd": round(m.get("spent_usd", 0.0), 4), "gpu_seconds": round(m.get("gpu_seconds", 0.0), 1),
            "machine_seconds": round(m.get("machine_seconds", 0.0), 1),
            "notes": m.get("notes", []), "overlay": get_settings().video_gen_overlay, "run_id": run_id}


def _note(m: dict, reason: str) -> None:
    if reason not in m["notes"]:
        m["notes"].append(reason)


def _fallback_all(m: dict, reason: str) -> None:
    """The GPU can't be used at all: every clip not finished yet uses motion graphics."""
    for c in m["clips"].values():
        if c["state"] in ACTIVE:
            c["state"], c["error"] = "skipped", reason
    _note(m, reason)


def _stop_sending(m: dict, reason: str) -> None:
    """Send nothing more: clips not sent yet use motion graphics. Clips already on the GPU are
    being paid for, so they stay in flight and are still collected and charged."""
    for c in m["clips"].values():
        if c["state"] == "pending":
            c["state"], c["error"] = "skipped", reason
    _note(m, reason)


def _provider(m: dict) -> vg.Provider:
    """The run's provider, on the endpoint or machine its profile runs on (a profile may have its own)."""
    return vg.get_provider(m["provider"] if m["provider"] != "none" else None, endpoint=m.get("endpoint_id") or None,
                           profile=m["profile"])


def _clip_usd(m: dict, gpu_s: float) -> float:
    if m["provider"] == "mock":
        return 0.0
    return gpu_s * float(m.get("usd_per_hour") or get_settings().video_gen_usd_per_hour) / 3600.0


def _billable_s(m: dict, gpu_s: float, delay_s: float = 0.0) -> float:
    """Seconds the provider bills for one job. RunPod Serverless bills a worker from its start,
    so the cold start (inside RunPod's delayTime) and the idle window after the job count as well
    as the run itself. delayTime also includes time waiting in the queue, which RunPod doesn't
    bill, so this errs on the high side: the caps stop a little early rather than late."""
    if gpu_s <= 0 and delay_s <= 0:
        return 0.0
    if m["provider"] == "runpod_serverless":
        return gpu_s + delay_s + get_settings().video_gen_serverless_idle_s
    return gpu_s


def _charge(m: dict, c: dict, gpu_s: float, run_id: str, delay_s: float = 0.0) -> None:
    billed = _billable_s(m, gpu_s, delay_s)
    if billed <= 0:
        return
    # An hourly machine the app starts is charged for its running time instead (vg.accrue_machine_time).
    usd = 0.0 if m.get("billing") == "uptime" else _clip_usd(m, billed)
    m["spent_usd"] = m.get("spent_usd", 0.0) + usd
    m["gpu_seconds"] = m.get("gpu_seconds", 0.0) + gpu_s
    c["gpu_s"] = c.get("gpu_s", 0.0) + gpu_s
    costs.record(f"gpu:{m['provider']}", m.get("model", ""),
                 {"gpu_seconds": round(gpu_s, 2), "billed_seconds": round(billed, 2), "clip": c["scene_id"]}, usd, run_id=run_id)


def _ran_s(c: dict, now: datetime) -> float:
    """How long a job we stop ourselves has been running (counted from the check before it was
    first seen running, so it errs on the high side). 0 if it was never seen running."""
    since = c.get("running_since")
    return max(0.0, (now - datetime.fromisoformat(since)).total_seconds()) if since else 0.0


def _cancel_in_flight(prov, m: dict, c: dict, run_id: str, now: datetime) -> None:
    """Cancel a job still on the GPU and charge the time it ran (the provider bills it)."""
    if prov is not None:
        prov.cancel(c["job_id"])
    _charge(m, c, _ran_s(c, now), run_id, c.get("delay_s", 0.0))


class AIVideoAgent(Agent[AIVideoIn, AIVideoOut]):
    name = "ai_video"
    responsibility = "Generate AI footage for each scene and Short on a rented GPU, within the cost and time limits; fall back to motion graphics per scene."
    system_prompt = "Footage must match the narration and contain no text, logos or watermarks. Never exceed the per-video or monthly GPU budget."
    input_model, output_model = AIVideoIn, AIVideoOut
    permissions = frozenset({"image_gen", "spend"})
    max_attempts = 1  # a pass is cheap to repeat: the orchestrator calls it again
    timeout_s = 1800

    def execute(self, p: AIVideoIn, run_id: str) -> AIVideoOut:
        st = get_settings()
        path = manifest_path(run_id)
        if path.exists():
            m = load_json(path)
        else:
            pname, prof = vg.get_profile(p.profile)
            m = {"profile": pname, "model": prof["model"], "provider": vg.provider_name(pname), "created_at": _iso(_now()),
                 "endpoint_id": prof.get("endpoint_id", ""), "usd_per_hour": vg.profile_usd_per_hour(prof),
                 "max_clips": clip_limit(prof, p.max_clips), "stop_when_done": prof.get("machine") == "pod",
                 "deadline": _iso(_now() + timedelta(minutes=st.video_gen_max_minutes_per_video)), "clips": plan_clips(p),
                 "spent_usd": 0.0, "gpu_seconds": 0.0, "notes": [], "final": False}
            est = costs.estimate_ai_video_cost(min(len(m["clips"]), m["max_clips"] or len(m["clips"])), pname)
            m["estimate"] = est
            _plan(m)
            save_json(path, m)
        if m.get("final"):
            return AIVideoOut(done=True, summary=_summary(m, run_id))
        if any(c["state"] in ACTIVE for c in m["clips"].values()):  # nothing planned: never contact the GPU
            try:
                self._advance(m, run_id)
            finally:
                save_json(path, m)
        if any(c["state"] in ACTIVE for c in m["clips"].values()):
            return AIVideoOut(done=False, summary={"waiting": sum(c["state"] in ACTIVE for c in m["clips"].values()), "total": len(m["clips"])})
        m["final"] = True
        save_json(path, m)
        if m.get("stop_when_done") and m.get("billing") == "uptime":
            vg.request_stop_when_done()  # a rented machine is deleted once no run has clips on it, not after the idle wait
        if any(c["state"] == "done" for c in m["clips"].values()):
            _, prof = vg.get_profile(m["profile"])
            with session() as s:
                s.add(Asset(run_id=run_id, kind="video", path=str(run_dir(run_id) / "ai_video" / "clips"), provider=f"ai_video:{m['model']}",
                            license=dict(prof["license"]), meta={"profile": m["profile"], "gpu_provider": m["provider"]}))
        return AIVideoOut(done=True, summary=_summary(m, run_id))

    # ------------------------------------------------------------------ one pass
    def _advance(self, m: dict, run_id: str) -> None:
        st = get_settings()
        now = _now()
        try:
            prov = _provider(m)
            ok, why = prov.configured()
            if not ok:
                raise vg.ComputeUnavailable(why)
            m["billing"] = prov.billing
            self._add_machine_time(m, run_id)
            prov.ensure_started()
            prov.health()
            m.pop("gpu_unavailable_since", None)
        except vg.ComputeUnavailable as e:
            since = datetime.fromisoformat(m.setdefault("gpu_unavailable_since", _iso(now)))
            _, prof = vg.get_profile(m["profile"])
            wait = max(st.video_gen_wait_for_gpu_minutes, int(prof.get("boot_minutes") or 0))  # a rented machine needs time to boot
            if now - since >= timedelta(minutes=wait) or m["provider"] == "none":
                _fallback_all(m, f"GPU unavailable, used motion graphics: {e}")
            else:
                m["waiting_reason"] = f"Waiting for the GPU: {e}"
            return
        vg.touch_active()
        clips_dir = run_dir(run_id) / "ai_video" / "clips"
        # 1) check jobs in flight. This runs before the time limit, so clips that finished are kept.
        for key, c in m["clips"].items():
            if c["state"] != "submitted":
                continue
            try:
                js = prov.status(c["job_id"])
            except vg.VideoGenError as e:
                if not e.retryable:
                    self._failed(m, c, str(e))
                continue  # temporary error: check again next pass
            if js.delay_seconds:
                c["delay_s"] = js.delay_seconds
            if js.state == "running" and not c.get("running_since"):
                c["running_since"] = c.get("checked_at") or c["submitted_at"]
            c["checked_at"] = _iso(now)
            if js.state == "completed":
                try:
                    out = prov.fetch(c["job_id"], js, clips_dir / f"{_safe(key)}.mp4")
                except vg.VideoGenError as e:
                    _charge(m, c, js.gpu_seconds, run_id, js.delay_seconds)
                    self._failed(m, c, str(e))
                    continue
                _charge(m, c, js.gpu_seconds, run_id, js.delay_seconds)
                c.update(state="done", path=str(out), error="")
            elif js.state in ("failed", "cancelled"):
                _charge(m, c, js.gpu_seconds, run_id, js.delay_seconds)
                self._failed(m, c, js.error or js.state)
            elif (now - datetime.fromisoformat(c["submitted_at"])).total_seconds() > st.video_gen_clip_timeout_s:
                _cancel_in_flight(prov, m, c, run_id, now)
                self._failed(m, c, f"timed out after {st.video_gen_clip_timeout_s}s")
        if now > datetime.fromisoformat(m["deadline"]):
            reason = f"Time limit of {st.video_gen_max_minutes_per_video} minutes reached; the rest used motion graphics."
            for c in m["clips"].values():
                if c["state"] == "submitted":
                    _cancel_in_flight(prov, m, c, run_id, now)
                    c.update(state="skipped", error=reason)
            _fallback_all(m, reason)
            return
        # 2) submit more, within the parallel and cost limits
        _, prof = vg.get_profile(m["profile"])
        est_clip = _clip_usd(m, _billable_s(m, prof["est_gpu_s_per_clip"]))
        in_flight = sum(c["state"] == "submitted" for c in m["clips"].values())
        for key, c in sorted(m["clips"].items(), key=lambda kv: kv[1].get("order", 0)):  # the plan's order
            if c["state"] != "pending" or in_flight >= st.video_gen_max_parallel_jobs:
                continue
            reason = self._budget_refusal(m, est_clip, in_flight)
            if reason:
                _stop_sending(m, reason)
                return
            try:
                spec = vg.clip_spec(prof, c["prompt"], st.video_gen_negative, c["vertical"], c.get("image"), c["seed"])
                c["job_id"] = prov.submit(spec)
            except vg.VideoGenError as e:
                if not e.retryable:  # bad key or rejected request: no new clip will work
                    _stop_sending(m, f"GPU provider refused the job, used motion graphics: {e}")
                    return
                self._failed(m, c, str(e))
                continue
            except (OSError, ValueError) as e:  # e.g. unreadable start image
                c.update(state="failed", error=f"could not prepare the clip: {e}")
                continue
            c.update(state="submitted", submitted_at=_iso(_now()), attempts=c["attempts"] + 1,
                     running_since=None, checked_at=None, delay_s=0.0)  # a retry is a new job: its own timings
            in_flight += 1

    def _budget_refusal(self, m: dict, est_clip: float, in_flight: int) -> str | None:
        st = get_settings()
        if est_clip <= 0:
            return None
        committed = m["spent_usd"] + in_flight * est_clip
        if committed + est_clip > st.video_gen_max_usd_per_video:
            return f"Per-video GPU cap ${st.video_gen_max_usd_per_video:.2f} reached; the remaining scenes used motion graphics."
        if costs.gpu_spent_this_month() + in_flight * est_clip + est_clip > st.video_gen_monthly_budget_usd:
            return f"Monthly GPU budget ${st.video_gen_monthly_budget_usd:.2f} reached; the remaining scenes used motion graphics."
        try:
            costs.check_paid_call(est_clip + in_flight * est_clip)
        except (costs.PaidCallsDisabled, costs.BudgetExceeded) as e:
            return f"{e} The AI scenes used motion graphics instead."
        return None

    def _failed(self, m: dict, c: dict, err: str) -> None:
        if err.lower().startswith("bad input"):  # the worker says this request can never work: don't pay to retry it
            c.update(state="failed", error=err)
        elif c["attempts"] <= get_settings().video_gen_clip_retries:
            c.update(state="pending", error=err)  # retried on this or the next pass
        else:
            c.update(state="failed", error=f"failed after {c['attempts']} attempts: {err}")

    def _add_machine_time(self, m: dict, run_id: str) -> None:
        """An hourly machine the app starts and stops: charge its running time since the last
        charge to this run, so the per-video cap sees it (booting and idle time included)."""
        if m.get("billing") != "uptime":
            return
        secs, usd = vg.accrue_machine_time(run_id, min_seconds=60)
        m["machine_seconds"] = m.get("machine_seconds", 0.0) + secs
        m["spent_usd"] = m.get("spent_usd", 0.0) + usd


def clips_in_flight(run_id: str) -> bool:
    """True while this run has clip jobs on the GPU. Never raises (a manifest being written reads as no)."""
    path = manifest_path(run_id)
    try:
        m = load_json(path) if path.exists() else {}
    except (OSError, ValueError):
        return False
    return not m.get("final") and any(c.get("state") == "submitted" for c in m.get("clips", {}).values())


def cancel_run(run_id: str) -> int:
    """Cancel this run's clip jobs that are still in flight. Best effort; returns the count."""
    path = manifest_path(run_id)
    if not path.exists():
        return 0
    m = load_json(path)
    n = 0
    try:
        prov = _provider(m)
    except vg.ComputeUnavailable:
        prov = None
    now = _now()
    for c in m["clips"].values():
        if c["state"] in ACTIVE:
            if c["state"] == "submitted":
                _cancel_in_flight(prov, m, c, run_id, now)  # charged for the time it ran, even if the cancel can't be sent
                n += 1 if prov else 0
            c.update(state="cancelled", error="run cancelled")
    m["final"] = True
    save_json(path, m)
    return n
