"""The `assistant` LLM provider: hand a pipeline step's language-model call to the
chat assistant you are signed in to (Claude Desktop, Claude Code, Codex/ChatGPT),
through the AI Creator OS MCP server.

How it works:
1. A pipeline step (research, fact-check, script, SEO) calls the LLM chain.
2. If an assistant is connected, this provider stores the request as an `llm_tasks`
   row and waits.
3. The assistant, following the MCP tools, picks it up with get_pending_llm_tasks,
   does the work in the chat (with web search where asked) and returns it with
   answer_llm_task, or declines it with decline_llm_task.
4. The step continues with that answer. If nobody answers within
   CREATOR_OS_ASSISTANT_TIMEOUT_S, the task expires and the chain falls back to the
   next provider (Gemini, offline composer, ...).

"Connected" means the MCP server called the API in the last
CREATOR_OS_ASSISTANT_PRESENCE_S seconds; an expired task clears it, so a closed chat
doesn't hold up every later step."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from ..agents.base import NonRetryable
from ..config import get_settings
from ..db import LlmTask, Run, Setting, session, utcnow
from ..logging_setup import agent_ctx, get_logger, run_ctx
from .llm import LLMProvider, LLMResult, parse_json

log = get_logger("llm.assistant")

PRESENCE_KEY = "assistant_presence"
POLL_S = 1.0

PURPOSE = {
    "research": "Research the topic with web search and return the research dossier as JSON (facts with cited sources).",
    "fact_check": "Check each claim with web search and return a verdict per claim id as JSON.",
    "scriptwriter": "Write the narration script as JSON, using only the verified facts given.",
    "seo": "Write an honest YouTube title, a two-sentence summary and tags as JSON.",
}


# ----------------------------------------------------------------------------- presence
def touch_presence(client: str = "mcp") -> None:
    with session() as s:
        rec = s.get(Setting, PRESENCE_KEY)
        value = {"last_seen": time.time(), "client": client[:80]}
        if rec:
            rec.value = value
        else:
            s.add(Setting(key=PRESENCE_KEY, value=value))


def clear_presence() -> None:
    with session() as s:
        rec = s.get(Setting, PRESENCE_KEY)
        if rec:
            rec.value = {**rec.value, "last_seen": 0}


def presence() -> dict:
    with session() as s:
        rec = s.get(Setting, PRESENCE_KEY)
        v = dict(rec.value) if rec else {}
    age = time.time() - float(v.get("last_seen") or 0)
    return {"connected": age <= get_settings().assistant_presence_s, "client": v.get("client"),
            "seconds_since_seen": round(age) if v.get("last_seen") else None}


# ----------------------------------------------------------------------------- task queue
def task_dict(t: LlmTask, full: bool = True) -> dict:
    d = {"task_id": t.id, "run_id": t.run_id, "agent": t.agent, "status": t.status,
         "purpose": PURPOSE.get(t.agent, f"Answer the {t.agent or 'pipeline'} step's request."),
         "needs_web_search": t.grounded, "reply_format": "json" if t.json_mode else "text", "complexity": t.complexity,
         "created_at": t.created_at, "expires_at": t.expires_at, "note": t.note or None}
    if full:
        d["instructions"] = t.system or None
        d["prompt"] = t.prompt
    return d


def list_tasks(status: str | None = "pending", run_id: str | None = None, limit: int = 20) -> list[dict]:
    with session() as s:
        q = s.query(LlmTask)
        if status:
            q = q.filter(LlmTask.status == status)
        if run_id:
            q = q.filter(LlmTask.run_id == run_id)
        return [task_dict(t) for t in q.order_by(LlmTask.created_at).limit(limit)]


class TaskStateError(RuntimeError):
    pass


class StopRequested(NonRetryable):
    """The owner paused or cancelled the run while a step waited for the chat. Not retried and not
    handed to the next provider; the orchestrator turns it into a pause or cancel."""


def answer_task(task_id: str, text: str, client: str = "mcp") -> dict:
    """Store the assistant's answer. Raises ValueError if a JSON reply doesn't parse."""
    with session() as s:
        t = s.get(LlmTask, task_id)
        if not t:
            raise KeyError(task_id)
        if t.status != "pending":
            raise TaskStateError(f"Task {task_id} is {t.status}, not pending; it can't be answered any more.")
        if not str(text or "").strip():
            raise ValueError("The answer is empty.")
        if t.json_mode:
            try:
                parse_json(text)
            except Exception as e:  # noqa: BLE001
                raise ValueError(f"The answer must be JSON for this task ({type(e).__name__}: {e}). Send only the JSON object.") from e
        t.status, t.answer, t.answered_by, t.answered_at = "answered", text, client[:80], utcnow()
        return task_dict(t, full=False)


def decline_task(task_id: str, reason: str, client: str = "mcp") -> dict:
    with session() as s:
        t = s.get(LlmTask, task_id)
        if not t:
            raise KeyError(task_id)
        if t.status != "pending":
            raise TaskStateError(f"Task {task_id} is {t.status}, not pending.")
        t.status, t.note, t.answered_by, t.answered_at = "declined", (reason or "declined")[:500], client[:80], utcnow()
        return task_dict(t, full=False)


# ----------------------------------------------------------------------------- provider
class AssistantProvider(LLMProvider):
    name = "assistant"
    supports_grounding = True  # the assistant is asked to use its own web search; it declines if it can't

    def available(self) -> bool:
        return presence()["connected"]

    def generate(self, prompt, system="", complexity="fast", json_mode=False, grounded=False):
        st = get_settings()
        run_id = run_ctx.get() or None
        with session() as s:
            t = LlmTask(run_id=run_id, agent=agent_ctx.get() or "", prompt=prompt, system=system or "", json_mode=json_mode,
                        grounded=grounded, complexity=complexity,
                        expires_at=datetime.now(timezone.utc) + timedelta(seconds=st.assistant_timeout_s))
            s.add(t)
            s.flush()
            task_id = t.id
        log.info("waiting for the chat assistant", extra={"data": {"task_id": task_id, "agent": agent_ctx.get()}})
        deadline = time.monotonic() + st.assistant_timeout_s
        while True:
            with session() as s:
                t = s.get(LlmTask, task_id)
                status, answer, by, note = t.status, t.answer, t.answered_by, t.note
                run = s.get(Run, run_id) if run_id else None
                cancelled = bool(run and run.control in ("cancel", "pause"))
                if status == "pending" and (cancelled or time.monotonic() >= deadline):
                    t.status = "cancelled" if cancelled else "expired"
                    status = t.status
            if status == "answered":
                return LLMResult(answer or "", self.name, by or "chat")
            if status == "declined":
                raise RuntimeError(f"The chat assistant declined: {note}")
            if status == "cancelled":
                raise StopRequested("The run was paused or cancelled while waiting for the chat assistant.")
            if status == "expired":
                clear_presence()  # don't make every later step wait for a chat that has gone away
                raise TimeoutError(f"No answer from the chat assistant within {st.assistant_timeout_s}s")
            time.sleep(POLL_S)
