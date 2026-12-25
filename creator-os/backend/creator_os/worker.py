"""Persistent run queue + scheduler.

* Runs are rows in the `runs` table. One worker thread executes them one at a
  time (rendering is CPU-bound). Requests are queued, not lost, if the server
  restarts; on startup, runs that were `running` when the process died are
  re-queued and resume from their last LangGraph checkpoint.
* The scheduler (APScheduler) creates runs and housekeeping jobs on a
  configurable schedule. It is OFF until the owner enables it, because the spec
  requires owner approval of channel strategy before autonomous operation."""
from __future__ import annotations

import threading
import time

from .config import apply_default_visuals, apply_episode_format
from .db import Run, Setting, session, utcnow
from .logging_setup import get_logger

log = get_logger("worker")

DEFAULT_SCHEDULE = {
    "enabled": False,
    "jobs": {
        "long_form_production": {"cron": "0 6 * * mon,thu", "description": "Produce a long-form video + Shorts (twice weekly)", "active": True},
        "analytics": {"cron": "0 5 * * *", "description": "Collect YouTube analytics (daily)", "active": True},
        "growth_review": {"cron": "0 7 * * mon", "description": "Weekly growth recommendations", "active": True},
        "topic_discovery": {"cron": "0 4 * * *", "description": "Daily topic and trend research (needs Phase 2 agents)", "active": False},
        "competitor_analysis": {"cron": "0 4 * * sun", "description": "Weekly competitor analysis (Phase 2)", "active": False},
        "shorts_daily": {"cron": "0 12 * * *", "description": "Daily Shorts publishing from the approved backlog (Phase 4)", "active": False},
        "niche_reassessment": {"cron": "0 3 1 * *", "description": "Monthly niche reassessment (Phase 2)", "active": False},
    },
}


def get_schedule() -> dict:
    with session() as s:
        rec = s.get(Setting, "schedule")
        return rec.value if rec else DEFAULT_SCHEDULE


def set_schedule(value: dict) -> dict:
    with session() as s:
        rec = s.get(Setting, "schedule")
        if rec:
            rec.value = value
        else:
            s.add(Setting(key="schedule", value=value))
    reload_scheduler()
    return value


class Worker:
    def __init__(self):
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.current: str | None = None
        self._gpu_thread: threading.Thread | None = None

    def start(self):
        self.recover()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="run-worker")
        self._thread.start()
        # Runs waiting on rented-GPU clips free the run worker (status awaiting_gpu); this light poller
        # re-queues them so they check their jobs again, and stops an idle hourly GPU machine.
        self._gpu_thread = threading.Thread(target=self._gpu_loop, daemon=True, name="gpu-poller")
        self._gpu_thread.start()

    def stop(self):
        self._stop.set()

    @staticmethod
    def recover():
        with session() as s:
            for r in s.query(Run).filter(Run.status == "running"):
                log.warning("recovering interrupted run", extra={"data": {"run_id": r.id}})
                r.status, r.params = "queued", {**r.params, "_resume": True}
        Worker.requeue_gpu_waits(min_age_s=0)

    @staticmethod
    def requeue_gpu_waits(min_age_s: float | None = None) -> list[str]:
        """Re-queue runs in `awaiting_gpu` that have waited at least `min_age_s` (default: the poll
        interval). They resume from their checkpoint; the AI clips step reads its manifest, so jobs
        already submitted are polled, never submitted (or paid for) twice."""
        from datetime import timedelta

        from .config import get_settings

        age = get_settings().video_gen_poll_seconds if min_age_s is None else min_age_s
        cutoff = utcnow() - timedelta(seconds=age)
        out = []
        with session() as s:
            for r in s.query(Run).filter(Run.status == "awaiting_gpu"):
                upd = r.updated_at
                if upd is not None and upd.tzinfo is None and cutoff.tzinfo is not None:
                    upd = upd.replace(tzinfo=cutoff.tzinfo)
                if upd is None or upd <= cutoff:
                    r.status, r.params, r.updated_at = "queued", {**r.params, "_resume": True}, utcnow()
                    out.append(r.id)
        return out

    @staticmethod
    def gpu_tick() -> None:
        """One poller pass: re-queue runs waiting on the GPU, keep an app-managed pod's own stop
        time ahead while a run has clips on it, and stop an idle hourly machine."""
        from .providers import video_gen

        Worker.requeue_gpu_waits()
        with session() as s:
            busy = s.query(Run).filter(Run.status.in_(["awaiting_gpu", "running"])).count() > 0
            # paused runs are left out: their clips aren't collected until you resume, so they don't keep the pod on
            ai_runs = [r.id for r in s.query(Run).filter(Run.status.in_(["queued", "running", "awaiting_gpu"]))
                       if (r.params or {}).get("visuals") == "ai_video"]
        clips_busy = False
        if ai_runs:
            from .agents.ai_video import clips_in_flight

            clips_busy = any(clips_in_flight(rid) for rid in ai_runs)
            if clips_busy:
                video_gen.keep_pod_alive()
        # A rented machine (budget profiles) is deleted as soon as no run has clips on it; others after the idle window.
        video_gen.stop_if_idle(busy, clips_busy)

    def _gpu_loop(self):
        from .config import get_settings

        while not self._stop.is_set():
            try:
                self.gpu_tick()
            except Exception as e:  # the poller must never take the app down
                log.warning("gpu poller error", extra={"data": {"error": str(e)[:300]}})
            self._stop.wait(max(5, get_settings().video_gen_poll_seconds))

    def enqueue(self, params: dict) -> str:
        params = apply_episode_format(apply_default_visuals(params))
        with session() as s:
            r = Run(params=params, status="queued")
            s.add(r)
            s.flush()
            return r.id

    @staticmethod
    def requeue_after_limits(now=None) -> list[str]:
        """Runs paused by a plan's usage limit go back in the queue once their reset time has passed."""
        from datetime import datetime

        now = now or utcnow().replace(tzinfo=None)
        out = []
        with session() as s:
            for r in s.query(Run).filter(Run.status == "paused"):
                p = r.params or {}
                if p.get("_resume_after") and datetime.fromisoformat(p["_resume_after"]) <= now:
                    r.status, r.error, r.control = "queued", None, ""
                    r.params = {**{k: v for k, v in p.items() if k != "_resume_after"}, "_resume": True}
                    out.append(r.id)
        if out:
            log.info("resuming runs after a usage limit", extra={"data": {"runs": out}})
        return out

    def _next(self):
        with session() as s:
            r = s.query(Run).filter(Run.status == "queued").order_by(Run.created_at).first()
            if not r:
                return None, None
            resume = bool(r.params.get("_resume"))
            r.status, r.updated_at = "running", utcnow()
            return r.id, resume

    def _loop(self):
        from .orchestrator import graph as orch

        while not self._stop.is_set():
            run_id, resume = self._next()
            if not run_id:
                if time.monotonic() - getattr(self, "_limits_checked", 0) > 60:
                    self._limits_checked = time.monotonic()
                    try:
                        self.requeue_after_limits()
                    except Exception as e:  # noqa: BLE001 - never stop the worker
                        log.warning("usage-limit check failed", extra={"data": {"error": str(e)[:300]}})
                time.sleep(2)
                continue
            self.current = run_id
            try:
                orch.execute(run_id, fresh=not resume)
            finally:
                self.current = None


worker = Worker()
_scheduler = None


def _job(name: str):
    def fn():
        log.info("scheduled job", extra={"data": {"job": name}})
        if name == "long_form_production":
            worker.enqueue({"source": "scheduler"})
        elif name == "analytics":
            from .agents.distribution import AnalyticsAgent

            AnalyticsAgent().run({}, "scheduler")
        elif name == "growth_review":
            from .agents.distribution import GrowthOptimizationAgent

            GrowthOptimizationAgent().run({}, "scheduler")

    return fn


def reload_scheduler():
    global _scheduler
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger

    if _scheduler:
        _scheduler.shutdown(wait=False)
        _scheduler = None
    sch = get_schedule()
    if not sch.get("enabled"):
        return
    _scheduler = BackgroundScheduler(timezone="UTC")
    for name, job in sch["jobs"].items():
        if job.get("active"):
            _scheduler.add_job(_job(name), CronTrigger.from_crontab(job["cron"]), id=name, replace_existing=True, max_instances=1, coalesce=True)
    _scheduler.start()
