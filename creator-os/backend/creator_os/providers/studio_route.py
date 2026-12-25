"""Frozen per-run subscription routing for the owner's personal studio."""
import json
import subprocess
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..config import get_settings
from ..logging_setup import agent_ctx
from .cli_llm import ClaudeCodeProvider, CodexProvider

Model = Annotated[str, Field(pattern=r"^([a-zA-Z0-9][a-zA-Z0-9_.-]{0,63})?$")]


class Route(BaseModel):
    model_config = ConfigDict(extra="forbid")
    primary: Literal["codex", "claude"] = "codex"
    mode: Literal["split", "fallback", "single"] = "split"
    codex_model: Model = ""
    claude_model: Model = ""


def safe_settings():
    st = get_settings()
    return (st.subscription_only and not st.allow_paid_calls and not st.codex_extra_args.strip()
            and not st.claude_code_extra_args.strip())


class Personal:
    def __init__(self, model):
        self.selected = model

    def _model(self, complexity):
        return self.selected

    def _env(self):
        env = super()._env()
        for key in list(env):
            if key.upper().startswith(("ANTHROPIC_", "CLAUDE_CODE_USE_", "OPENAI_", "CODEX_API_")) or key.upper() in (
                "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR", "CLAUDE_CODE_API_KEY_HELPER",
            ):
                env.pop(key)
        return env

    def available(self):
        return safe_settings() and super().available()

    def generate(self, *args, **kwargs):
        if not self.available():
            raise RuntimeError("Subscription-only settings required")
        is_codex = self.name == "codex"
        command = ["login", "status"] if is_codex else ["auth", "status", "--json"]
        status = subprocess.run([self.command(), *command], env=self._env(), stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=30, check=True)
        if is_codex:
            if "logged in using chatgpt" not in (status.stdout + status.stderr).lower():
                raise RuntimeError("Sign in with ChatGPT first")
        else:
            account = json.loads(status.stdout)
            if not (account.get("loggedIn") and account.get("authMethod") == "claude.ai"
                    and account.get("subscriptionType") in ("pro", "max")):
                raise RuntimeError("Sign in with the owner's Claude subscription first")
        return super().generate(*args, **kwargs)


class PersonalClaude(Personal, ClaudeCodeProvider):
    pass


class PersonalCodex(Personal, CodexProvider):
    pass


def providers(route: dict):
    prefs = Route.model_validate(route)
    pair = [PersonalCodex(prefs.codex_model), PersonalClaude(prefs.claude_model)]
    if prefs.primary == "claude":
        pair.reverse()
    if prefs.mode == "split" and agent_ctx.get() in {"scriptwriter", "seo"}:
        pair.reverse()
    return pair[:1] if prefs.mode == "single" else pair
