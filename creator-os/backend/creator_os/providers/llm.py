"""LLM provider abstraction with ordered fallback, per-call cost tracking and
model selection by task complexity. No vendor is hard-coded: the chain comes
from CREATOR_OS_LLM_CHAIN.

The `offline` provider is a deliberate last resort: it cannot write free text,
so agents fall back to their deterministic composition logic when the chain
contains only `offline` (useful for tests and for running without any key)."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

import httpx

from .. import costs
from ..config import get_settings
from ..logging_setup import get_logger, run_ctx
from ..secrets_store import resolve
from . import gemini_oauth

log = get_logger("llm")


class ProviderUnavailable(RuntimeError):
    pass


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    usd: float = 0.0
    grounding: list[dict] = field(default_factory=list)

    def json(self):
        return parse_json(self.text)


def parse_json(text: str):
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        t = m.group(1)
    start = min([i for i in (t.find("{"), t.find("[")) if i >= 0], default=0)
    return json.loads(t[start:])


class LLMProvider:
    name = "base"
    supports_grounding = False  # can search the web for research and fact-checking

    def available(self) -> bool:
        return False

    def generate(self, prompt: str, system: str = "", complexity: str = "fast", json_mode: bool = False, grounded: bool = False) -> LLMResult:
        raise NotImplementedError


class GeminiProvider(LLMProvider):
    name = "gemini"
    supports_grounding = True  # Google Search grounding
    url = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def _key(self) -> str:
        return resolve("gemini_api_key", get_settings().gemini_api_key.get_secret_value())

    def auth_mode(self) -> str | None:
        """An API key wins; otherwise a Google sign-in (OAuth) token if connected."""
        if self._key():
            return "api_key"
        return "oauth" if gemini_oauth.is_connected() else None

    def available(self) -> bool:
        return self.auth_mode() is not None

    def _headers(self, force_refresh: bool = False) -> dict:
        if self.auth_mode() == "api_key":
            return {"x-goog-api-key": self._key()}
        return gemini_oauth.auth_headers(force_refresh=force_refresh)

    def _post(self, url: str, body: dict) -> httpx.Response:
        try:
            try:
                return _post_with_retry(url, json=body, headers=self._headers())
            except httpx.HTTPStatusError as e:
                if e.response.status_code != 401 or self.auth_mode() != "oauth":
                    raise
                return _post_with_retry(url, json=body, headers=self._headers(force_refresh=True))
        except httpx.HTTPStatusError as e:
            try:
                msg = e.response.json().get("error", {}).get("message", "")
            except ValueError:
                msg = e.response.text[:300]
            raise RuntimeError(f"Gemini HTTP {e.response.status_code}: {msg}") from e

    def generate(self, prompt, system="", complexity="fast", json_mode=False, grounded=False):
        st = get_settings()
        model = st.gemini_model_smart if complexity == "smart" else st.gemini_model_fast
        body: dict = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        gen: dict = {"temperature": 0.8 if complexity == "smart" else 0.4}
        if json_mode and not grounded:  # grounding cannot be combined with JSON mime type
            gen["responseMimeType"] = "application/json"
        body["generationConfig"] = gen
        if grounded:
            body["tools"] = [{"google_search": {}}]
        est = 0.0 if st.gemini_free_tier else costs.token_cost(model, len(prompt) // 3, 8000)
        costs.check_paid_call(est)
        r = self._post(self.url.format(model=model), body)
        data = r.json()
        cand = (data.get("candidates") or [{}])[0]
        text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []))
        usage = data.get("usageMetadata", {})
        tin, tout = usage.get("promptTokenCount", 0), usage.get("candidatesTokenCount", 0)
        usd = 0.0 if st.gemini_free_tier else costs.token_cost(model, tin, tout)
        grounding = []
        for ch in cand.get("groundingMetadata", {}).get("groundingChunks", []) or []:
            web = ch.get("web") or {}
            if web.get("uri"):
                grounding.append({"title": web.get("title", ""), "url": web["uri"]})
        costs.record("gemini", model, {"tokens_in": tin, "tokens_out": tout, "grounded": grounded}, usd, run_id=run_ctx.get() or None)
        if not text:
            raise RuntimeError(f"Gemini returned no text: {str(data)[:300]}")
        return LLMResult(text, self.name, model, tin, tout, usd, grounding)


class OpenRouterProvider(LLMProvider):
    name = "openrouter"

    def _key(self) -> str:
        return resolve("openrouter_api_key", get_settings().openrouter_api_key.get_secret_value())

    def available(self) -> bool:
        return bool(self._key())

    def generate(self, prompt, system="", complexity="fast", json_mode=False, grounded=False):
        st = get_settings()
        model = st.openrouter_model
        is_free = model.endswith(":free")
        costs.check_paid_call(0.0 if is_free else 0.05)
        msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        body: dict = {"model": model, "messages": msgs}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        r = _post_with_retry("https://openrouter.ai/api/v1/chat/completions", json=body, headers={"Authorization": f"Bearer {self._key()}"})
        data = r.json()
        text = data["choices"][0]["message"]["content"]
        u = data.get("usage", {})
        usd = float(u.get("cost", 0.0) or 0.0)
        costs.record("openrouter", model, u, usd, run_id=run_ctx.get() or None)
        return LLMResult(text, self.name, model, u.get("prompt_tokens", 0), u.get("completion_tokens", 0), usd)


class BedrockProvider(LLMProvider):
    """AWS Bedrock via the Converse API. Always treated as paid."""

    name = "bedrock"

    def available(self) -> bool:
        st = get_settings()
        if not (st.bedrock_region and st.bedrock_model):
            return False
        try:
            import boto3  # noqa: F401
        except ImportError:
            return False
        return True

    def generate(self, prompt, system="", complexity="fast", json_mode=False, grounded=False):
        import boto3

        st = get_settings()
        costs.check_paid_call(0.05)
        client = boto3.client("bedrock-runtime", region_name=st.bedrock_region)
        resp = client.converse(
            modelId=st.bedrock_model,
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            system=[{"text": system}] if system else [],
        )
        text = resp["output"]["message"]["content"][0]["text"]
        u = resp.get("usage", {})
        costs.record("bedrock", st.bedrock_model, u, 0.0, run_id=run_ctx.get() or None)  # price via your AWS bill
        return LLMResult(text, self.name, st.bedrock_model, u.get("inputTokens", 0), u.get("outputTokens", 0))


class OfflineProvider(LLMProvider):
    name = "offline"

    def available(self) -> bool:
        return False  # never produces free text; signals agents to use deterministic logic


# Imported here because they subclass LLMProvider above.
from .assistant import AssistantProvider, StopRequested as AssistantStop  # noqa: E402
from .cli_llm import ClaudeCodeProvider, CodexProvider  # noqa: E402

PROVIDERS = {p.name: p for p in (ClaudeCodeProvider, CodexProvider, AssistantProvider, GeminiProvider, OpenRouterProvider,
                                 BedrockProvider, OfflineProvider)}
SUBSCRIPTION_PROVIDERS = {"claude_code", "codex", "assistant"}


def chain_with_preference(prefer: str, base: str | None = None) -> str:
    """The configured chain with `prefer` moved to the front; every other provider stays as a fallback."""
    if prefer not in PROVIDERS or prefer == "offline":
        raise ValueError(f"llm_provider must be one of {sorted(set(PROVIDERS) - {'offline'})}")
    names = [n.strip() for n in (base or get_settings().llm_chain).split(",") if n.strip()]
    return ",".join([prefer, *[n for n in names if n != prefer]])


def _run_chain() -> str | dict | None:
    """A run started with a preferred provider keeps that order for all its steps, including after a resume."""
    run_id = run_ctx.get()
    if not run_id:
        return None
    from ..db import Run, session

    with session() as s:
        r = s.get(Run, run_id)
        params = (r.params or {}) if r else {}
        return params["studio_route"] if "studio_route" in params else params.get("llm_chain")


class LLMChain:
    def __init__(self, chain: str | None = None):
        configured = _run_chain()
        if isinstance(configured, dict):
            from .studio_route import providers
            self.providers = providers(configured)
            return
        names = [n.strip() for n in (chain or configured or get_settings().llm_chain).split(",") if n.strip()]
        self.providers = [PROVIDERS[n]() for n in names if n in PROVIDERS]

    def available(self, grounded: bool = False) -> bool:
        return any(p.available() and (p.supports_grounding or not grounded) for p in self.providers)

    def active(self, grounded: bool = False) -> str | None:
        """Name of the provider the next call would try first."""
        return next((p.name for p in self.providers if p.available() and (p.supports_grounding or not grounded)), None)

    def generate(self, prompt: str, system: str = "", complexity: str = "fast", json_mode: bool = False, grounded: bool = False) -> LLMResult:
        """grounded=True needs live web search, so providers that can't search are skipped
        rather than letting them answer research or fact-checks from memory."""
        errors = []
        for p in self.providers:
            if not p.available() or (grounded and not p.supports_grounding):
                continue
            try:
                res = p.generate(prompt, system, complexity, json_mode, grounded)
                if json_mode:
                    res.json()  # validate; malformed JSON falls through to next provider
                return res
            except (costs.BudgetExceeded, costs.PaidCallsDisabled, AssistantStop):
                raise
            except Exception as e:  # provider fallback
                log.warning("provider failed, falling back", extra={"data": {"provider": p.name, "error": str(e)[:300]}})
                errors.append(f"{p.name}: {e}")
        raise ProviderUnavailable("No LLM provider succeeded. " + "; ".join(errors or ["none configured"]))


def _post_with_retry(url: str, json: dict, headers: dict, attempts: int = 4) -> httpx.Response:
    delay = 2.0
    for i in range(attempts):
        try:
            r = httpx.post(url, json=json, headers=headers, timeout=180)
            if r.status_code in (429, 500, 502, 503, 504) and i < attempts - 1:
                time.sleep(delay)
                delay *= 2
                continue
            r.raise_for_status()
            return r
        except httpx.TransportError:
            if i == attempts - 1:
                raise
            time.sleep(delay)
            delay *= 2
    raise RuntimeError("unreachable")
