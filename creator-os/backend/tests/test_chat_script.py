"""Chat-written scripts (Claude Desktop via MCP): pipeline, API and MCP tools.
No network and no real assistant: the 'assistant' here is the test."""
import copy
import json

import anyio
import pytest
from fastapi.testclient import TestClient
from mcp import Client

from creator_os import mcp_server
from creator_os.agents.common import load_json
from creator_os.agents.content import ScriptwritingAgent, check_chat_script
from creator_os.api.main import app
from creator_os.orchestrator import graph as orch

H = {"Authorization": "Bearer test-token"}
SLUG = "mars-climate-orbiter-units"


@pytest.fixture
def c():
    return TestClient(app)


def _start_chat_run(c) -> str:
    rid = c.post("/api/runs", json={"topic_slug": SLUG, "script_source": "chat"}, headers=H).json()["run_id"]
    assert orch.execute(rid, fresh=True)["status"] == "awaiting_script"
    return rid


def _good_script(rid) -> dict:
    """What a careful assistant would send: built only from the verified facts."""
    verified = load_json(orch.run_state(rid)["values"]["fact_check"]["verified_path"])
    s = ScriptwritingAgent._compose_offline(verified)
    for sec in s["sections"]:
        for b in sec["beats"]:
            b.pop("visual", None)
    return s


def test_chat_run_waits_for_a_script_and_serves_a_brief(c):
    rid = _start_chat_run(c)
    run = c.get(f"/api/runs/{rid}", headers=H).json()
    assert run["status"] == "awaiting_script" and run["current_step"] == "write_script"
    brief = c.get(f"/api/runs/{rid}/script-brief", headers=H).json()
    assert brief["attempt"] == 0 and brief["feedback_from_quality_review"] == []
    assert len(brief["facts"]) >= 6 and all({"id", "claim"} <= f.keys() for f in brief["facts"])
    assert brief["script_format"]["sections"][0]["beats"][0]["fact_ids"] and brief["rules"]
    assert c.post("/api/runs", json={"script_source": "gpt"}, headers=H).status_code == 400
    assert c.get(f"/api/runs/{rid}/script-brief").status_code == 401  # owner token required


def test_invalid_scripts_are_explained_without_using_an_attempt(c):
    rid = _start_chat_run(c)
    bad = _good_script(rid)
    bad["sections"] = bad["sections"][:2]
    bad["sections"][0]["beats"][0]["fact_ids"] = ["f999"]
    bad["shorts"] = bad["shorts"][:1]
    r = c.post(f"/api/runs/{rid}/script", json={"script": bad}, headers=H)
    assert r.status_code == 422
    errs = " | ".join(r.json()["errors"])
    assert "unknown fact ids ['f999']" in errs and "at least 3 sections" in errs and "at least 2 valid Shorts" in errs
    assert c.post(f"/api/runs/{rid}/script", json={"script": "not json"}, headers=H).status_code == 422
    assert c.get(f"/api/runs/{rid}", headers=H).json()["status"] == "awaiting_script"


def test_script_checks_catch_long_sentences_and_short_scripts():
    verified = {"facts": [{"id": "f1", "claim": "x"}]}
    long_sentence = "Word " + " ".join(["word"] * 39) + "."  # sentences split before a capital letter
    script = {"sections": [{"title": f"S{i}", "beats": [{"fact_ids": ["f1"], "text": long_sentence}]} for i in range(3)],
              "shorts": [{"title": "t", "hook": "h", "payoff": "p", "fact_ids": ["f1"]}] * 2}
    errs = " | ".join(check_chat_script(script, verified))
    assert "too short: 120 words" in errs and "average 40.0 words" in errs
    assert check_chat_script([], verified) == ["script must be a JSON object with 'sections' and 'shorts'"]


@pytest.mark.slow
def test_quality_feedback_returns_to_the_assistant_then_production_finishes(c):
    rid = _start_chat_run(c)
    good = _good_script(rid)
    # Attempt 0: structurally fine, but the quality gate rejects repeated sentences.
    weak = copy.deepcopy(good)
    filler = " Nobody in the control room noticed the units were wrong until it was far too late."
    for sec in weak["sections"]:
        sec["beats"][0]["text"] += filler
    assert c.post(f"/api/runs/{rid}/script", json={"script": weak}, headers=H).json()["status"] == "queued"
    assert orch.execute(rid)["status"] == "awaiting_script"  # back to the assistant, not failed
    brief = c.get(f"/api/runs/{rid}/script-brief", headers=H).json()
    assert brief["attempt"] == 1 and any("near-duplicate" in i for i in brief["feedback_from_quality_review"])
    # Attempt 1: the fixed script goes all the way to the approval gate.
    assert c.post(f"/api/runs/{rid}/script", json={"script": good}, headers=H).status_code == 200
    out = orch.execute(rid)
    assert out["status"] == "awaiting_approval", out
    values = orch.run_state(rid)["values"]
    assert values["script"]["provider"] == "chat_assistant" and values["quality"]["passed"]
    assert values["videos"]["long"] and len(values["videos"]["shorts"]) == 2


# ----------------------------------------------------------------------------- MCP tools
@pytest.fixture
def mcp_api(monkeypatch):
    """Point the MCP tools at the in-process API (TestClient), with no waiting."""
    monkeypatch.setattr(mcp_server, "_api", lambda: TestClient(app, base_url="http://127.0.0.1:8000", headers=H))
    monkeypatch.setattr(mcp_server, "MAX_WAIT_S", 0)


def _call(name, args=None):
    async def go():
        async with Client(mcp_server.server) as client:
            return await client.call_tool(name, args or {})

    res = anyio.run(go)
    text = "".join(getattr(b, "text", "") for b in res.content)
    return res.is_error, (None if res.is_error else json.loads(text)), text


def test_mcp_exposes_scriptwriting_tools_but_no_upload():
    async def go():
        async with Client(mcp_server.server) as client:
            return [t.name for t in (await client.list_tools()).tools]

    names = set(anyio.run(go))
    assert names == {"get_system_status", "list_topics", "start_video", "get_script_brief", "submit_script", "get_run_status", "list_runs",
                     "get_video_package", "pause_run", "resume_run", "cancel_run", "get_pending_llm_tasks", "answer_llm_task",
                     "decline_llm_task", "test_llm_provider"}
    assert not any("approve" in n or "upload" in n or "publish" in n for n in names)


def test_mcp_full_script_handoff(mcp_api):
    err, data, _ = _call("list_topics")
    assert not err and any(t["slug"] == SLUG for t in data["topics"])
    err, data, _ = _call("start_video", {"topic_slug": SLUG})
    assert not err and data["status"] == "queued" and "get_run_status" in data["next_step"]
    rid = data["run_id"]
    assert orch.execute(rid, fresh=True)["status"] == "awaiting_script"  # what the server's worker does
    err, data, _ = _call("get_run_status", {"run_id": rid})
    assert data["status"] == "awaiting_script" and "get_script_brief" in data["next_step"]
    err, brief, _ = _call("get_script_brief", {"run_id": rid})
    assert not err and brief["facts"]
    err, _, text = _call("submit_script", {"run_id": rid, "script": {"sections": []}})
    assert err and "non-empty list" in text and "submit_script again" in text
    err, data, _ = _call("submit_script", {"run_id": rid, "script": _good_script(rid)})
    assert not err and data["status"] == "queued"
    err, data, _ = _call("list_runs")
    assert data["runs"][0]["run_id"] == rid and data["runs"][0]["params"] == {"topic_slug": SLUG, "script_source": "chat", "episode_format": "classic"}
    err, data, _ = _call("cancel_run", {"run_id": rid})
    assert data["status"] == "cancelled"


def test_mcp_reports_a_stopped_server_clearly(monkeypatch):
    monkeypatch.setattr(mcp_server, "_base_url", lambda: "http://127.0.0.1:9")
    err, _, text = _call("list_topics")
    assert err and "not reachable" in text and "uvicorn creator_os.api.main:app" in text


def test_mcp_reports_a_wrong_owner_token(monkeypatch):
    monkeypatch.setattr(mcp_server, "_api", lambda: TestClient(app, headers={"Authorization": "Bearer wrong"}))
    err, _, text = _call("list_runs")
    assert err and "owner token" in text
