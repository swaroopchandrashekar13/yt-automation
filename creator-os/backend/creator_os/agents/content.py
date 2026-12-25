"""Research and content agents: topic discovery, research, fact-checking,
scriptwriting, storyboarding and content quality."""
from __future__ import annotations

import re
from pathlib import Path

from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import episode
from ..db import ResearchSource, Script, Topic, session
from ..media.graphics import spec_problems
from ..providers import research as research_providers
from ..providers.llm import LLMChain
from .base import Agent, NonRetryable
from .common import WPM, content_hash, jaccard, load_json, run_dir, save_json, sentences, shingles, slugify, words
from .director import SOURCE_NAMES, direct
from .director import SYSTEM as DIRECTOR_PROMPT
from .visuals import infer_visual, plan_visuals  # noqa: F401  (infer_visual: one beat on its own)

RELIABLE = {"official", "academic", "primary", "peer-reviewed", "reference"}


# =========================================================================== Topic discovery
class TopicIn(BaseModel):
    niche: str = ""
    exclude_slugs: list[str] = Field(default_factory=list)
    preferred_slug: str | None = None
    custom_title: str = ""  # a topic the owner (or their chat assistant) asked for; researched live
    custom_angle: str = ""


class TopicOut(BaseModel):
    topic_id: str
    slug: str
    title: str
    angle: str
    format: str
    score: float
    breakdown: dict
    candidates: list[dict]
    signal_source: str


WEIGHTS = {"evergreen": 0.25, "story_strength": 0.25, "visual_potential": 0.2, "low_cost": 0.1, "novelty": 0.2}


class TopicDiscoveryAgent(Agent[TopicIn, TopicOut]):
    name = "topic_discovery"
    responsibility = "Find candidate video topics, score them, avoid repeats, and select one for production."
    system_prompt = "You propose original, evergreen, evidence-based video topics. Never repeat a produced topic."
    input_model, output_model = TopicIn, TopicOut
    permissions = frozenset({"llm", "web_research", "youtube_read", "db_write"})

    def execute(self, p: TopicIn, run_id: str) -> TopicOut:
        if p.custom_title.strip() and not research_providers.seed_pack(slugify(p.custom_title)):
            return self._custom(p, run_id)
        if p.custom_title.strip():
            p = p.model_copy(update={"preferred_slug": slugify(p.custom_title)})
        with session() as s:
            produced = {t.slug for t in s.execute(select(Topic).where(Topic.status == "produced")).scalars()}
        exclude = produced | set(p.exclude_slugs)
        cands = []
        for pack in research_providers.load_seed_packs():
            sig = pack.get("signals", {})
            novelty = 0.0 if pack["slug"] in exclude else 1.0
            parts = {
                "evergreen": sig.get("evergreen", 0.5),
                "story_strength": sig.get("story_strength", 0.5),
                "visual_potential": sig.get("visual_potential", 0.5),
                "low_cost": 1 - sig.get("production_cost", 0.5),
                "novelty": novelty,
            }
            score = round(sum(WEIGHTS[k] * v for k, v in parts.items()), 4)
            cands.append({"slug": pack["slug"], "title": pack["title"], "angle": pack.get("angle", ""), "format": pack.get("format", "explainer"),
                          "category": pack.get("category", ""), "score": score, "breakdown": parts, "excluded": pack["slug"] in exclude,
                          "assumption": sig.get("assumption_note", "")})
        self.note_call(provider="seed_pack", candidates=len(cands))
        eligible = [c for c in cands if not c["excluded"]]
        if p.niche:
            in_niche = [c for c in eligible if p.niche.lower() in (c["category"] + " " + c["title"]).lower()]
            eligible = in_niche or eligible
        if not eligible:
            raise NonRetryable("No unproduced topics left in the candidate pool. Add seed packs or configure an LLM provider to generate new ideas.")
        if p.preferred_slug:
            chosen = next((c for c in eligible if c["slug"] == p.preferred_slug), None) or max(eligible, key=lambda c: c["score"])
        else:
            chosen = max(eligible, key=lambda c: c["score"])
        with session() as s:
            t = s.execute(select(Topic).where(Topic.slug == chosen["slug"])).scalar_one_or_none()
            if not t:
                t = Topic(slug=chosen["slug"], title=chosen["title"], angle=chosen["angle"], format=chosen["format"])
                s.add(t)
            t.score, t.score_breakdown, t.status, t.run_id = chosen["score"], chosen["breakdown"], "selected", run_id
            s.flush()
            tid = t.id
        return TopicOut(topic_id=tid, slug=chosen["slug"], title=chosen["title"], angle=chosen["angle"], format=chosen["format"],
                        score=chosen["score"], breakdown=chosen["breakdown"], candidates=sorted(cands, key=lambda c: -c["score"]),
                        signal_source="seed_pack editor estimates (not measured audience data)")

    def _custom(self, p: TopicIn, run_id: str) -> TopicOut:
        title, angle = p.custom_title.strip()[:150], p.custom_angle.strip()[:300]
        slug = slugify(title)
        if not slug:
            raise NonRetryable("The requested topic title needs some letters or numbers.")
        with session() as s:
            t = s.execute(select(Topic).where(Topic.slug == slug)).scalar_one_or_none()
            if t and t.status == "produced":
                raise NonRetryable(f"'{title}' was already produced (run {t.run_id}). Pick a different topic or angle.")
            if not t:
                t = Topic(slug=slug, title=title, angle=angle, format="explainer")
                s.add(t)
            t.angle = angle or t.angle
            t.score, t.score_breakdown, t.status, t.run_id = 0.0, {"requested_by_owner": True}, "selected", run_id
            s.flush()
            tid = t.id
        self.note_call(provider="owner_request")
        return TopicOut(topic_id=tid, slug=slug, title=title, angle=angle, format="explainer", score=0.0,
                        breakdown={"requested_by_owner": True}, candidates=[], signal_source="requested by the owner (not scored)")


# =========================================================================== Research
class ResearchIn(BaseModel):
    topic_id: str
    slug: str
    title: str
    angle: str = ""
    channel: dict = Field(default_factory=dict)  # the studio channel this story is for (see channel_brief)
    brief: str = ""  # what this episode format needs from the research (episode.RESEARCH_BRIEF for the engineer's cut)


class ResearchOut(BaseModel):
    dossier_path: str
    provider: str
    n_facts: int
    n_sources: int


class ResearchAgent(Agent[ResearchIn, ResearchOut]):
    name = "research"
    responsibility = "Collect reliable sources and checkable facts for the selected topic."
    system_prompt = research_providers.RESEARCH_PROMPT
    input_model, output_model = ResearchIn, ResearchOut
    permissions = frozenset({"llm", "web_research", "db_write"})

    def execute(self, p: ResearchIn, run_id: str) -> ResearchOut:
        dossier = None
        pack = research_providers.seed_pack(p.slug)
        if pack:
            dossier = pack
        else:
            try:
                # Claude Code / Codex on your plan, the chat assistant, or Gemini: whichever can search the web.
                # Seed packs come with narration/visual hints; live research does not.
                note = " ".join(x for x in ((p.channel.get("research") or "").strip(), p.brief.strip()) if x)
                dossier = research_providers.live_research(p.title, p.angle, note)
            except Exception as e:
                raise NonRetryable(f"No research provider could research '{p.title}': {e}") from e
        self.note_call(provider=dossier.get("_provider"))
        dossier.setdefault("title", p.title)
        dossier.setdefault("angle", p.angle)
        path = save_json(run_dir(run_id) / "research" / "dossier.json", dossier)
        with session() as s:
            for src in dossier.get("sources", []):
                s.add(ResearchSource(topic_id=p.topic_id, title=src.get("title", ""), url=src.get("url", ""),
                                     publisher=src.get("publisher", ""), reliability=src.get("reliability", "unknown")))
        return ResearchOut(dossier_path=path, provider=dossier.get("_provider", "unknown"), n_facts=len(dossier.get("facts", [])),
                           n_sources=len(dossier.get("sources", [])))


# =========================================================================== Fact checking
class FactCheckIn(BaseModel):
    dossier_path: str


class FactCheckOut(BaseModel):
    verified_path: str
    method: str
    verified: int
    rejected: list[dict]


NUMBER = re.compile(r"\d")


class FactCheckingAgent(Agent[FactCheckIn, FactCheckOut]):
    name = "fact_check"
    responsibility = "Check every factual claim against its sources; drop anything unsupported or uncertain."
    system_prompt = ("You are a strict fact-checker. For each claim, search for independent reliable sources and answer "
                     "supported, unsupported or uncertain. Prefer official, academic and primary sources.")
    input_model, output_model = FactCheckIn, FactCheckOut
    permissions = frozenset({"llm", "web_research"})

    def execute(self, p: FactCheckIn, run_id: str) -> FactCheckOut:
        d = load_json(p.dossier_path)
        srcs = {s["id"]: s for s in d.get("sources", [])}
        verified, rejected = [], []
        llm = LLMChain()
        live = llm.available(grounded=True) and d.get("_provider") != "seed_pack"
        verdicts = self._llm_verdicts(llm, d["facts"]) if live else {}
        for f in d.get("facts", []):
            cited_all = [srcs[s] for s in f.get("sources", []) if s in srcs]
            cited = [c for c in cited_all if c.get("reachable") is not False]  # drop sources that don't exist
            reasons = []
            if cited_all and not cited:
                reasons.append("cited sources could not be found online")
            elif not cited:
                reasons.append("no source cited")
            reliable = [s for s in cited if s.get("reliability") in RELIABLE]
            if cited and not reliable:
                reasons.append("no reliable source among citations")
            if NUMBER.search(f.get("claim", "")) and len(cited) < 2 and not any(s.get("reliability") in {"primary", "official", "academic", "peer-reviewed"} for s in cited):
                reasons.append("numeric claim needs a primary/official source or two independent sources")
            if live:
                v = verdicts.get(f["id"], "uncertain")
                if v != "supported":
                    reasons.append(f"live check verdict: {v}")
            if reasons:
                rejected.append({"id": f["id"], "claim": f.get("claim"), "reasons": reasons})
            else:
                f["verification"] = {"method": "llm_grounded" if live else "citation_audit", "sources": [s["url"] for s in cited]}
                verified.append(f)
        if len(verified) < 6:
            raise NonRetryable(f"Only {len(verified)} claims survived fact-checking; not enough for a video.")
        d["facts"] = verified
        d["fact_check"] = {"method": "llm_grounded" if live else "citation_audit", "rejected": rejected,
                           "note": None if live else "Seed-pack claims were audited for reliable citations; sources were not re-fetched in this run. Set up Claude Code, Codex, a connected chat assistant or Gemini to re-verify claims live."}
        path = save_json(Path(p.dossier_path).with_name("verified.json"), d)
        return FactCheckOut(verified_path=path, method=d["fact_check"]["method"], verified=len(verified), rejected=rejected)

    def _llm_verdicts(self, llm, facts) -> dict:
        claims = "\n".join(f'{f["id"]}: {f["claim"]}' for f in facts)
        prompt = f"Check each claim using web search. Return ONLY JSON {{\"<id>\": \"supported|unsupported|uncertain\"}}.\n\n{claims}"
        res = llm.generate(prompt, system=self.system_prompt, complexity="smart", grounded=True, json_mode=True)
        self.note_call(provider=res.provider, model=res.model, tokens_out=res.tokens_out)
        try:
            return res.json()
        except Exception:
            return {}


# =========================================================================== Script
class ScriptIn(BaseModel):
    topic_id: str
    verified_path: str
    feedback: list[str] = Field(default_factory=list)
    provided: dict | None = None  # a script written in a chat assistant (Claude Desktop via MCP)
    channel: dict = Field(default_factory=dict)  # the studio channel this story is for; empty = this app's own channel
    episode_format: str = "classic"  # engineers_cut: six parts, 12-20 minutes, a three-part Shorts series (see episode.py)


class ScriptOut(BaseModel):
    script_id: str
    script_path: str
    word_count: int
    est_duration_s: float
    provider: str


SCRIPT_PROMPT = """Write an original YouTube documentary script from ONLY these verified facts.
Title idea: {title}
Angle: {angle}
Sections: {sections}
Facts (id: claim):
{facts}
{feedback}
Return ONLY JSON: {{"title": "...", "sections": [{{"id": "...", "title": "...", "beats": [{{"fact_ids": ["f1"], "text": "spoken narration"}}]}}],
"shorts": [{{"title": "...?", "hook": "...", "fact_ids": ["f1"], "lines": ["..."], "payoff": "..."}}]}}
Rules: the first two sentences state the consequence and name the specific flaw the title promises (viewers decide in the
first seconds whether the video delivers what the title and thumbnail promised); no greeting, channel intro or "in this video";
plain spoken English; every beat must be supported by the cited fact ids; no claims beyond the facts; no padding: length follows
the material; end with what changed afterwards because of this failure.
3 Shorts, each 20-35 seconds spoken (55-85 words in all) and standing alone: "title" is the one question a viewer would ask
about the most striking moment (under 50 characters, ends with "?"); "hook" is one sentence of at most 14 words that drops the
viewer into that moment as it happens (no "did you know", no greeting); "lines" are 1-3 short spoken sentences carrying 1-2 of
the facts. Give a concrete answer in lines[0]. Keep hook plus first answer within 18 words. Start with what moved,
failed or was decided, before dates or measurements. The payoff explains the consequence or a second surprise.
Prefer moments with a person under pressure: a warning ignored, an order given, a decision made.
Never name Wikipedia, a website or "sources" in the narration: name who found something out (the inquiry, the accident board,
the engineers) or just state it; where figures differ, give one range in a single sentence. Each beat describes something a
viewer could see: a place, a part, a movement, a moment."""


CHANNEL_SCRIPT_PROMPT = """Write an original YouTube documentary script for the channel {name} from ONLY these verified facts.
Title idea: {title}
Angle: {angle}
Sections from the research: {sections}
Facts (id: claim):
{facts}
{feedback}
What this channel is: {about}
How it sounds: {tone}
How it opens: {opening}
How it is built: {structure}
How it ends: {ending}
Length: {min_words} to {max_words} words of narration in all. If the facts can't fill that without padding, write less.
Return ONLY JSON: {{"title": "...", "sections": [{{"id": "...", "title": "...", "beats": [{{"fact_ids": ["f1"], "text": "spoken narration"}}]}}],
"shorts": [{{"title": "...?", "hook": "...", "fact_ids": ["f1"], "lines": ["..."], "payoff": "..."}}]}}
Rules: at least 3 sections. Follow the opening, structure and ending above: they are what makes this channel different from others.
No greeting, channel intro or "in this video". Plain spoken English, at most 28 words a sentence on average. Every beat is supported
by the fact ids it cites; no claims, feelings, motives or quotes beyond the facts. Real people are described only by what is
documented. No padding and no near-duplicate sentences. Tell the whole story: say plainly what the person did or decided and how it turned out,
and answer whatever the opening and the title make the viewer ask. The first beat contains a number, a question, or is under 45 words.
"title" is accurate and specific, under 70 characters, with no hype. Section titles are at most 40 characters and are read aloud.
Shorts: 2 or 3, each 20-35 seconds spoken and standing alone: a question as title, a hook of at most 14 words, 1-3 short lines, a payoff.
Never name Wikipedia, a website or "sources" in the narration. Where figures differ, give one range in a single sentence."""

ENGINEERS_CUT_PROMPT = """Write "the engineer's cut": an original 12-20 minute YouTube documentary script for Fatal Flaws, a channel
for students, engineers and curious viewers who want depth, from ONLY these verified facts.
Title idea: {title}
Angle: {angle}
Sections from the research: {sections}
Facts (id: claim):
{facts}
{feedback}
The wedge: show the one number or design decision that made the failure inevitable, then prove it. Most channels tell
these stories as mood (timeline, drama, outcome); this one shows the mechanism.
Build it in these parts, in this order. Give every section a "part" key; a part may take two sections (the warnings often do):
{parts}
Length: {min_words} to {max_words} words of narration in all (12-20 minutes at 150 words a minute). Use the facts fully: the
mechanism needs its numbers worked through in plain words (a ratio, a margin, a speed, a comparison). If the facts can't fill
{min_words} words without padding, write less: the quality review will send it back for more research rather than accept padding.
Do not write the "sources" part: the app adds it from the source list.
The "decide" section is short (60-150 words): put the viewer in the decision-maker's place at the key moment with what they
knew then, ask "What would you have done?" in so many words, and invite an answer in the comments. Its title is "What would you have done?".
Return ONLY JSON: {{"title": "...", "sections": [{{"id": "...", "part": "moment", "title": "...", "beats": [{{"fact_ids": ["f1"], "text": "spoken narration"}}]}}],
"series": {{"story": "short name people know, e.g. Vajont Dam", "question": "the episode's what-would-you-have-done question",
  "parts": [{{"title": "Story, Part 1/3: Question?", "recap": "", "hook": "...", "lines": ["..."], "cliffhanger": "...?", "fact_ids": ["f1"]}}]}}}}
Narration rules: name the decisive number or decision in the first two sentences (the first 30 seconds); no greeting, channel
intro or "in this video"; plain spoken English, at most 28 words a sentence on average; every beat supported by the fact ids
it cites; no claims, feelings, motives or quotes beyond the facts; real people only as documented; no near-duplicate sentences.
Section titles are at most 40 characters and are read aloud. "title" is accurate and specific, under 70 characters, no hype.
Never name Wikipedia, a website or "sources" in the narration: name who found something out (the inquiry, the engineers) or
just state it; where figures differ, give one range in a single sentence. Each beat describes something a viewer could see.
The Shorts series: 3 parts (2 only if the story is thin) told in order, posted on three days in a row, each 25-35 seconds
spoken (55-85 words in all, recap included). Part 1 shows what failed and how. Part 2 shows a documented warning or
decision. Part 3 shows the final chain of events. Each part works as the first one a viewer sees. Open on a visible
action or decision. Answer the title question in lines[0]. Use at most 18 words for hook plus first answer. Cite its
supporting fact FIRST. Save dates and measurements for after the answer unless central to it. Parts 2 and 3 include
a short self-contained "recap" spoken AFTER lines[0]. End with a DIFFERENT question the documentary answers. "title" reads
"Story, Part n/3: Question?" (story first, part second, question third, under 70 characters, no channel name); Part 1's
question is the one most viewers would ask. "hook" is at most 16 words; "lines" are 2-4 short spoken sentences. The app adds
"Part n tomorrow" and "The full story is linked below" itself."""


CHANNEL_DEFAULTS = {"about": "short documentaries", "tone": "clear and factual", "opening": "on the most concrete moment of the story",
                    "structure": "in the order things happened", "ending": "on what changed afterwards"}


def engineers_cut_prompt(**kw) -> str:
    parts = "\n".join(f"- {k}: {what}" for k, what in episode.PARTS if k != "sources")
    return ENGINEERS_CUT_PROMPT.format(parts=parts, min_words=episode.WORDS[0], max_words=episode.WORDS[1], **kw)


def channel_prompt(channel: dict, **kw) -> str:
    """The script prompt for a studio channel. Each channel's profile supplies its own voice, opening, shape and ending."""
    words_ = channel.get("words") or {}
    brief = {k: (channel.get(k) or v) for k, v in CHANNEL_DEFAULTS.items()}
    return CHANNEL_SCRIPT_PROMPT.format(name=channel.get("name", ""), min_words=int(words_.get("min") or 600),
                                        max_words=int(words_.get("max") or 1100), **brief, **kw)


class ScriptwritingAgent(Agent[ScriptIn, ScriptOut]):
    name = "scriptwriter"
    responsibility = "Turn verified facts into an original, well-structured narration script and Shorts ideas."
    system_prompt = "You are a documentary scriptwriter. Clear, vivid, accurate. Never add facts that were not supplied."
    input_model, output_model = ScriptIn, ScriptOut
    permissions = frozenset({"llm", "db_write"})

    def execute(self, p: ScriptIn, run_id: str) -> ScriptOut:
        d = load_json(p.verified_path)
        facts = {f["id"]: f for f in d["facts"]}
        llm = LLMChain()
        if p.provided is not None:
            errors = check_chat_script(p.provided, d, episode.CLASSIC if p.channel else p.episode_format)
            if errors:
                raise NonRetryable("Submitted script is invalid: " + "; ".join(errors))
            script = {"title": p.provided.get("title") or d.get("title"),
                      "sections": [{"id": sec.get("id") or slugify(sec["title"]), "title": sec["title"], "part": sec.get("part"),
                                    "beats": [{"fact_ids": b["fact_ids"], "text": b["text"].strip(),
                                               **({k:b[k] for k in ("label","shot") if k in b} if p.episode_format == episode.QUICK else {})}
                                              for b in sec["beats"]]}
                                   for sec in p.provided["sections"]],
                      "shorts": [{k: sh.get(k) for k in ("title", "hook", "fact_ids", "lines", "payoff")} for sh in p.provided.get("shorts") or []],
                      "series": p.provided.get("series")}
            provider = "chat_assistant"
            self.note_call(provider=provider)
        elif llm.available():
            cut = p.episode_format == episode.ENGINEERS_CUT and not p.channel
            ask = (lambda **kw: channel_prompt(p.channel, **kw)) if p.channel else engineers_cut_prompt if cut else SCRIPT_PROMPT.format
            prompt = ask(
                title=d.get("title"), angle=d.get("angle"), sections=[s["title"] for s in d.get("sections", [])],
                facts="\n".join(f'{f["id"]}: {f["claim"]}' for f in d["facts"]),
                feedback=("Fix these issues from the quality review: " + "; ".join(p.feedback)) if p.feedback else "")
            if p.episode_format == episode.QUICK and not p.channel:
                from ..quick import BRIEF
                prompt += BRIEF
            res = llm.generate(prompt, system=self.system_prompt, complexity="smart", json_mode=True)
            self.note_call(provider=res.provider, model=res.model, tokens_in=res.tokens_in, tokens_out=res.tokens_out)
            script = res.json()
            provider = res.provider
            for sec in script["sections"]:
                sec["beats"] = [b for b in sec["beats"] if all(fid in facts for fid in b.get("fact_ids", [])) and b.get("fact_ids")]
        else:
            script = self._compose_offline(d)
            provider = "offline_composer"
        if p.episode_format == episode.ENGINEERS_CUT and not p.channel:
            script = engineers_cut(script, d)
        script["topic_title"] = d.get("title")
        script.setdefault("working_title", d.get("working_title", ""))
        script["angle"] = d.get("angle")
        script["sources"] = d.get("sources", [])
        script["provider"] = provider
        text = " ".join(b["text"] for s in script["sections"] for b in s["beats"])
        wc = len(words(text))
        h = content_hash({"sections": script["sections"]})
        path = save_json(run_dir(run_id) / "script" / "script.json", script)
        with session() as s:
            existing = s.execute(select(Script).where(Script.content_hash == h)).scalar_one_or_none()
            if existing and existing.run_id != run_id:
                prev_topic = s.get(Topic, existing.topic_id)
                if prev_topic and prev_topic.status == "produced":
                    raise NonRetryable("This exact script was already produced in an earlier run (duplicate prevention).")
                existing.run_id = run_id  # earlier run never finished; adopt its script record
            if not existing:
                rec = Script(topic_id=p.topic_id, run_id=run_id, kind="long", content=script, content_hash=h, fact_check=d.get("fact_check", {}))
                s.add(rec)
                s.flush()
                sid = rec.id
            else:
                sid = existing.id
        return ScriptOut(script_id=sid, script_path=path, word_count=wc, est_duration_s=round(wc / WPM * 60, 1), provider=provider)

    @staticmethod
    def _compose_offline(d: dict) -> dict:
        """Deterministic composition from a curated pack: facts already carry
        narration written for voice-over; the composer orders them by section,
        keeps only verified facts and carries the pack's Shorts plans."""
        by_section: dict[str, list] = {}
        for f in d["facts"]:
            by_section.setdefault(f.get("section", "main"), []).append(f)
        sections = []
        for sec in d.get("sections", [{"id": k, "title": k.title()} for k in by_section]):
            beats = [{"fact_ids": [f["id"]], "text": f.get("narration") or f["claim"], "visual": f.get("visual")} for f in by_section.get(sec["id"], [])]
            if beats:
                sections.append({"id": sec["id"], "title": sec["title"], "beats": beats, **({"part": sec["part"]} if sec.get("part") else {})})
        verified_ids = {f["id"] for f in d["facts"]}
        shorts = [{"title": s["title"], "hook": s["hook"], "fact_ids": [x for x in s["facts"] if x in verified_ids], "payoff": s["payoff"]}
                  for s in d.get("shorts", [])]
        return {"title": d.get("title"), "sections": sections, "shorts": [s for s in shorts if len(s["fact_ids"]) >= 1],
                **({"series": d["series"]} if d.get("series") else {})}


def engineers_cut(script: dict, verified: dict) -> dict:
    """Shape a script as the engineer's cut: the series cleaned and made the run's Shorts, the "decide" section titled
    as the question, and the sources part added from the verified source list (shown on screen as a list)."""
    ids = {f["id"] for f in verified["facts"]}
    script = {**script, "format": episode.ENGINEERS_CUT}
    secs = [dict(sec) for sec in script.get("sections", []) if sec.get("part") != "sources"]
    for sec in secs:
        if sec.get("part") == "decide":
            sec["title"] = episode.DECIDE_TITLE
    secs.append(sources_section(verified))
    script["sections"] = secs
    series = episode.normalise_series(script.get("series"), ids, story=str(verified.get("series", {}).get("story") or ""))
    script["series"] = series
    if series:
        script["shorts"] = episode.as_shorts(series)
    return script


def sources_section(verified: dict) -> dict:
    """The sixth part: who the facts come from, said once and listed on screen. Its beat cites every fact it covers."""
    used = {s for f in verified["facts"] for s in f.get("sources", [])}
    srcs = [s for s in verified.get("sources", []) if s.get("id") in used] or verified.get("sources", [])
    strong = [s for s in srcs if s.get("reliability") in {"official", "academic", "primary", "peer-reviewed"}] or srcs
    names = list(dict.fromkeys(str(s.get("publisher") or "").strip() for s in strong if s.get("publisher")))
    names = [n for n in names if not SOURCE_NAMES.search(n)][:3]
    who = (", ".join(names[:-1]) + f" and {names[-1]}") if len(names) > 1 else (names[0] if names else "the records listed here")
    text = (f"Everything in this film comes from published records, among them {who}. "
            "Every source is on screen now, and linked in the description, so you can check each number yourself.")
    lines = [episode_source_line(s) for s in srcs][:5]
    return {"id": "sources", "part": "sources", "title": "Sources",
            "beats": [{"fact_ids": [f["id"] for f in verified["facts"]][:12], "text": text, "kind": "sources",
                       "visual": {"type": "text_reveal", "headline": "Sources", "lines": lines}}]}


def episode_source_line(src: dict) -> str:
    title, pub = str(src.get("title") or "").strip(), str(src.get("publisher") or "").strip()
    line = f"{pub}: {title}" if pub and pub.lower() not in title.lower() else title or pub
    return line if len(line) <= 70 else line[:67].rsplit(" ", 1)[0] + "..."


# --------------------------------------------------------------------------- chat-written scripts
CHAT_SCRIPT_RULES = [
    "Use ONLY the facts listed here. Every beat cites the fact ids it narrates in fact_ids; never add other claims.",
    "At least 3 sections and at least 250 words of narration in total; length follows the material, no padding.",
    "Plain spoken English for a voice-over: average sentence length at most 28 words.",
    "Open with a concrete hook in the first two sentences (a number, a question, or a short punchy line) that states the "
    "consequence and names the flaw the title promises; no greeting, channel intro or 'in this video'.",
    "End with what changed afterwards because of this failure (the lesson), in one or two sentences.",
    "No near-duplicate sentences, and do not reuse wording from earlier videos.",
    "Never name Wikipedia or another website in the narration; name who found something out (the inquiry, the engineers) or just state it.",
    "At least 2 Shorts ideas (3 is better), each standalone: a question as title, a hook of at most 14 words that starts in the "
    "striking moment, 1-3 short 'lines', a payoff showing the consequence. Answer in lines[0], within 18 words including the hook. Cite its fact first. 20-35 seconds, 1-2 fact_ids.",
    "Vary the material: beats with numbers become charts, multi-sentence beats become text reveals, so mix them.",
]

CHAT_SCRIPT_SCHEMA = {
    "title": "video title idea",
    "sections": [{"id": "section-id", "title": "Section title",
                  "beats": [{"fact_ids": ["f1"], "text": "Spoken narration for this beat."}]}],
    "shorts": [{"title": "Short title as a question?", "hook": "First line", "fact_ids": ["f1"], "lines": ["Spoken line."], "payoff": "Closing line"}],
}


ENGINEERS_CUT_RULES = [
    "This is the engineer's cut: 1,800 to 3,000 words of narration (12-20 minutes). Show the one number or decision that made the failure inevitable, then prove it.",
    "Give every section a 'part' key and follow the parts in this order (a part may take two sections): "
    + "; ".join(f"{k}: {what}" for k, what in episode.PARTS if k != "sources") + ". Don't write the 'sources' part: the app adds it.",
    "Name the decisive number in the first two sentences; give the mechanism its numbers; the 'decide' section asks 'What would you have done?'.",
    "Instead of 'shorts', write 'series': {story, question, parts: [3 parts (2 for a thin story), each {title 'Story, Part n/3: Question?', "
    "recap (parts 2 and 3: one line summing up the part before), hook (at most 16 words), lines (2-4 short sentences), cliffhanger (an open question ending in '?'), fact_ids}]}. "
    "Each part is 55-85 spoken words. Show the mechanism, a documented warning or decision, then the last hours across the three parts. "
    "Each stands alone. Answer its title in lines[0] within 18 words including the hook. Cite its fact first. The recap follows lines[0]. End on a different question.",
]


def chat_script_brief(verified_path: str, feedback: list[str] | None = None, attempt: int = 0, episode_format: str = "classic") -> dict:
    """Everything a chat assistant needs to write the script for this run."""
    d = load_json(verified_path)
    if episode_format == episode.ENGINEERS_CUT:
        rules = [r for r in CHAT_SCRIPT_RULES if not r.startswith(("At least 3 sections", "At least 2 Shorts"))] + ENGINEERS_CUT_RULES
        schema = {**{k: v for k, v in CHAT_SCRIPT_SCHEMA.items() if k != "shorts"},
                  "sections": [{"id": "section-id", "part": "moment", "title": "Section title",
                                "beats": [{"fact_ids": ["f1"], "text": "Spoken narration for this beat."}]}],
                  "series": {"story": "Vajont Dam", "question": "What would you have done?",
                             "parts": [{"title": "Vajont Dam, Part 1/3: Did the Vajont Dam Break?", "recap": "", "hook": "First line",
                                        "lines": ["Spoken line."], "cliffhanger": "An open question?", "fact_ids": ["f1"]}]}}
    else:
        rules, schema = CHAT_SCRIPT_RULES, CHAT_SCRIPT_SCHEMA
        if episode_format == episode.QUICK:
            from ..quick import BRIEF
            rules = [r for r in rules if not r.startswith("At least 3 sections")] + [BRIEF]
    return {
        "topic": d.get("title"), "angle": d.get("angle"), "attempt": attempt,
        "feedback_from_quality_review": feedback or [],
        "suggested_sections": [{"id": s["id"], "title": s["title"]} for s in d.get("sections", [])],
        "facts": [{"id": f["id"], "claim": f["claim"], "section": f.get("section"), "has_visual": bool(f.get("visual"))} for f in d["facts"]],
        "shorts_ideas_from_research": [{"title": s.get("title"), "hook": s.get("hook"), "fact_ids": s.get("facts", []), "payoff": s.get("payoff")}
                                       for s in d.get("shorts", [])],
        "episode_format": episode_format,
        "rules": rules,
        "script_format": schema,
    }


def check_chat_script(script, verified: dict, episode_format: str = "classic") -> list[str]:
    """Structure plus the deterministic parts of the quality gate, so mistakes are
    reported back to the assistant before a quality attempt is used up."""
    if not isinstance(script, dict):
        return ["script must be a JSON object with 'sections' and 'shorts'"]
    ids = {f["id"] for f in verified["facts"]}
    errors: list[str] = []
    secs = script.get("sections")
    if not isinstance(secs, list) or not secs:
        return ["'sections' must be a non-empty list"]
    texts = []
    for i, sec in enumerate(secs, 1):
        if not isinstance(sec, dict) or not str(sec.get("title") or "").strip():
            errors.append(f"section {i} needs a 'title'")
            continue
        beats = sec.get("beats")
        if not isinstance(beats, list) or not beats:
            errors.append(f"section {i} ('{sec['title']}') needs a non-empty 'beats' list")
            continue
        for j, b in enumerate(beats, 1):
            where = f"section {i} beat {j}"
            if not isinstance(b, dict) or not str(b.get("text") or "").strip():
                errors.append(f"{where} needs 'text'")
                continue
            fids = b.get("fact_ids")
            if not isinstance(fids, list) or not fids:
                errors.append(f"{where} must cite at least one fact id in 'fact_ids'")
            elif unknown := [f for f in fids if f not in ids]:
                errors.append(f"{where} cites unknown fact ids {unknown}; use only ids from the brief")
            texts.append(b["text"])
    if len(secs) < 3:
        errors.append(f"needs at least 3 sections (has {len(secs)})")
    text = " ".join(texts)
    if SOURCE_NAMES.search(text):
        errors.append("the narration names Wikipedia or a website; name who found it out, or just state the fact")
    wc, n_sents = len(words(text)), max(1, len(sentences(text)))
    if episode_format == episode.QUICK:
        if not 170 <= wc <= 390 or any(len(t) > 410 for t in texts):
            errors.append("Quick Explainer needs 170-390 words and at most 410 characters per beat")
    elif wc < 250 and episode_format != episode.ENGINEERS_CUT:  # the engineer's cut checks its own length below
        errors.append(f"narration too short: {wc} words, needs at least 250")
    if wc / n_sents > 28:
        errors.append(f"sentences too long for narration: average {wc / n_sents:.1f} words, keep it at 28 or less")
    if episode_format == episode.ENGINEERS_CUT:
        if errors:
            return errors
        shaped = engineers_cut({"title": script.get("title"), "series": script.get("series"),
                                "sections": [{"part": sec.get("part"), "title": sec["title"], "beats": sec["beats"]} for sec in secs]}, verified)
        every = " ".join(b["text"] for sec in shaped["sections"] for b in sec["beats"])
        all_words = len(words(every))
        if all_words < episode.WORDS[0]:
            errors.append(f"narration too short for the engineer's cut: {all_words} words, needs at least {episode.WORDS[0]}")
        return errors + engineers_cut_issues(shaped, all_words)
    shorts = script.get("shorts") or []
    good = 0
    for k, sh in enumerate(shorts if isinstance(shorts, list) else [], 1):
        if not isinstance(sh, dict) or not sh.get("hook") or not sh.get("payoff") or not sh.get("title"):
            errors.append(f"short {k} needs 'title', 'hook' and 'payoff'")
        elif not [f for f in sh.get("fact_ids") or [] if f in ids]:
            errors.append(f"short {k} must cite at least one fact id from the brief")
        else:
            good += 1
    if good < 2:
        errors.append(f"needs at least 2 valid Shorts ideas (has {good})")
    return errors


# =========================================================================== Storyboard
class StoryboardIn(BaseModel):
    script_path: str
    verified_path: str
    draw: bool = True  # False for script-only runs: the studio draws its own scenes, so no drawing calls are spent


class StoryboardOut(BaseModel):
    storyboard_path: str
    scenes: int


class StoryboardAgent(Agent[StoryboardIn, StoryboardOut]):
    name = "storyboard"
    responsibility = "Convert the script into individual visual scenes with timing intent."
    system_prompt = DIRECTOR_PROMPT
    input_model, output_model = StoryboardIn, StoryboardOut
    permissions = frozenset({"llm"})
    timeout_s = 2400  # the director makes one planning call, then one per drawing, three at a time

    def _usable(self, spec, where: str) -> dict | None:
        if not spec:
            return None
        if problems := spec_problems(spec):
            self.log.warning("visual dropped, it would not render; inferring one instead", extra={"data": {"where": where, "problems": problems}})
            return None
        return spec

    def execute(self, p: StoryboardIn, run_id: str) -> StoryboardOut:
        script = load_json(p.script_path)
        facts = {f["id"]: f for f in load_json(p.verified_path)["facts"]}
        scenes, sections = [], []
        part = 0
        for si, sec in enumerate(script["sections"]):
            if si > 0:
                part += 1
                scenes.append({"id": f"ch{si}", "section": sec["title"], "kind": "chapter", "text": "",
                               "visual": {"type": "chapter", "number": part, "title": sec["title"]}, "min_duration": 2.2})
                sections.append(sec["title"])
            for bi, beat in enumerate(sec["beats"]):
                vis = self._usable(beat.get("visual"), f"beat s{si}_{bi}")
                if not vis:
                    fid = (beat.get("fact_ids") or [None])[0]
                    vis = self._usable(facts.get(fid, {}).get("visual"), f"fact {fid}")
                    if vis and scenes and vis == scenes[-1]["visual"]:
                        vis = None  # two beats in a row cite the same fact: show the second one differently
                scenes.append({"id": f"s{si}_{bi}", "section": sec["title"] if si > 0 else "", "kind": "narration", "text": beat["text"],
                               "fact_ids": beat.get("fact_ids", []), "visual": vis, "min_duration": 3.0})
                sections.append(sec["title"])
        llm = LLMChain()
        if not p.draw and llm.available():
            return self._for_studio(p, run_id, script, facts, scenes, llm)
        if p.draw and llm.available():
            try:
                drawn, notes = direct(script.get("title") or "", scenes, list(facts.values()), llm, self.note_call)
            except Exception as e:  # noqa: BLE001 - without the director the beats are still read for what they can show
                drawn, notes = {}, [f"visual director failed: {type(e).__name__}: {str(e)[:200]}"]
            if notes:
                self.log.warning("visual director notes", extra={"data": {"notes": notes}})
            for sc in scenes:
                sc["visual"] = sc["visual"] or self._usable(drawn.get(sc["id"]), f"directed {sc['id']}")
        specs = plan_visuals([{"text": sc["text"], "section": title, "visual": sc["visual"]} for sc, title in zip(scenes, sections)])
        for sc, spec in zip(scenes, specs):
            sc["visual"] = spec
        path = save_json(run_dir(run_id) / "storyboard" / "storyboard.json", {"title": script.get("title"), "scenes": scenes})
        return StoryboardOut(storyboard_path=path, scenes=len(scenes))


    def _for_studio(self, p: StoryboardIn, run_id: str, script: dict, facts: dict, scenes: list[dict], llm) -> StoryboardOut:
        """The studio's scenes for every line, and the Short as the script wrote it: its own hook, lines and payoff."""
        from . import onscreen

        shorts = [sh for sh in script.get("shorts") or [] if sh.get("hook") and sh.get("payoff")]
        short = shorts[0] if shorts else {}
        told = [t for t in [short.get("hook"), *(short.get("lines") or []), short.get("payoff")] if str(t or "").strip()]
        cited = [f for f in short.get("fact_ids") or [] if f in facts]
        lines = [{"id": f"short_{i}", "section": "The Short", "text": t.strip(), "fact_ids": cited} for i, t in enumerate(told)] if cited else []
        beats = [sc for sc in scenes if sc["kind"] == "narration"]
        shown, notes = onscreen.plan(script.get("title") or "", [*beats, *lines], facts, llm, self.note_call)
        if notes:
            self.log.warning("on-screen words replaced by a line of the script", extra={"data": {"notes": notes}})
        for sc in [*beats, *lines]:
            own = shown.get(sc["id"])
            sc["visual"] = {"type": f"studio_{own['kind']}", "scene": own} if own else {"type": "text_reveal", "headline": sentences(sc["text"])[0]}
        path = save_json(run_dir(run_id) / "storyboard" / "storyboard.json",
                         {"title": script.get("title"), "scenes": scenes, "for_studio": True, "short": {"title": short.get("title", ""), "scenes": lines}})
        return StoryboardOut(storyboard_path=path, scenes=len(scenes))


# =========================================================================== Content quality
class QualityIn(BaseModel):
    script_path: str
    storyboard_path: str
    min_words: int = 250  # a studio channel asks for more (see orchestrator.graph.least_words)
    episode_format: str = "classic"  # engineers_cut adds the six-part, length and Shorts series checks (episode.py)


class QualityOut(BaseModel):
    passed: bool
    score: float
    issues: list[str]
    metrics: dict


class ContentQualityAgent(Agent[QualityIn, QualityOut]):
    name = "content_quality"
    responsibility = "Review narrative quality and structure; reject weak or repetitive scripts before production."
    system_prompt = "Judge clarity, structure, originality and accuracy. Reject padding, repetition and unsupported claims."
    input_model, output_model = QualityIn, QualityOut
    permissions = frozenset()

    def execute(self, p: QualityIn, run_id: str) -> QualityOut:
        script = load_json(p.script_path)
        sb = load_json(p.storyboard_path)
        beats = [b for s in script["sections"] for b in s["beats"]]
        text = " ".join(b["text"] for b in beats)
        sents = sentences(text)
        wc = len(words(text))
        issues = []
        if len(script["sections"]) < 3:
            issues.append("fewer than 3 sections")
        if p.episode_format == episode.QUICK:
            if wc > 390 or any(len(b["text"]) > 410 for b in beats):
                issues.append("Quick Explainer needs at most 390 words and 410 characters per beat")
        if wc < p.min_words:
            issues.append(f"script too short for long-form ({wc} words)" + (f"; this channel needs at least {p.min_words}" if p.min_words > 250 else ""))
        if any(not b.get("fact_ids") for b in beats):
            issues.append("a beat is not tied to a verified fact")
        if p.episode_format == episode.ENGINEERS_CUT:
            issues += engineers_cut_issues(script, wc)
        if SOURCE_NAMES.search(text):
            issues.append("the narration names Wikipedia or a website; name who found it out, or just state the fact")
        avg_len = wc / max(1, len(sents))
        if avg_len > 28:
            issues.append(f"sentences too long for narration (avg {avg_len:.1f} words)")
        first = " ".join(sentences(beats[0]["text"])[:2]) if beats else ""
        if not (re.search(r"\d", first) or "?" in first or len(words(first)) < 45):
            issues.append("opening lacks a concrete hook")
        # internal repetition: near-duplicate sentences
        sh = [shingles(s, 4) for s in sents]
        dup = sum(1 for i in range(len(sh)) for j in range(i + 1, len(sh)) if jaccard(sh[i], sh[j]) > 0.6)
        if dup:
            issues.append(f"{dup} near-duplicate sentence pairs")
        # repetition against earlier scripts (reused-content risk). Drafts from runs that failed or were cancelled
        # before anything was uploaded never reached viewers, so they don't count; a run that uploaded and then
        # failed (e.g. at the daily upload limit) does.
        from ..db import Publication, Run, Video
        from ..db import Script as ScriptRec

        mine = shingles(text, 5)
        with session() as s:
            rows = s.execute(select(ScriptRec, Run.status).outerjoin(Run, Run.id == ScriptRec.run_id).where(ScriptRec.run_id != run_id)).all()
            uploaded = set(s.execute(select(Video.run_id).join(Publication, Publication.video_id == Video.id)
                                     .where(Publication.status == "uploaded")).scalars())
            prior = [rec.content for rec, status in rows if status not in ("failed", "cancelled") or rec.run_id in uploaded]
        max_sim = max([jaccard(mine, shingles(" ".join(b["text"] for sec in c.get("sections", []) for b in sec["beats"]), 5)) for c in prior] + [0.0])
        if max_sim > 0.3:
            issues.append(f"too similar to an earlier script (overlap {max_sim:.2f})")
        # every set the director drew is a different picture, so each counts as its own kind of scene
        visual_types = {f"diagram:{sc['visual']['set']}" if sc["visual"].get("set") else sc["visual"]["type"] for sc in sb["scenes"]}
        if len(visual_types) < 4:
            issues.append("visual variety too low (fewer than 4 scene types)")
        score = round(max(0.0, 1.0 - 0.2 * len(issues)), 2)
        return QualityOut(passed=not issues, score=score, issues=issues, metrics={
            "words": wc, "sentences": len(sents), "avg_sentence_words": round(avg_len, 1), "sections": len(script["sections"]),
            "scenes": len(sb["scenes"]), "visual_types": sorted(visual_types), "max_similarity_to_prior": round(max_sim, 3),
            "planned_minutes": round(wc / WPM, 1), "format": p.episode_format})


def engineers_cut_issues(script: dict, wc: int) -> list[str]:
    """The engineer's cut's own checks: length, the six parts in order, the decisive number up front, a worked
    mechanism, the viewer's question, and a Shorts series that chains."""
    out = []
    if wc > episode.MAX_WORDS_ALLOWED:
        out.append(f"script too long for 12-20 minutes ({wc} words; at most {episode.MAX_WORDS_ALLOWED})")
    order = [sec.get("part") for sec in script["sections"]]
    seen = [k for i, k in enumerate(order) if k and (i == 0 or order[i - 1] != k)]
    if seen != episode.PART_KEYS:
        missing = [k for k in episode.PART_KEYS if k not in order]
        out.append("sections must follow the six parts in order: " + ", ".join(episode.PART_KEYS)
                   + (f" (missing: {', '.join(missing)})" if missing else f" (found: {', '.join(str(k) for k in seen)})"))
    by_part: dict[str, str] = {}
    for sec in script["sections"]:
        by_part[sec.get("part") or ""] = by_part.get(sec.get("part") or "", "") + " " + " ".join(b["text"] for b in sec["beats"])
    opening = " ".join(words(by_part.get("moment", ""))[:75])
    if not re.search(r"\d", opening):
        out.append("the decisive number isn't in the first 30 seconds (no figure in the first 75 words)")
    if "mechanism" in by_part and not re.search(r"\d", by_part["mechanism"]):
        out.append("the mechanism part has no numbers to work through")
    if "decide" in by_part and "?" not in by_part["decide"]:
        out.append("the 'what would you have done?' part asks the viewer nothing")
    out += episode.series_problems(script.get("series"))
    return out
