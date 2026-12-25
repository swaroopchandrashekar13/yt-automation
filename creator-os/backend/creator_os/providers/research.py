"""Research providers.

* seed_pack       - curated, offline fact packs (seed/knowledge/*.json). Each fact
                    carries its source list. Used for tests and when no live
                    research provider is configured.
* gemini_grounded - Gemini with Google Search grounding. Returns facts with the
                    URLs Gemini actually grounded on.
* live_research   - any provider in the LLM chain that can search the web: Claude Code
                    or Codex signed in with your plan, the chat assistant over MCP, or
                    Gemini. Sources it cites that don't come with grounding metadata are
                    checked to exist (CREATOR_OS_VERIFY_SOURCE_URLS).
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from ..config import get_settings
from ..logging_setup import get_logger
from .llm import GeminiProvider, LLMChain, ProviderUnavailable

log = get_logger("research")

SEED_DIR = Path(__file__).resolve().parents[3] / "seed" / "knowledge"


def load_seed_packs(seed_dir: Path | None = None) -> list[dict]:
    d = seed_dir or SEED_DIR
    packs = []
    for p in sorted(d.glob("*.json")):
        try:
            pack = json.loads(p.read_text(encoding="utf-8"))
            pack["_provider"] = "seed_pack"
            packs.append(pack)
        except json.JSONDecodeError as e:
            log.warning("bad seed pack", extra={"data": {"file": p.name, "error": str(e)}})
    return packs


def seed_pack(slug: str) -> dict | None:
    for p in load_seed_packs():
        if p["slug"] == slug:
            return p
    return None


RESEARCH_PROMPT = """Research this YouTube video topic using web search: "{title}".
Angle: {angle}

Return ONLY JSON with this shape:
{{"sections":[{{"id":"hook","title":"..."}}, ...5-7 sections...],
  "sources":[{{"id":"s1","title":"...","url":"https://...","publisher":"...","reliability":"official|academic|reference|news|primary"}}],
  "facts":[{{"id":"f1","section":"<section id>","claim":"one checkable factual sentence","sources":["s1"]}}]}}
Rules: 14-24 facts. Every fact must cite at least one source you actually found.
Prefer official, academic and reference sources. Never invent statistics.
Cite the original report or the official page itself, not a news copy or an encyclopedia entry about it; use an encyclopedia only to find them.
If sources disagree, give the range in the claim. Don't name websites or encyclopedias in a claim.
Include the physical facts a viewer needs to picture it: what the thing looked like, its size and parts, what broke first and what moved."""


# For stories about people (studio channels). The fact-checker doesn't accept a claim that rests on news reports alone, and
# an interview with the person is a first-hand source, not a news report.
PEOPLE_SOURCES = """
Sources for a story about people. Label "reliability" by what the source is, not by who published it:
- "primary": first-hand. The person's own words (an interview with them, a memoir, a letter, testimony) or a document made at the time
  (a contract, log, filing, court record, or a newspaper reporting it as it happened). An interview in a newspaper is primary for what the person says.
- "official": an inquiry, a government or company record. "academic": a scholarly book or paper. "reference": a museum, archive, encyclopedia or biography.
- "news": a later article retelling the story without first-hand material. Never label one higher than it is.
Cover the whole story, above all what the person did or decided at the key moment, why, and how it turned out: find the best source for those first.
Claims that rest only on "news" will be thrown out, so find the first-hand, official, academic or reference source behind each fact and cite it,
and cite two independent sources for numbers, dates and times. When only the person's own account supports something, say so in the claim ("By his own account, ...")."""


def gemini_grounded(title: str, angle: str) -> dict:
    g = GeminiProvider()
    if not g.available():
        raise ProviderUnavailable("Gemini key not configured")
    res = g.generate(RESEARCH_PROMPT.format(title=title, angle=angle), complexity="smart", grounded=True)
    dossier = res.json()
    dossier["_provider"] = "gemini_grounded"
    dossier["_grounding"] = res.grounding
    # Keep only sources that Gemini actually grounded on (or that the model cited
    # and grounding confirmed by domain); flag the rest for the fact-checker.
    grounded_urls = {g["url"] for g in res.grounding}
    for s in dossier.get("sources", []):
        s["grounded"] = s.get("url") in grounded_urls
    return dossier


def live_research(title: str, angle: str, channel_note: str = "") -> dict:
    """Research with the first provider in the chain that can search the web.
    channel_note: what a studio channel needs from the facts (its profile's script.research)."""
    chain = LLMChain()
    if not chain.available(grounded=True):
        raise ProviderUnavailable("No LLM provider that can search the web is set up (Claude Code, Codex, a connected chat assistant or Gemini).")
    prompt = RESEARCH_PROMPT.format(title=title, angle=angle or "(choose the clearest angle)")
    if channel_note:
        prompt += f"\nWhat this channel needs most: {channel_note}\n{PEOPLE_SOURCES}"
    res = chain.generate(prompt, complexity="smart",
                         grounded=True, json_mode=True)
    dossier = res.json()
    if not isinstance(dossier, dict) or not dossier.get("facts"):
        raise ValueError(f"{res.provider} returned research without facts")
    dossier["_provider"] = f"{res.provider}_grounded"
    dossier["_model"] = res.model
    if res.grounding:  # Gemini: keep its grounding metadata
        dossier["_grounding"] = res.grounding
        grounded_urls = {g["url"] for g in res.grounding}
        for s in dossier.get("sources", []):
            s["grounded"] = s.get("url") in grounded_urls
    elif get_settings().verify_source_urls:
        check_sources(dossier.get("sources", []))
    return dossier


def _probe(url: str) -> bool | None:
    """True: the page exists. False: it definitely doesn't (404/410, bad host). None: can't tell."""
    if not str(url).startswith(("http://", "https://")):
        return False
    headers = {"User-Agent": "Mozilla/5.0 (compatible; AI-Creator-OS source check)"}
    try:
        with httpx.Client(follow_redirects=True, timeout=10, headers=headers) as c:
            r = c.head(url)
            if r.status_code in (403, 405, 501) or r.status_code >= 500:
                r = c.get(url)
    except httpx.ConnectError:
        return False  # host doesn't resolve or refuses connections
    except httpx.HTTPError:
        return None
    if r.status_code < 400 or r.status_code in (401, 403, 429):  # exists, may block bots
        return True
    if r.status_code in (404, 410):
        return False
    return None


def check_sources(sources: list[dict]) -> list[dict]:
    """Mark each source `reachable` True/False/None. The fact-checker drops sources marked False."""
    urls = [s.get("url", "") for s in sources]
    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(_probe, urls))
    for s, ok in zip(sources, results):
        s["reachable"] = ok
    dead = [s.get("url") for s in sources if s.get("reachable") is False]
    if dead:
        log.warning("cited sources not found", extra={"data": {"urls": dead[:10]}})
    return sources
