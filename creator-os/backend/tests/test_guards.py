"""Cost guard, secrets store and the agent base class (retries, timeouts, logs)."""
import pytest
from pydantic import BaseModel

from creator_os import costs, secrets_store
from creator_os.agents.base import Agent, NonRetryable
from creator_os.config import reset_settings
from creator_os.db import AgentRun, SecretRecord, session


def test_paid_calls_disabled_by_default():
    costs.check_paid_call(0)  # free calls always pass
    with pytest.raises(costs.PaidCallsDisabled):
        costs.check_paid_call(0.01)


def test_budget_limits(monkeypatch):
    monkeypatch.setenv("CREATOR_OS_ALLOW_PAID_CALLS", "true")
    monkeypatch.setenv("CREATOR_OS_DAILY_BUDGET_USD", "1.0")
    monkeypatch.setenv("CREATOR_OS_MONTHLY_BUDGET_USD", "10.0")
    reset_settings()
    costs.check_paid_call(0.5)
    costs.record("gemini", "m", {}, 0.8)
    with pytest.raises(costs.BudgetExceeded):
        costs.check_paid_call(0.5)  # 0.8 + 0.5 > 1.0 daily
    assert costs.summary()["today_usd"] == pytest.approx(0.8)


def test_paid_allowed_but_no_budget_still_blocks(monkeypatch):
    monkeypatch.setenv("CREATOR_OS_ALLOW_PAID_CALLS", "true")
    reset_settings()
    with pytest.raises(costs.BudgetExceeded):
        costs.check_paid_call(0.01)


def test_estimate_is_zero_offline_and_labelled():
    est = costs.estimate_video_cost(900)
    assert est["total_usd"] == 0
    assert est["assumptions"]


def test_secrets_encrypted_at_rest():
    secrets_store.put("gemini_api_key", "AIza-test-value")
    assert secrets_store.get("gemini_api_key") == "AIza-test-value"
    with session() as s:
        raw = s.get(SecretRecord, "gemini_api_key")
        assert b"AIza-test-value" not in (raw.ciphertext if isinstance(raw.ciphertext, bytes) else raw.ciphertext.encode())
    assert secrets_store.resolve("gemini_api_key", "") == "AIza-test-value"
    assert secrets_store.resolve("gemini_api_key", "from-env") == "from-env"
    secrets_store.delete("gemini_api_key")
    assert secrets_store.get("gemini_api_key") is None


class In(BaseModel):
    x: int


class Out(BaseModel):
    y: int


class Flaky(Agent[In, Out]):
    name, responsibility = "flaky", "test"
    input_model, output_model = In, Out
    backoff_s = 0.01
    calls = 0

    def execute(self, p, run_id):
        type(self).calls += 1
        if type(self).calls < 3:
            raise RuntimeError("transient")
        return Out(y=p.x * 2)


class Fatal(Flaky):
    name = "fatal"

    def execute(self, p, run_id):
        type(self).calls += 1
        raise NonRetryable("bad input")


class Slow(Flaky):
    name, timeout_s, max_attempts = "slow", 0.2, 1

    def execute(self, p, run_id):
        import time
        time.sleep(1)
        return Out(y=1)


def test_agent_retries_and_logs():
    Flaky.calls = 0
    assert Flaky().run({"x": 4}, "r1").y == 8
    with session() as s:
        rows = s.query(AgentRun).filter_by(agent="flaky").order_by(AgentRun.attempt).all()
        assert [r.status for r in rows] == ["failed", "failed", "succeeded"]


def test_agent_non_retryable_stops_immediately():
    Fatal.calls = 0
    with pytest.raises(Exception):
        Fatal().run({"x": 1}, "r1")
    assert Fatal.calls == 1


def test_agent_timeout():
    with pytest.raises(Exception, match="timed out"):
        Slow().run({"x": 1}, "r1")


def test_agent_validates_input():
    with pytest.raises(Exception):
        Flaky().run({"x": "not a number"}, "r1")


def test_registry_lists_22_agents_with_honest_status():
    from creator_os.agents.registry import AGENTS
    assert len([a for a in AGENTS if "part_of" not in a]) == 22
    assert {a["status"] for a in AGENTS} <= {"active", "partial", "planned"}
    assert sum(a["status"] == "planned" for a in AGENTS) >= 1
