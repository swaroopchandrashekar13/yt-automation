"""Agent base class.

Every agent declares: a unique responsibility, typed input and output schemas,
system instructions, tool permissions, a retry strategy and a timeout. Every
invocation is written to the agent_runs table (execution log + tracing), and
agents have a small persistent memory (key/value in the settings table)."""
from __future__ import annotations

import concurrent.futures
import time
import traceback
from typing import ClassVar, Generic, TypeVar

from pydantic import BaseModel

from ..costs import BudgetExceeded, PaidCallsDisabled
from ..db import AgentRun, Setting, session, utcnow
from ..logging_setup import agent_ctx, get_logger, run_ctx

In = TypeVar("In", bound=BaseModel)
Out = TypeVar("Out", bound=BaseModel)

# Permissions an agent may hold. Anything not granted is refused by `require()`.
PERMISSIONS = {
    "llm",  # call language models (free chain; paid only if globally enabled)
    "web_research",  # read public sources
    "youtube_read",  # read-only YouTube Data API
    "youtube_publish",  # upload / schedule (still gated by owner approval)
    "tts",
    "image_gen",
    "render",  # run ffmpeg / local rendering
    "spend",  # may trigger paid calls (still gated by budget)
    "db_write",
}


class AgentError(RuntimeError):
    pass


class PermissionDenied(AgentError):
    pass


class NonRetryable(AgentError):
    """Raise for failures that a retry cannot fix (bad input, policy rejection)."""


class Agent(Generic[In, Out]):
    name: ClassVar[str]
    responsibility: ClassVar[str]
    system_prompt: ClassVar[str] = ""
    input_model: ClassVar[type[BaseModel]]
    output_model: ClassVar[type[BaseModel]]
    permissions: ClassVar[frozenset[str]] = frozenset()
    max_attempts: ClassVar[int] = 3
    backoff_s: ClassVar[float] = 2.0
    timeout_s: ClassVar[float] = 900.0

    def __init__(self) -> None:
        self.log = get_logger(f"agent.{self.name}")
        self._provider_calls: list[dict] = []

    # ---- permissions & memory ----------------------------------------------
    def require(self, perm: str) -> None:
        if perm not in self.permissions:
            raise PermissionDenied(f"{self.name} lacks permission '{perm}'")

    def note_call(self, **info) -> None:
        self._provider_calls.append(info)

    def remember(self, key: str, value) -> None:
        k = f"memory:{self.name}:{key}"
        with session() as s:
            rec = s.get(Setting, k)
            if rec:
                rec.value = {"v": value}
            else:
                s.add(Setting(key=k, value={"v": value}))

    def recall(self, key: str, default=None):
        with session() as s:
            rec = s.get(Setting, f"memory:{self.name}:{key}")
            return rec.value.get("v", default) if rec else default

    # ---- execution -----------------------------------------------------------
    def execute(self, payload: In, run_id: str) -> Out:  # pragma: no cover - interface
        raise NotImplementedError

    def run(self, payload: In | dict, run_id: str) -> Out:
        if isinstance(payload, dict):
            payload = self.input_model.model_validate(payload)
        last_err: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            self._provider_calls = []
            t0 = time.monotonic()
            with session() as s:
                rec = AgentRun(run_id=run_id, agent=self.name, status="running", attempt=attempt, input=_safe_dump(payload))
                s.add(rec)
                s.flush()
                rec_id = rec.id
            tok_r, tok_a = run_ctx.set(run_id), agent_ctx.set(self.name)
            try:
                self.log.info("agent started", extra={"data": {"attempt": attempt}})
                ex = concurrent.futures.ThreadPoolExecutor(max_workers=1)
                try:
                    fut = ex.submit(self._ctx_execute, payload, run_id)
                    out = fut.result(timeout=self.timeout_s)
                finally:
                    ex.shutdown(wait=False)  # a timed-out call must not block the run; its thread is abandoned
                out = self.output_model.model_validate(out)
                self._finish(rec_id, "succeeded", t0, output=_safe_dump(out))
                self.log.info("agent succeeded", extra={"data": {"seconds": round(time.monotonic() - t0, 2)}})
                return out
            except (NonRetryable, PermissionDenied, BudgetExceeded, PaidCallsDisabled) as e:
                self._finish(rec_id, "failed", t0, error=f"{type(e).__name__}: {e}")
                raise
            except concurrent.futures.TimeoutError:
                last_err = AgentError(f"{self.name} timed out after {self.timeout_s}s")
                self._finish(rec_id, "failed", t0, error=str(last_err))
            except Exception as e:  # retryable
                last_err = e
                self._finish(rec_id, "failed", t0, error=f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=4)}")
                self.log.warning("agent attempt failed", extra={"data": {"attempt": attempt, "error": str(e)}})
            finally:
                run_ctx.reset(tok_r)
                agent_ctx.reset(tok_a)
            if attempt < self.max_attempts:
                time.sleep(self.backoff_s * (2 ** (attempt - 1)))
        raise AgentError(f"{self.name} failed after {self.max_attempts} attempts: {last_err}") from last_err

    def _ctx_execute(self, payload, run_id):
        run_ctx.set(run_id)
        agent_ctx.set(self.name)
        return self.execute(payload, run_id)

    def _finish(self, rec_id: str, status: str, t0: float, output: dict | None = None, error: str | None = None) -> None:
        with session() as s:
            rec = s.get(AgentRun, rec_id)
            rec.status = status
            rec.output = output or {}
            rec.error = error
            rec.provider_calls = self._provider_calls
            rec.finished_at = utcnow()
            rec.duration_s = round(time.monotonic() - t0, 3)

    @classmethod
    def describe(cls) -> dict:
        return {
            "name": cls.name,
            "responsibility": cls.responsibility,
            "permissions": sorted(cls.permissions),
            "max_attempts": cls.max_attempts,
            "timeout_s": cls.timeout_s,
            "input_schema": cls.input_model.model_json_schema(),
            "output_schema": cls.output_model.model_json_schema(),
            "system_prompt": cls.system_prompt,
        }


def _safe_dump(m: BaseModel) -> dict:
    d = m.model_dump(mode="json")
    # keep execution logs small
    s = str(d)
    return d if len(s) < 60_000 else {"_truncated": s[:60_000]}
