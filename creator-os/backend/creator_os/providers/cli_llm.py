"""LLM providers that run the official command-line tools signed in with your own
Claude or ChatGPT account, so the pipeline's thinking counts against your plan
instead of an API key.

* claude_code - Claude Code in headless mode (`claude -p --output-format json`),
                signed in with a Claude Pro/Max plan (`claude`, then /login).
* codex       - OpenAI Codex CLI (`codex exec --json`), signed in with ChatGPT
                (`codex login`, then "Sign in with ChatGPT").

These are the vendors' own supported ways to script their apps from a signed-in
account. Nothing here reads browser cookies, scrapes claude.ai or chatgpt.com, or
copies login tokens: each CLI keeps its own sign-in and this module only starts it.

Safety: every call runs in a fresh empty temporary folder, with no MCP servers and
no file or shell tools. Grounded calls (research, fact-checking) get web search
only. With CREATOR_OS_SUBSCRIPTION_ONLY=true (default) API-key variables are
removed from the CLI's environment so it can't quietly fall back to API billing.

Usage counts against your plan's limits. Use it for your own channel on your own
machine; the plans are for individual use, not for serving other people."""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from .. import costs
from ..config import get_settings
from ..logging_setup import get_logger, run_ctx
from .llm import LLMProvider, LLMResult

log = get_logger("llm.cli")

API_KEY_VARS = {
    "claude_code": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"),
    "codex": ("OPENAI_API_KEY", "CODEX_API_KEY"),
}


class CLINotSignedIn(RuntimeError):
    pass


def compose_prompt(prompt: str, system: str, json_mode: bool, grounded: bool) -> str:
    """One self-contained prompt for stdin. Sending it on stdin (not as an argument)
    avoids shell quoting problems, notably with .cmd shims on Windows."""
    parts = []
    if system:
        parts.append(f"<role>\n{system.strip()}\n</role>")
    parts.append(prompt.strip())
    if grounded:
        parts.append("Use web search to find and check sources. Cite only URLs you actually found; never invent a source.")
    else:
        parts.append("Answer from the material above. Do not use tools and do not edit any files.")
    if json_mode:
        parts.append("Reply with the JSON only: no explanation, no markdown fences.")
    return "\n\n".join(parts)


class _CLIProvider(LLMProvider):
    supports_grounding = True
    command_setting = ""
    install_hint = ""
    login_hint = ""

    def command(self) -> str | None:
        cmd = getattr(get_settings(), self.command_setting)
        return shutil.which(cmd) or (cmd if Path(cmd).is_file() else None)

    def available(self) -> bool:
        return self.command() is not None

    def _env(self) -> dict:
        env = dict(os.environ)
        if get_settings().subscription_only:
            for k in API_KEY_VARS[self.name]:
                env.pop(k, None)
        env.setdefault("PYTHONIOENCODING", "utf-8")
        return env

    def _run(self, args: list[str], stdin: str, cwd: str) -> subprocess.CompletedProcess:
        """Run the CLI with a hard deadline. subprocess.run's own timeout was not enough: on Windows it writes stdin
        before it starts timing, and a call that never read its input hung a run for 3.5 hours. A separate timer kills
        the whole process tree at the deadline, whatever the reading and writing are doing."""
        st = get_settings()
        try:
            proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    encoding="utf-8", errors="replace", cwd=cwd, env=self._env())
        except FileNotFoundError as e:
            raise RuntimeError(f"{self.name} CLI not found. {self.install_hint}") from e
        fired = threading.Event()

        def kill() -> None:
            fired.set()
            _kill_tree(proc)

        timer = threading.Timer(st.cli_timeout_s, kill)
        timer.daemon = True
        timer.start()
        try:
            out, err = proc.communicate(stdin)
        except (OSError, ValueError):  # the pipe broke because the timer killed the process mid-write
            out, err = "", ""
        finally:
            timer.cancel()
        if fired.is_set():
            raise RuntimeError(f"{self.name} did not answer within {st.cli_timeout_s}s (CREATOR_OS_CLI_TIMEOUT_S)")
        return subprocess.CompletedProcess(args, proc.returncode, out, err)

    def _check_flags(self, out: str) -> None:
        low = out.lower()
        if "unknown option" in low or "unexpected argument" in low or "unrecognized" in low:
            raise RuntimeError(f"{self.name}: this CLI version doesn't support a flag AI Creator OS uses. Update it ({self.install_hint}). Output: {out[:300]}")

    def _check_login(self, out: str) -> None:
        low = out.lower()
        if any(s in low for s in ("not logged in", "not signed in", "please log in", "please run /login", "authentication error",
                                  "invalid api key", "run `codex login`", "login required")):
            raise CLINotSignedIn(f"{self.name} is not signed in. {self.login_hint}")

    def _paid_guard(self) -> None:
        # With your subscription a call costs nothing extra; with an API key it is a paid call.
        if not get_settings().subscription_only:
            costs.check_paid_call(0.05)

    def _model(self, complexity: str) -> str:
        st = get_settings()
        return getattr(st, f"{self.name}_model_{'smart' if complexity == 'smart' else 'fast'}")


def _kill_tree(proc: subprocess.Popen) -> None:
    """Stop a CLI and anything it started (Windows keeps children alive when the parent is killed)."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=4)
        except (OSError, subprocess.TimeoutExpired):
            pass
    # A restricted Windows session can deny process enumeration to taskkill.
    # We still own the original Popen handle and can close its blocked pipe.
    if proc.poll() is None:
        proc.kill()


class ClaudeCodeProvider(_CLIProvider):
    name = "claude_code"
    command_setting = "claude_code_command"
    install_hint = "Install or update Claude Code: https://docs.claude.com/en/docs/claude-code (then `claude update`)."
    login_hint = "Run `claude` in a terminal and sign in with /login using your Claude Pro or Max account."

    def args(self, complexity: str, grounded: bool) -> list[str]:
        st = get_settings()
        a = [self.command() or st.claude_code_command, "-p", "--output-format", "json", "--strict-mcp-config", "--no-session-persistence"]
        if grounded:
            a += ["--tools", "WebSearch,WebFetch", "--allowedTools", "WebSearch,WebFetch"]
        else:
            a += ["--tools", ""]
        if m := self._model(complexity):
            a += ["--model", m]
        return a + shlex.split(st.claude_code_extra_args)

    def generate(self, prompt, system="", complexity="fast", json_mode=False, grounded=False):
        self._paid_guard()
        with tempfile.TemporaryDirectory(prefix="cos-claude-") as cwd:
            proc = self._run(self.args(complexity, grounded), compose_prompt(prompt, system, json_mode, grounded), cwd)
        raw = (proc.stdout or "").strip()
        self._check_flags(proc.stderr + raw[:500])
        data = None
        for line in reversed(raw.splitlines()):  # the result object is the last JSON line
            try:
                data = json.loads(line)
                break
            except ValueError:
                continue
        if not isinstance(data, dict):
            self._check_login(proc.stderr + raw)
            raise RuntimeError(f"claude_code returned no JSON result (exit {proc.returncode}): {(proc.stderr or raw)[:300]}")
        text = data.get("result")
        if data.get("structured_output") is not None and not text:
            text = json.dumps(data["structured_output"])
        if data.get("is_error") or not text:
            self._check_login(str(text) + proc.stderr)
            raise RuntimeError(f"claude_code error: {str(text or data.get('subtype'))[:300]}")
        u = data.get("usage") or {}
        tin = int(u.get("input_tokens", 0)) + int(u.get("cache_read_input_tokens", 0)) + int(u.get("cache_creation_input_tokens", 0))
        tout = int(u.get("output_tokens", 0))
        model = ",".join((data.get("modelUsage") or {}).keys()) or self._model(complexity) or "claude-code-default"
        notional = float(data.get("total_cost_usd") or 0.0)
        usd = 0.0 if get_settings().subscription_only else notional
        costs.record(self.name, model, {"tokens_in": tin, "tokens_out": tout, "grounded": grounded, "billing": "subscription" if usd == 0 else "api",
                                        "api_equivalent_usd": notional}, usd, run_id=run_ctx.get() or None)
        return LLMResult(text, self.name, model, tin, tout, usd)


class CodexProvider(_CLIProvider):
    name = "codex"
    command_setting = "codex_command"
    install_hint = "Install or update the Codex CLI: `npm install -g @openai/codex@latest`."
    login_hint = "Run `codex login` and choose Sign in with ChatGPT."

    def args(self, complexity: str, grounded: bool, out_file: str) -> list[str]:
        st = get_settings()
        a = [self.command() or st.codex_command]
        if grounded:
            a.append("--search")  # Codex's native web search tool
        a += ["exec", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--sandbox", "read-only", "--json",
              "--output-last-message", out_file]
        if m := self._model(complexity):
            a += ["--model", m]
        return a + shlex.split(st.codex_extra_args) + ["-"]

    def generate(self, prompt, system="", complexity="fast", json_mode=False, grounded=False):
        self._paid_guard()
        with tempfile.TemporaryDirectory(prefix="cos-codex-") as cwd:
            out_file = str(Path(cwd) / "last_message.txt")
            proc = self._run(self.args(complexity, grounded, out_file), compose_prompt(prompt, system, json_mode, grounded), cwd)
            last = Path(out_file).read_text(encoding="utf-8", errors="replace").strip() if Path(out_file).exists() else ""
        self._check_flags(proc.stderr)
        tin = tout = 0
        messages, errors = [], []
        for line in (proc.stdout or "").splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            kind = ev.get("type", "")
            if kind == "turn.completed":
                u = ev.get("usage") or {}
                tin += int(u.get("input_tokens", 0))
                tout += int(u.get("output_tokens", 0))
            elif kind == "item.completed" and (ev.get("item") or {}).get("type") == "agent_message":
                messages.append(ev["item"].get("text", ""))
            elif kind in ("error", "turn.failed"):
                errors.append(str(ev.get("message") or (ev.get("error") or {}).get("message") or ev))
        text = last or (messages[-1] if messages else "")
        if not text:
            self._check_login(proc.stderr + " ".join(errors) + proc.stdout[-500:])
            raise RuntimeError(f"codex returned no answer (exit {proc.returncode}): {('; '.join(errors) or proc.stderr)[:300]}")
        model = self._model(complexity) or "codex-default"
        costs.record(self.name, model, {"tokens_in": tin, "tokens_out": tout, "grounded": grounded,
                                        "billing": "subscription" if get_settings().subscription_only else "api"}, 0.0, run_id=run_ctx.get() or None)
        return LLMResult(text, self.name, model, tin, tout, 0.0)

    @staticmethod
    def login_status() -> str:
        """`codex login status`, for the setup check."""
        cmd = shutil.which(get_settings().codex_command)
        if not cmd:
            return "not installed"
        try:
            p = subprocess.run([cmd, "login", "status"], capture_output=True, text=True, timeout=30)
            return (p.stdout or p.stderr).strip()[:200]
        except Exception as e:  # noqa: BLE001
            return f"unknown ({type(e).__name__})"
