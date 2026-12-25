"""A plan's usage limit pauses a run until the reset, then the worker resumes it."""
from datetime import datetime, timezone

from creator_os import usage_limit
from creator_os.db import Run, session
from creator_os.orchestrator import graph as orch
from creator_os.worker import Worker

MSG = "No LLM provider succeeded. claude_code: claude_code error: You've hit your 5-hour limit · resets 12:30pm (Asia/Kolkata)"


def test_reads_the_reset_time():
    now = datetime(2026, 12, 17, 4, 56, tzinfo=timezone.utc)  # 10:26 in India
    assert usage_limit.is_usage_limit(MSG) and not usage_limit.is_usage_limit("HTTP 500 from Gemini")
    assert usage_limit.resume_after(MSG, now) == datetime(2026, 12, 17, 7, 5)  # 12:30 IST + 5 min, in UTC
    night = datetime(2026, 12, 17, 21, 0, tzinfo=timezone.utc)  # 02:30 IST next day: "12:30pm" is later that day
    assert usage_limit.resume_after(MSG, night) == datetime(2026, 12, 18, 7, 5)
    assert usage_limit.resume_after("You've hit your limit · resets 1am (Asia/Kolkata)", now) == datetime(2026, 12, 17, 19, 35)
    assert usage_limit.resume_after("You've hit your weekly limit", now) == datetime(2026, 12, 17, 5, 56)  # no time named: an hour


def test_a_run_pauses_at_the_limit_and_resumes_after_it(monkeypatch):
    rid = orch.create_run({"topic_slug": "tacoma-narrows-flutter"})

    monkeypatch.setattr(orch, "_gate", lambda state, step: (_ for _ in ()).throw(RuntimeError(MSG)) if step == "research" else None)
    out = orch.execute(rid, fresh=True)
    assert out["status"] == "paused"
    with session() as s:
        r = s.get(Run, rid)
        assert r.status == "paused" and "resumes by itself" in r.error and r.params["_resume_after"]
        after = datetime.fromisoformat(r.params["_resume_after"])
    assert Worker.requeue_after_limits(now=after.replace(minute=0, hour=0)) == []  # not yet
    assert Worker.requeue_after_limits(now=after) == [rid]
    with session() as s:
        r = s.get(Run, rid)
        assert r.status == "queued" and r.params["_resume"] and "_resume_after" not in r.params and r.error is None
