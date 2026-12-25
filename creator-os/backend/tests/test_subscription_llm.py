"""Subscription LLM routes: Claude Code / Codex CLIs signed in with your own plan,
and the chat assistant answering pipeline LLM tasks over MCP.

No network and no real CLI: the CLIs are small fake executables that record how
they were called, and the 'assistant' is the test itself."""
import json
import stat
import sys
import threading
import time

import anyio
import pytest
from fastapi.testclient import TestClient
from mcp import Client

from creator_os import costs, mcp_server
from creator_os.api.main import app
from creator_os.config import reset_settings
from creator_os.db import CostEntry, session
from creator_os.orchestrator import graph as orch
from creator_os.providers import assistant, research
from creator_os.providers.cli_llm import ClaudeCodeProvider, CLINotSignedIn, CodexProvider
from creator_os.logging_setup import run_ctx
from creator_os.providers.llm import LLMChain, LLMProvider, LLMResult

H = {"Authorization": "Bearer test-token"}
WINDOWS = sys.platform == "win32"


def _fake_cli(tmp_path, name: str, body: str):
    """A fake CLI: records argv, stdin and whether API keys leaked into its env, then runs `body`.
    On Windows it is a .cmd wrapper around the script, the way npm installs CLIs there."""
    log = tmp_path / f"{name}.log"
    script = tmp_path / (f"{name}.py" if WINDOWS else name)
    script.write_text(f"""#!{sys.executable}
import json, os, sys
args = sys.argv[1:]
stdin = sys.stdin.read()
with open({str(log)!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps({{"args": args, "stdin": stdin, "cwd": os.getcwd(),
                         "keys": [k for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY") if k in os.environ]}}) + "\\n")
{body}
""", encoding="utf-8")
    if WINDOWS:
        p = tmp_path / f"{name}.cmd"
        p.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        return p, log
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script, log


def _calls(log):
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def _use(monkeypatch, **env):
    for k, v in env.items():
        monkeypatch.setenv(f"CREATOR_OS_{k.upper()}", str(v))
    reset_settings()


CLAUDE_OK = """
reply = '{"title": "T", "tags": ["a"]}' if "JSON only" in stdin else "OK"
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": reply, "total_cost_usd": 0.0123,
                  "usage": {"input_tokens": 10, "cache_read_input_tokens": 5, "output_tokens": 3},
                  "modelUsage": {"claude-sonnet-x": {}}}))
"""


# ----------------------------------------------------------------------------- Claude Code
def test_claude_code_runs_headless_on_your_plan(tmp_path, monkeypatch):
    cli, log = _fake_cli(tmp_path, "claude", CLAUDE_OK)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-be-used")
    _use(monkeypatch, claude_code_command=cli, claude_code_model_smart="opus")
    p = ClaudeCodeProvider()
    assert p.available() and p.supports_grounding
    res = p.generate("Name the video.", system="You write titles.", complexity="smart", json_mode=True)
    assert res.json() == {"title": "T", "tags": ["a"]} and res.provider == "claude_code" and res.usd == 0.0
    assert (res.tokens_in, res.tokens_out, res.model) == (15, 3, "claude-sonnet-x")
    call = _calls(log)[0]
    a = call["args"]
    assert a[:3] == ["-p", "--output-format", "json"] and "--strict-mcp-config" in a  # no MCP servers: no recursion into this one
    assert a[a.index("--tools") + 1] == "" and a[a.index("--model") + 1] == "opus"  # no file/shell tools for plain calls
    assert "You write titles." in call["stdin"] and "Name the video." in call["stdin"] and "JSON only" in call["stdin"]
    assert call["keys"] == []  # API key removed, so the CLI uses the subscription sign-in
    assert "cos-claude-" in call["cwd"]  # fresh empty folder, never the repo
    with session() as s:
        e = s.query(CostEntry).filter_by(provider="claude_code").one()
        assert e.usd == 0 and e.units["billing"] == "subscription" and e.units["api_equivalent_usd"] == 0.0123


def test_claude_code_web_search_only_when_grounded(tmp_path, monkeypatch):
    cli, log = _fake_cli(tmp_path, "claude", CLAUDE_OK)
    _use(monkeypatch, claude_code_command=cli)
    ClaudeCodeProvider().generate("Check this.", grounded=True)
    a = _calls(log)[0]["args"]
    assert a[a.index("--tools") + 1] == "WebSearch,WebFetch" and a[a.index("--allowedTools") + 1] == "WebSearch,WebFetch"
    assert "--model" not in a  # blank model: the user's Claude Code default


def test_claude_code_not_signed_in_and_old_version_are_explained(tmp_path, monkeypatch):
    cli, _ = _fake_cli(tmp_path, "claude", """
print(json.dumps({"type": "result", "is_error": True, "result": "Not logged in · Please run /login"}))""")
    _use(monkeypatch, claude_code_command=cli)
    with pytest.raises(CLINotSignedIn, match="/login"):
        ClaudeCodeProvider().generate("hi")
    old, _ = _fake_cli(tmp_path, "claude-old", """
sys.stderr.write("error: unknown option '--no-session-persistence'"); sys.exit(1)""")
    _use(monkeypatch, claude_code_command=old)
    with pytest.raises(RuntimeError, match="Update it"):
        ClaudeCodeProvider().generate("hi")


def test_api_key_mode_is_a_paid_call(tmp_path, monkeypatch):
    cli, log = _fake_cli(tmp_path, "claude", CLAUDE_OK)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-x")
    _use(monkeypatch, claude_code_command=cli, subscription_only="false")
    with pytest.raises(costs.PaidCallsDisabled):  # the cost guard still applies when you opt into API billing
        ClaudeCodeProvider().generate("hi")
    assert not log.exists()


# ----------------------------------------------------------------------------- Codex
CODEX_OK = """
out = args[args.index("--output-last-message") + 1]
open(out, "w").write('{"x.1": "supported"}' if "JSON only" in stdin else "OK")
for ev in ({"type": "thread.started"}, {"type": "item.completed", "item": {"type": "agent_message", "text": "draft"}},
           {"type": "turn.completed", "usage": {"input_tokens": 7, "output_tokens": 2}}):
    print(json.dumps(ev))
"""


def test_codex_exec_on_chatgpt_sign_in(tmp_path, monkeypatch):
    cli, log = _fake_cli(tmp_path, "codex", CODEX_OK)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-be-used")
    _use(monkeypatch, codex_command=cli, codex_model_fast="gpt-x")
    res = CodexProvider().generate("Verdicts please.", json_mode=True, grounded=True)
    assert res.json() == {"x.1": "supported"} and (res.tokens_in, res.tokens_out, res.model) == (7, 2, "gpt-x")
    call = _calls(log)[0]
    a = call["args"]
    assert a[0] == "--search" and a[1] == "exec"  # web search is a top-level flag, before `exec`
    assert {"--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--json"} <= set(a)
    assert a[a.index("--sandbox") + 1] == "read-only" and a[-1] == "-" and "Verdicts please." in call["stdin"]
    assert call["keys"] == []
    CodexProvider().generate("plain")
    assert _calls(log)[1]["args"][0] == "exec"


def test_codex_not_signed_in(tmp_path, monkeypatch):
    cli, _ = _fake_cli(tmp_path, "codex", """
sys.stderr.write("Error: Not logged in. Run `codex login` or set CODEX_API_KEY."); sys.exit(1)""")
    _use(monkeypatch, codex_command=cli)
    with pytest.raises(CLINotSignedIn, match="codex login"):
        CodexProvider().generate("hi")


def test_missing_cli_is_simply_unavailable(monkeypatch):
    _use(monkeypatch, claude_code_command="/nonexistent/claude", codex_command="definitely-not-installed-codex")
    assert not ClaudeCodeProvider().available() and not CodexProvider().available()


# ----------------------------------------------------------------------------- chain
class _NoSearch(LLMProvider):
    name = "nosearch"

    def available(self):
        return True

    def generate(self, *a, **k):
        return LLMResult("from memory", "nosearch", "m")


def test_chain_falls_back_and_never_grounds_on_a_provider_without_search(tmp_path, monkeypatch):
    bad, _ = _fake_cli(tmp_path, "claude", "sys.exit(3)")
    codex, _ = _fake_cli(tmp_path, "codex", CODEX_OK)
    _use(monkeypatch, claude_code_command=bad, codex_command=codex)
    chain = LLMChain("claude_code,codex,offline")
    assert chain.generate("hi").provider == "codex"  # Claude Code failed, Codex answered
    only_nosearch = LLMChain("offline")
    only_nosearch.providers = [_NoSearch()]
    assert only_nosearch.available() and not only_nosearch.available(grounded=True)
    with pytest.raises(Exception, match="No LLM provider"):
        only_nosearch.generate("research this", grounded=True)


# ----------------------------------------------------------------------------- chat assistant tasks
@pytest.fixture
def fast_assistant(monkeypatch):
    monkeypatch.setattr(assistant, "POLL_S", 0.05)
    _use(monkeypatch, assistant_timeout_s=20)


def _in_thread(fn):
    box = {}

    def go():
        try:
            box["result"] = fn()
        except Exception as e:  # noqa: BLE001
            box["error"] = e

    t = threading.Thread(target=go, daemon=True)
    t.start()
    return t, box


def _wait_for_task(run_id=None, timeout=10):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if tasks := assistant.list_tasks("pending", run_id):
            return tasks[0]
        time.sleep(0.05)
    raise AssertionError("no task appeared")


def test_assistant_needs_a_connected_chat(fast_assistant):
    c = TestClient(app)
    p = assistant.AssistantProvider()
    assert not p.available()
    assert c.get("/api/llm-tasks", headers=H).status_code == 200 and not p.available()  # the dashboard doesn't count
    c.get("/api/llm-tasks", headers={**H, "X-Creator-OS-Client": "claude-desktop"})
    assert p.available() and assistant.presence()["client"] == "claude-desktop"
    assert c.get("/api/llm-tasks", headers={"X-Creator-OS-Client": "x"}).status_code == 401  # still needs the owner token


def test_assistant_answers_a_json_task_through_the_api(fast_assistant):
    c = TestClient(app)
    assistant.touch_presence("test")
    t, box = _in_thread(lambda: assistant.AssistantProvider().generate("Give tags", system="SEO", json_mode=True, grounded=True))
    task = _wait_for_task()
    assert task["reply_format"] == "json" and task["needs_web_search"] and task["prompt"] == "Give tags" and task["instructions"] == "SEO"
    r = c.post(f"/api/llm-tasks/{task['task_id']}/answer", json={"answer": "sure, here you go"}, headers=H)
    assert r.status_code == 422 and "must be JSON" in r.json()["detail"]  # explained, task still pending
    assert c.post(f"/api/llm-tasks/{task['task_id']}/answer", json={"answer": {"tags": ["a", "b"]}},
                  headers={**H, "X-Creator-OS-Client": "codex"}).status_code == 200
    t.join(5)
    assert box["result"].json() == {"tags": ["a", "b"]} and box["result"].provider == "assistant" and box["result"].model == "codex"
    assert c.post(f"/api/llm-tasks/{task['task_id']}/answer", json={"answer": "{}"}, headers=H).status_code == 409


def test_declined_and_expired_tasks_fall_back(fast_assistant, monkeypatch):
    c = TestClient(app)
    assistant.touch_presence("test")
    t, box = _in_thread(lambda: assistant.AssistantProvider().generate("research", grounded=True))
    task = _wait_for_task()
    c.post(f"/api/llm-tasks/{task['task_id']}/decline", json={"reason": "no web search here"}, headers=H)
    t.join(5)
    assert "declined: no web search here" in str(box["error"])
    _use(monkeypatch, assistant_timeout_s=0)
    with pytest.raises(TimeoutError):
        assistant.AssistantProvider().generate("anyone?")
    assert not assistant.presence()["connected"]  # a closed chat doesn't hold up the next steps


# ----------------------------------------------------------------------------- MCP + custom topic, researched by the chat
def _dossier():
    srcs = [{"id": f"s{i}", "title": f"Source {i}", "url": f"https://example.org/{i}", "publisher": "Archive", "reliability": "official"}
            for i in range(1, 4)]
    srcs.append({"id": "dead", "title": "Gone", "url": "https://example.org/missing", "publisher": "x", "reliability": "official"})
    sections = [{"id": "hook", "title": "The day it happened"}, {"id": "why", "title": "Why it happened"}, {"id": "after", "title": "Afterwards"}]
    facts = [{"id": f"f{i}", "section": sections[i % 3]["id"], "claim": f"A checkable statement number {chr(97 + i)} about the flood.",
              "sources": ["s1", "s2"]} for i in range(10)]
    facts.append({"id": "f99", "section": "why", "claim": "A claim whose only source does not exist.", "sources": ["dead"]})
    return {"title": "The Great Molasses Flood", "sections": sections, "sources": srcs, "facts": facts}


@pytest.fixture
def mcp_api(monkeypatch):
    monkeypatch.setattr(mcp_server, "_api", lambda: TestClient(app, base_url="http://127.0.0.1:8000",
                                                                headers={**H, "X-Creator-OS-Client": "claude-desktop"}))
    monkeypatch.setattr(mcp_server, "MAX_WAIT_S", 0)


def _mcp(name, args=None):
    async def go():
        async with Client(mcp_server.server) as client:
            return await client.call_tool(name, args or {})

    res = anyio.run(go)
    text = "".join(getattr(b, "text", "") for b in res.content)
    return res.is_error, (None if res.is_error else json.loads(text)), text


def test_chat_researches_a_new_topic_over_mcp(fast_assistant, mcp_api, monkeypatch):
    """A topic with no curated pack: the chat does the research and fact-check (web search on its own plan) and
    then gets the script brief. Sources that don't resolve are dropped."""
    _use(monkeypatch, llm_chain="assistant,offline")
    monkeypatch.setattr(research, "_probe", lambda url: not url.endswith("/missing"))
    err, status, _ = _mcp("get_system_status")
    assert not err and status["llm_active"]["web_search"] == "assistant"  # the call itself connected the chat
    err, data, _ = _mcp("start_video", {"topic_title": "The Great Molasses Flood", "angle": "why a tank of syrup killed 21 people"})
    assert not err and data["status"] == "queued"
    rid = data["run_id"]
    t, box = _in_thread(lambda: orch.execute(rid, fresh=True))  # what the server's worker does

    task = _wait_for_task(rid)
    err, data, _ = _mcp("get_run_status", {"run_id": rid})
    assert data["pending_llm_tasks"][0]["agent"] == "research" and "get_pending_llm_tasks" in data["next_step"]
    err, data, _ = _mcp("get_pending_llm_tasks", {"run_id": rid})
    rt = data["tasks"][0]
    assert rt["needs_web_search"] and rt["reply_format"] == "json" and "Great Molasses Flood" in rt["prompt"]
    err, _, text = _mcp("answer_llm_task", {"task_id": rt["task_id"], "answer": "I found lots!"})
    assert err and "must be JSON" in text
    assert not _mcp("answer_llm_task", {"task_id": rt["task_id"], "answer": _dossier()})[0]

    task = _wait_for_task(rid)
    assert task["agent"] == "fact_check" and task["needs_web_search"]
    verdicts = {f"f{i}": "supported" for i in range(10)} | {"f99": "supported"}
    assert not _mcp("answer_llm_task", {"task_id": task["task_id"], "answer": json.dumps(verdicts)})[0]
    t.join(20)
    assert box["result"]["status"] == "awaiting_script", box

    err, data, _ = _mcp("get_run_status", {"run_id": rid})
    assert data["status"] == "awaiting_script" and data["fact_check"]["method"] == "llm_grounded"
    err, brief, _ = _mcp("get_script_brief", {"run_id": rid})
    ids = {f["id"] for f in brief["facts"]}
    assert len(ids) == 10 and "f99" not in ids  # the claim backed only by a dead link was dropped
    values = orch.run_state(rid)["values"]
    assert values["topic"]["slug"] == "the-great-molasses-flood" and values["topic"]["signal_source"].startswith("requested by the owner")
    err, _, text = _mcp("get_video_package", {"run_id": rid})
    assert err and "no finished videos" in text


def test_pausing_while_the_chat_is_asked_pauses_instead_of_falling_back(fast_assistant, mcp_api, monkeypatch):
    _use(monkeypatch, llm_chain="assistant,offline")
    _mcp("get_system_status")
    err, data, _ = _mcp("start_video", {"topic_title": "The Boston Molasses Tank", "angle": "how it failed"})
    rid = data["run_id"]
    t, box = _in_thread(lambda: orch.execute(rid, fresh=True))
    task = _wait_for_task(rid)
    assert not _mcp("pause_run", {"run_id": rid})[0]
    t.join(10)
    assert box.get("result", {}).get("status") == "paused", box
    assert assistant.list_tasks("cancelled", rid)[0]["task_id"] == task["task_id"]
    err, data, _ = _mcp("get_run_status", {"run_id": rid})
    assert data["status"] == "paused" and not data.get("pending_llm_tasks")


def test_start_video_rejects_two_topics_and_long_titles(mcp_api):
    err, _, text = _mcp("start_video", {"topic_slug": "x", "topic_title": "y"})
    assert err and "either topic_slug or topic_title" in text
    r = TestClient(app).post("/api/runs", json={"topic_title": "x" * 151}, headers=H)
    assert r.status_code == 400


def test_mcp_prompt_and_provider_listing(mcp_api, tmp_path, monkeypatch):
    cli, _ = _fake_cli(tmp_path, "claude", CLAUDE_OK)
    _use(monkeypatch, claude_code_command=cli, llm_chain="claude_code,assistant,offline")

    async def go():
        async with Client(mcp_server.server) as client:
            return [p.name for p in (await client.list_prompts()).prompts]

    assert anyio.run(go) == ["make_video"]
    c = TestClient(app)
    prov = c.get("/api/llm/providers", headers=H).json()
    rows = {p["name"]: p for p in prov["providers"]}
    assert rows["claude_code"]["available"] and rows["claude_code"]["billing"] == "your plan" and rows["claude_code"]["command"] == str(cli)
    assert prov["active"] == {"text": "claude_code", "web_search": "claude_code"}
    assert c.post("/api/llm/test", json={"provider": "claude_code"}, headers=H).json() == {
        "ok": True, "provider": "claude_code", "model": "claude-sonnet-x", "reply": "OK"}
    assert c.post("/api/llm/test", json={"provider": "assistant"}, headers=H).status_code == 400


# ----------------------------------------------------------------------------- flexible MCP tools
def test_a_run_can_prefer_a_provider_and_keeps_the_rest_as_fallback(tmp_path, monkeypatch):
    broken, _ = _fake_cli(tmp_path, "claude", 'print(json.dumps({"is_error": True, "result": "Authentication error"}))')
    codex_ok, _ = _fake_cli(tmp_path, "codex", CODEX_OK)
    _use(monkeypatch, claude_code_command=broken, codex_command=codex_ok, llm_chain="codex,claude_code,offline")
    c = TestClient(app)
    assert c.post("/api/runs", json={"llm_provider": "nope"}, headers=H).status_code == 400
    assert c.post("/api/runs", json={"shorts": 9}, headers=H).status_code == 400
    rid = c.post("/api/runs", json={"llm_provider": "claude_code", "shorts": 3}, headers=H).json()["run_id"]
    params = c.get(f"/api/runs/{rid}", headers=H).json()["params"]
    assert params["llm_chain"] == "claude_code,codex,offline" and params["shorts"] == 3
    tok = run_ctx.set(rid)
    try:
        chain = LLMChain()
        assert [p.name for p in chain.providers] == ["claude_code", "codex", "offline"]
        res = chain.generate("hi")  # the preferred CLI isn't signed in, so the run falls back to the next one
        assert res.provider == "codex"
    finally:
        run_ctx.reset(tok)
    assert [p.name for p in LLMChain().providers] == ["codex", "claude_code", "offline"]  # other runs keep the configured order


def test_mcp_tools_adapt_to_what_is_set_up(fast_assistant, mcp_api, monkeypatch):
    _use(monkeypatch, llm_chain="codex,offline", codex_command="/nonexistent/codex")
    err, st, _ = _mcp("get_system_status")
    assert not err and st["server_reachable"] and not st["can_research_new_topics"] and st["fallback_order"] == []
    assert any("search the web" in r for r in st["recommendations"]) and any("offline templates" in r for r in st["recommendations"])

    err, topics, _ = _mcp("list_topics", {"include_produced": False, "limit": 3})
    assert not err and len(topics["topics"]) <= 3 and all(t["status"] != "produced" for t in topics["topics"])
    err, none, _ = _mcp("list_topics", {"category": "zzz-no-such-category"})
    assert none["topics"] == [] and "topic_title" in none["note"]

    err, data, _ = _mcp("start_video", {"topic_title": "The Halifax Explosion", "llm_provider": "codex", "wait_seconds": 0})
    assert not err and data["status"] == "queued"
    assert any("codex is not usable" in w for w in data["warnings"]) and any("search the web" in w for w in data["warnings"])
    rid = data["run_id"]
    err, _, text = _mcp("start_video", {"topic_slug": "x", "shorts": 7})
    assert err and "shorts must be from 1 to 5" in text

    err, latest, _ = _mcp("get_run_status")  # no run_id: the latest run
    assert not err and latest["run_id"] == rid
    err, runs, _ = _mcp("list_runs", {"status": "queued"})
    assert rid in [r["run_id"] for r in runs["runs"]] and all(r["status"] == "queued" for r in runs["runs"])
    err, _, text = _mcp("get_script_brief")
    assert err and "no run with status awaiting_script" in text
    err, _, text = _mcp("get_run_status", {"run_id": "run_doesnotexist"})
    assert err and "HTTP 404" in text and "list_runs" in text
    err, _, text = _mcp("submit_script", {"run_id": rid, "script": "not json at all"})
    assert err and "not valid JSON" in text

    assistant.touch_presence("test")
    t, box = _in_thread(lambda: assistant.AssistantProvider().generate("anything"))
    task = _wait_for_task()
    assert not _mcp("decline_llm_task", {"task_id": task["task_id"]})[0]  # a reason is optional
    t.join(5)
    assert "declined" in str(box["error"])


def test_mcp_retries_a_restarting_server_and_reports_a_stopped_one(monkeypatch):
    import httpx

    monkeypatch.setattr(mcp_server, "RETRY_DELAYS", (0, 0))
    hits = {"n": 0}

    def flaky(request):
        hits["n"] += 1
        if hits["n"] == 1:
            return httpx.Response(503, json={"detail": "starting"})
        return httpx.Response(200, json={"candidates": []})

    monkeypatch.setattr(mcp_server, "_api", lambda: httpx.Client(base_url="http://x", transport=httpx.MockTransport(flaky)))
    err, data, _ = _mcp("list_topics")
    assert not err and hits["n"] == 2 and data["total"] == 0

    def down(request):
        raise httpx.ConnectError("refused", request=request)

    monkeypatch.setattr(mcp_server, "_api", lambda: httpx.Client(base_url="http://x", transport=httpx.MockTransport(down)))
    err, st, _ = _mcp("get_system_status")  # never fails: it says how to start the server
    assert not err and st["server_reachable"] is False and "uvicorn" in st["problem"]
    err, _, text = _mcp("pause_run", {"run_id": "r1"})
    assert err and "not reachable" in text

    posts = {"n": 0}

    def slow_write(request):
        posts["n"] += 1
        raise httpx.ReadTimeout("slow", request=request)

    monkeypatch.setattr(mcp_server, "_api", lambda: httpx.Client(base_url="http://x", transport=httpx.MockTransport(slow_write)))
    err, _, text = _mcp("cancel_run", {"run_id": "r1"})
    assert err and posts["n"] == 1 and "get_run_status" in text  # a write that may have landed is never sent twice


def test_llm_provider_tool_checks_sign_ins_without_paid_calls(mcp_api, tmp_path, monkeypatch):
    cli, log = _fake_cli(tmp_path, "claude", CLAUDE_OK)
    _use(monkeypatch, claude_code_command=cli, llm_chain="claude_code,gemini,offline", gemini_api_key="g-key")
    err, data, _ = _mcp("test_llm_provider")
    assert not err and data["working"] == ["claude_code"] and [r["provider"] for r in data["results"]] == ["claude_code"]
    assert len(_calls(log)) == 1  # gemini, an API-key provider, was not called
    err, data, _ = _mcp("test_llm_provider", {"provider": "codex"})
    assert not err and data["results"][0]["ok"] is False


def test_llm_check_cli(tmp_path, monkeypatch, capsys):
    from creator_os.cli import main

    cli, _ = _fake_cli(tmp_path, "claude", CLAUDE_OK)
    _use(monkeypatch, claude_code_command=cli, codex_command="not-installed-codex", llm_chain="claude_code,codex,assistant,offline")
    main(["llm-check", "--web"])
    out = capsys.readouterr().out
    assert "claude_code  OK" in out and "(web search)" in out and "codex        not set up" in out and "assistant    not connected" in out
    assert "research/fact-check would use: claude_code" in out


def test_subscription_runs_are_estimated_at_zero(monkeypatch):
    _use(monkeypatch, llm_chain="claude_code,offline")
    assert costs.estimate_video_cost(900)["llm_usd"] == 0.0


FAKE_WRITER = r"""
import re
if "documentary script" in stdin:
    facts = re.findall(r"^([a-z]+\d+): (.+)$", stdin, re.M)
    thirds = [facts[i::3] for i in range(3)]
    reply = {"title": "The Map That Beat Cholera",
             "sections": [{"id": f"s{k}", "title": f"Part {k + 1}", "beats": [{"fact_ids": [fid], "text": claim} for fid, claim in part]}
                          for k, part in enumerate(thirds)],
             "shorts": [{"title": f"Short {n}", "hook": facts[n][1], "fact_ids": [facts[n][0]], "payoff": facts[n + 2][1]} for n in (0, 1)]}
    reply = json.dumps(reply)
elif "Return ONLY JSON" in stdin:
    reply = json.dumps({"title": "How one map stopped a cholera outbreak", "summary": "John Snow mapped deaths in Soho. The pattern pointed to a pump.",
                        "tags": ["john snow", "cholera", "epidemiology"]})
else:
    reply = "OK"
print(json.dumps({"type": "result", "is_error": False, "result": reply, "usage": {"input_tokens": 1, "output_tokens": 1}}))
"""


@pytest.mark.slow
def test_full_pipeline_on_claude_code(tmp_path, monkeypatch):
    """Script and SEO written by (fake) Claude Code on the user's plan, all the way to the approval gate."""
    cli, log = _fake_cli(tmp_path, "claude", FAKE_WRITER)
    _use(monkeypatch, claude_code_command=cli, llm_chain="claude_code,offline")
    rid = orch.create_run({"topic_slug": "john-snow-cholera-map"})
    out = orch.execute(rid, fresh=True)
    assert out["status"] == "awaiting_approval", out
    v = orch.run_state(rid)["values"]
    assert v["script"]["provider"] == "claude_code" and v["seo"]["long"]["title"] == "How one map stopped a cholera outbreak"
    assert len(_calls(log)) >= 2 and costs.run_cost(rid) == 0.0


def test_a_cli_that_never_answers_is_killed_at_the_deadline(monkeypatch, tmp_path):
    """A Claude Code call that hung for 3.5 hours stalled every run behind it; the deadline must hold whatever the pipes do."""
    import sys
    import time

    from creator_os.config import reset_settings
    from creator_os.providers.cli_llm import ClaudeCodeProvider

    monkeypatch.setenv("CREATOR_OS_CLI_TIMEOUT_S", "2")
    reset_settings()
    t0 = time.monotonic()
    with pytest.raises(RuntimeError, match="did not answer within 2s"):  # never reads stdin, never exits
        ClaudeCodeProvider()._run([sys.executable, "-c", "import time; time.sleep(60)"], "x" * 2_000_000, str(tmp_path))
    assert time.monotonic() - t0 < 20
    out = ClaudeCodeProvider()._run([sys.executable, "-c", "import sys; print(len(sys.stdin.read()))"], "abc", str(tmp_path))
    assert out.returncode == 0 and out.stdout.strip() == "3"
