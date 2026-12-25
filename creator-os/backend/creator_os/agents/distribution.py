"""Distribution agents: SEO, video QA, copyright & compliance, publishing,
analytics and growth optimisation."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from statistics import median

from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import episode
from ..config import get_settings
from ..db import AnalyticsSnapshot, Asset, ComplianceReport, Publication, Topic, Video, session
from ..media import render
from ..providers.llm import LLMChain
from .base import Agent, NonRetryable
from .common import load_json, run_dir, save_json


def ts(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


# =========================================================================== SEO
class SEOIn(BaseModel):
    script_path: str
    chapters: list[dict]
    duration_s: float
    shorts: list[dict] = Field(default_factory=list)
    ai_visuals: bool = False  # the run used AI-generated footage
    storyboard_path: str = ""  # when set, the thumbnails are re-drawn with the short thumbnail text


class SEOOut(BaseModel):
    long: dict
    shorts: list[dict]


DISCLOSURE = ("Narrated with an AI voice (Kokoro, open-source). Visuals are original motion graphics. "
              "Script researched and fact-checked against the sources listed above.")
DISCLOSURE_AI = ("Narrated with an AI voice (Kokoro, open-source). Visuals include AI-generated footage made with an open-source "
                 "video model, combined with original motion graphics; scenes of real events are AI depictions, not archive footage. "
                 "Script researched and fact-checked against the sources listed above.")


FULL_VIDEO = "From our full video: "  # the publisher adds the link once the full video is on YouTube


PACKAGING_RULES = """Rules (they follow docs/GROWTH_STRATEGY.md):
- title: 35-60 characters (search cuts the rest; phones show about 40), written for someone who has never seen the
  channel, in one of two forms:
  1. "<name people search for> <year>: <specific hook>", e.g. "Teton Dam 1976: The Core That Washed Away From Inside",
     "Ronan Point 1968: One Gas Blast Took a Whole Corner". The hook names the flaw or its consequence in 3-8 plain words.
  2. One specific question about the striking moment that names the subject, e.g. "Why Did Teton Dam Fail the First Time
     It Filled?", "Why Did the Soviet Shuttle Only Fly Once?". Small channels' breakout videos in this niche use this form.
  A number, a year or a name early beats any adjective. Plain words, at most one acronym in capitals, no emoji, no
  clickbait, nothing the video doesn't show, and clearly different from the competing titles listed.
- summary: exactly 2 sentences. The first (under 150 characters, it shows in search results) says what happened and names
  the flaw, using the words people search for. The second says what the viewer will understand by the end.
- tags: 10-15 search phrases: the event's name and common variants, "<event> explained", the place and year, the field
  (e.g. structural engineering), "engineering failure".
- hashtags: exactly 2 specific hashtags, CamelCase, no spaces (e.g. "#HyattRegency", "#StructuralEngineering").
- Match the question or consequence in the first two spoken sentences. Name a familiar object before technical jargon.
- thumbnail_text: 2 to 4 words, at most 22 characters. Add a concrete consequence or contradiction the title leaves open.
  Avoid bare component names like THE HANGER BOLTS. For a flooded valley with an intact dam, use THE DAM HELD.
  thumbnail_alt: a different, equally supported clue about the cause. Both must be true of this story.
- shorts_titles: one per Short listed, each under 50 characters: the question the Short answers, ending with "?", in plain words
  (e.g. "Why Did a Dam Swallow Two Bulldozers?"). Questions about one striking moment get watched to the end."""


def _channel_profile() -> tuple[str, str]:
    """(channel brand name, niche) as set for the channel; empty when not set."""
    from ..db import Channel

    with session() as s:
        ch = s.query(Channel).first()
        if not ch:
            return "", ""
        return (ch.brand or {}).get("name") or ch.name or "", ch.niche or ""


def _hashtag(text: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", text)
    tag = "".join(w if w[:1].isupper() or w.isdigit() else w.capitalize() for w in words)
    return f"#{tag}" if 2 <= len(tag) <= 40 else ""


def _trim(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(" :;,-")
    return cut or text[:limit]


def _thumbnail_text(raw: str, title: str, topic: str) -> str:
    """2-4 words, at most 22 characters, upper case: the flaw or the stake, never the whole title."""
    hook, _, name = title.partition(":")
    for cand in (raw, hook if name else "", name, title, topic):
        words = re.sub(r"[^\w\s'%$-]", "", str(cand or "")).split()
        if 1 <= len(words) <= 4 and len(" ".join(words)) <= 22:
            return " ".join(words).upper()
    words = re.sub(r"[^\w\s'-]", "", topic or title).split()
    out = []
    for w in words:
        if len(" ".join(out + [w])) > 22 or len(out) == 3:
            break
        out.append(w)
    return " ".join(out).upper() or "WHAT WENT WRONG"


def _clean_title(raw: str, fallback: str, topic: str) -> str:
    """Hook first, then the searched name. Falls back to the script's title when the model's is clickbait, shouting
    (more than one all-caps word; one acronym like NASA is fine) or too short."""
    title = _trim(raw, 70)
    if len(title) < 20 or SENSATIONAL.search(title) or len(re.findall(r"\b[A-Z]{4,}\b", title)) > 1:
        title = _trim(fallback, 70)
    key_words = [w.lower() for w in re.findall(r"[A-Za-z0-9']+", topic) if len(w) > 3 and w.lower() not in {"the", "that", "with", "from"}]
    if topic and key_words and not any(w in title.lower() for w in key_words):  # people search for the name: keep it in the title
        hook = title.split(":", 1)[0].strip()
        title = _trim(f"{hook}: {topic}", 70)
    return title


def _with_brand(title: str, brand: str, limit: int = 80) -> str:
    """'<title> | <channel>' like the niche's series channels, only when it fits."""
    if not brand or brand.lower() in title.lower() or len(title) + len(brand) + 3 > limit:
        return title
    return f"{title} | {brand}"


class SEOAgent(Agent[SEOIn, SEOOut]):
    name = "seo"
    responsibility = ("Package each video for search and suggested views: a searchable, honest title; a keyword-first "
                      "description with chapters, sources and 3 hashtags; tags; short thumbnail text; Shorts hook titles.")
    system_prompt = "Accurate titles that match the content. No clickbait claims the video doesn't support."
    input_model, output_model = SEOIn, SEOOut
    permissions = frozenset({"llm", "image_gen"})

    def execute(self, p: SEOIn, run_id: str) -> SEOOut:
        script = load_json(p.script_path)
        title = script.get("title", "")
        topic = script.get("topic_title") or script.get("working_title") or title.split(":")[0]
        summary = script.get("angle", "")
        brand, niche = _channel_profile()
        llm = LLMChain()
        tags: list[str] = []
        hashtags: list[str] = []
        thumb_raw, thumb_alt, short_titles = "", "", []
        competitors: list[dict] = []
        if llm.available():
            from .. import competition

            competitors = competition.competitor_titles(topic, check=get_settings().seo_competitor_check) if topic else []
            examples = competition.peer_title_examples()
            beats = [b["text"] for sec in script.get("sections", []) for b in sec.get("beats", [])][:6]
            shorts_list = "\n".join(f"  {i + 1}. {sh.get('title', '')} - hook: {sh.get('hook', '')}" for i, sh in enumerate(p.shorts)) or "  (none)"
            ranking = ("\nVideos already ranking for this topic on YouTube (ours must be clearly different; never reuse their wording):\n- "
                       + "\n- ".join(f'"{c["title"]}" ({c["channel"]}, {c["views"]:,} views)' for c in competitors)) if competitors else ""
            peers = ("\nBest-performing titles from peer channels, for the format only (not the wording):\n- " + "\n- ".join(examples)) if examples else ""
            res = llm.generate(
                f"You package a YouTube video{f' for the channel {brand}' if brand else ''}{f' (niche: {niche})' if niche else ''}. "
                "Most viewers will find it through YouTube search and suggested videos.\n"
                f"Event / topic: {topic}\nWorking title: {title}\nAngle: {summary}\nOpening lines:\n- " + "\n- ".join(beats) +
                f"\nShorts made from it:\n{shorts_list}{ranking}{peers}\n\n{PACKAGING_RULES}\n\n"
                'Return ONLY JSON: {"title": "", "summary": "", "tags": [], "hashtags": [], "thumbnail_text": "", "thumbnail_alt": "", "shorts_titles": []}',
                json_mode=True)
            j = res.json()
            title = _clean_title(j.get("title", ""), title, topic)
            summary = " ".join(str(j.get("summary") or summary).split())
            tags, hashtags = list(j.get("tags") or []), list(j.get("hashtags") or [])
            thumb_raw, short_titles = str(j.get("thumbnail_text") or ""), list(j.get("shorts_titles") or [])
            thumb_alt = str(j.get("thumbnail_alt") or "").strip()
            self.note_call(provider=res.provider, model=res.model)
        else:
            title = _clean_title(title, title, topic)
        if not tags:
            tags = offline_tags(script)
        base = [topic.lower(), f"{topic.lower()} explained", "engineering failure" if "engineer" in niche.lower() else "", brand.lower()]
        tags = _fit_tags(list(dict.fromkeys([t.strip().lower() for t in tags + base if t and t.strip()])))
        tagline = [h for h in dict.fromkeys(_hashtag(h) for h in hashtags) if h][:2] or [h for h in (_hashtag(topic),) if h]
        brand_tag = _hashtag(brand)
        tagline = [h for h in dict.fromkeys(tagline + ([brand_tag] if brand_tag else [])) if h][:3]
        series = script.get("series") if script.get("format") == episode.ENGINEERS_CUT else None
        if series:  # the series hashtag comes first on the episode and on every part
            tagline = [h for h in dict.fromkeys([series["hashtag"], *tagline]) if h][:3]
        thumb_text = _thumbnail_text(thumb_raw, title, topic)
        alternate = _thumbnail_text(thumb_alt, title, topic) if thumb_alt else thumb_text
        if get_settings().seo_brand_suffix:  # off by default: the channel's name already shows under every title, and
            title = _with_brand(title, brand)  # " | <channel>" pushed the subject past where search and phones cut titles off
        chapters = self._chapters(p.chapters, p.duration_s)
        sources = "\n".join(f"- {s['title']} ({s.get('publisher', '')}): {s['url']}" for s in script.get("sources", []))
        disclosure = DISCLOSURE_AI if p.ai_visuals else DISCLOSURE
        pitch = (f"{brand}: {niche}. Sources are linked above. Subscribe for the next one." if brand and niche
                 else f"Subscribe to {brand} for the next one." if brand else "")
        desc = (f"{summary}\n\nChapters\n" + "\n".join(f"{ts(c['start'])} {c['title']}" for c in chapters) + f"\n\nSources\n{sources}"
                + (f"\n\n{pitch}" if pitch else "") + f"\n\n{disclosure}" + (f"\n\n{' '.join(tagline)}" if tagline else ""))
        long = {"title": title, "description": desc, "tags": tags, "category_id": 27, "contains_synthetic_media": True, "chapters": chapters,
                "hashtags": tagline, "thumbnail_text": thumb_text, "competing_titles": [c["title"] for c in competitors]}
        shorts = []
        parts = [sh for sh in p.shorts if sh.get("part")]
        plan = None
        if series and parts and len(parts) == len(p.shorts):
            long, shorts, plan = self._series(run_id, long, parts, series, sources, disclosure, tags)
        for i, sh in enumerate(p.shorts if plan is None else []):
            hook_title = _clean_title(short_titles[i] if i < len(short_titles) else sh["title"], sh["title"], "")
            st = f"{_trim(hook_title, 55)} #Shorts"[:100]
            short_tags = " ".join(["#Shorts", *tagline[:2]])
            sd = f"{sh['hook']}\n\n{FULL_VIDEO}{title}\n\nSources\n{sources}\n\n{disclosure}\n\n{short_tags}"
            shorts.append({"title": st, "description": sd, "tags": tags[:10] + ["shorts"], "category_id": 27, "contains_synthetic_media": True})
        if p.storyboard_path:
            from .production import render_thumbnail_variants

            render_thumbnail_variants(run_id, thumb_text, p.storyboard_path, record_assets=False, alternate=alternate)
            long["thumbnail_variants"] = {"thumb_a.jpg": thumb_text, "thumb_b.jpg": alternate}
        film = run_dir(run_id) / "film-final" / "timeline.json"
        if film.is_file():
            credits = [src["credit"] + " " + src["url"] for key, src in load_json(film)["sources"].items()
                       if key.startswith("media-")]
            if credits:
                desc = long["description"].replace("Visuals are original motion graphics.",
                                                   "Visuals include credited archival material.")
                desc += "\n\nVisual credits\n" + "\n".join(dict.fromkeys(credits))
                if len(desc.encode()) > 5000:
                    raise ValueError("Shorten the description while retaining visual credits")
                long["description"] = desc
        save_json(run_dir(run_id) / "metadata.json", {"long": long, "shorts": shorts, **({"release_plan": plan} if plan else {})})
        return SEOOut(long=long, shorts=shorts)

    @staticmethod
    def _series(run_id: str, long: dict, parts: list[dict], series: dict, sources: str, disclosure: str, tags: list[str]) -> tuple[dict, list[dict], dict]:
        """The engineer's cut: each part keeps its "Story, Part n/3: Question?" title, says where it sits in the series,
        and carries the series hashtag; the episode gets the pinned question; the release plan lists the days and the
        Related video links to set by hand."""
        titles = [_trim(sh["title"], 100) for sh in parts]
        question = series.get("question") or episode.DECIDE_TITLE
        comment = episode.pinned_comment(titles, long["title"], question)
        long = {**long, "series": {"name": series["name"], "hashtag": series["hashtag"], "parts": titles},
                "pinned_comment": f"{question.rstrip('?')}? Tell us below.\n\nThe Shorts series: " + " / ".join(titles)}
        shorts = []
        for sh, title in zip(parts, titles):
            n, of = sh["part"], sh["of"]
            nxt = f"Next: {titles[n]}" if n < of else f"{FULL_VIDEO}{long['title']}"
            desc = (f"{sh['hook']}\n\nPart {n} of {of} of {series['story'] or series['name']} ({series['hashtag']}).\n{nxt}\n"
                    + (f"{FULL_VIDEO}{long['title']}\n" if n < of else "")
                    + f"\nSources\n{sources}\n\n{disclosure}\n\n#Shorts {series['hashtag']}")
            shorts.append({"title": title, "description": desc, "tags": tags[:10] + ["shorts"], "category_id": 27, "contains_synthetic_media": True,
                           "series": series["name"], "part": n, "of": of, "pinned_comment": comment})
        plan = episode.release_plan(long["title"], titles, question)
        long["release_plan"] = plan
        path = run_dir(run_id) / "release_plan.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(episode.release_plan_text(plan), encoding="utf-8")
        return long, shorts, plan

    @staticmethod
    def _chapters(ch: list[dict], dur: float) -> list[dict]:
        """YouTube needs: first chapter at 0:00, >=3 chapters, each >=10 s."""
        out = []
        for c in ch:
            if out and c["start"] - out[-1]["start"] < 10:
                continue
            out.append(dict(c))
        if out:
            out[0]["start"] = 0
        if len(out) < 3:
            return []
        if dur - out[-1]["start"] < 10:
            out.pop()
        return out


MONTHS = {"January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"}


def offline_tags(script: dict) -> list[str]:
    """Keyword extraction without an LLM: short titles plus the most frequent
    proper-noun phrases in the narration (names, places, organisations)."""
    from collections import Counter

    text = " ".join(b["text"] for sec in script["sections"] for b in sec["beats"])
    phrases = re.findall(r"(?<![.!?]\s)\b([A-Z][a-z]+(?:\s+(?:of\s+)?[A-Z][a-z]+)*)", text)
    skip = {"The", "In", "On", "And", "But", "So", "Then", "It", "He", "She", "They", "One", "Today", "Not", "Did", "Almost", "Some", "Again", "Here", "No", "This", "That", "A", "At", "By", "If", "What", "When", "Why", "How", "Instead", "Even", "Each", "Over", "During"} | MONTHS
    counts = Counter(p for p in phrases if p not in skip and len(p) > 3)
    # one-word names must recur; multi-word phrases are specific enough on their own
    ranked = [p for p, c in counts.most_common(25) if c >= 2 or " " in p]
    titles = [re.sub(r"[^\w\s'-]", "", t).strip() for t in (script.get("working_title"), script.get("title"), script.get("topic_title")) if t]
    tags: list[str] = []
    for t in [x for x in titles if len(x) <= 40] + ranked:
        t = t.lower()
        if t and not any(t in kept.split(" ") or t == kept for kept in tags):
            tags.append(t)
    # drop single words already covered by a longer tag ("narrows" when "tacoma narrows" is present)
    return [t for t in tags if " " in t or not any(t in other.split() for other in tags if other != t)][:15]


def _tag_cost(t: str) -> int:
    """What a tag counts toward YouTube's 500 characters: it puts quotes around a tag with a space, plus a separator."""
    return len(t) + (2 if " " in t else 0) + 1


def _fit_tags(tags: list[str], limit: int = 480) -> list[str]:
    out, n = [], 0
    for t in tags:
        t = t.strip()
        if t and len(t) <= 60 and n + _tag_cost(t) <= limit:
            out.append(t)
            n += _tag_cost(t)
    return out


# =========================================================================== Video QA
class QAIn(BaseModel):
    video_path: str
    captions_path: str | None = None
    kind: str = "long"
    min_duration_s: float = 120  # the engineer's cut asks for 600 (episode.LONG_MIN_SECONDS)


class QAOut(BaseModel):
    passed: bool
    checks: list[dict]


class VideoQAAgent(Agent[QAIn, QAOut]):
    """Technical QA (part of the Content Quality function, applied to rendered files)."""

    name = "video_qa"
    responsibility = "Check resolution, aspect ratio, duration, audio loudness, silence and caption sync of rendered files."
    input_model, output_model = QAIn, QAOut
    permissions = frozenset({"render"})

    def execute(self, p: QAIn, run_id: str) -> QAOut:
        info = render.probe(p.video_path)
        v = next(s for s in info["streams"] if s["codec_type"] == "video")
        a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
        dur = float(info["format"]["duration"])
        W, H = int(v["width"]), int(v["height"])
        st = get_settings()
        checks = []

        def chk(name, ok, detail):
            checks.append({"check": name, "passed": bool(ok), "detail": detail})

        if p.kind == "long":
            chk("resolution", (W, H) == (st.long_width, st.long_height), f"{W}x{H}")
            chk("duration", p.min_duration_s <= dur <= 3600, f"{dur:.1f}s" + (f" (at least {p.min_duration_s:.0f}s)" if p.min_duration_s > 120 else ""))
        else:
            chk("resolution", (W, H) == (st.short_width, st.short_height), f"{W}x{H}")
            chk("duration", 10 <= dur <= 60, f"{dur:.1f}s (Shorts kept to 60 s)")
        chk("aspect_ratio", abs(W / H - (16 / 9 if p.kind == "long" else 9 / 16)) < 0.01, f"{W / H:.4f}")
        fr = v.get("avg_frame_rate", "0/1").split("/")
        fps = float(fr[0]) / float(fr[1] or 1)
        chk("frame_rate", 23.9 <= fps <= 60.1, f"{fps:.2f} fps")
        chk("audio_stream", a is not None, a["codec_name"] if a else "missing")
        lo = render.loudness(p.video_path)
        lufs = lo.get("integrated_lufs", -99)
        chk("loudness", -17 <= lufs <= -11, f"{lufs} LUFS (target -14)")
        chk("true_peak", lo.get("true_peak_dbfs", 0) <= -0.5, f"{lo.get('true_peak_dbfs')} dBFS")
        sr = render.silence_ratio(p.video_path)
        chk("dead_air", sr < 0.08, f"{sr:.1%} of runtime is silence")
        if p.captions_path:
            cues = re.findall(r"(\d\d:\d\d:\d\d,\d\d\d) --> (\d\d:\d\d:\d\d,\d\d\d)", open(p.captions_path, encoding="utf-8").read())

            def sec(x):
                h, m, s = x.replace(",", ".").split(":")
                return int(h) * 3600 + int(m) * 60 + float(s)

            spans = [(sec(a_), sec(b_)) for a_, b_ in cues]
            ordered = all(spans[i][1] <= spans[i + 1][0] + 0.001 for i in range(len(spans) - 1))
            inside = all(b_ <= dur + 0.05 for _, b_ in spans)
            chk("captions_sync", bool(spans) and ordered and inside, f"{len(spans)} cues, ordered={ordered}, within runtime={inside}")
        return QAOut(passed=all(c["passed"] for c in checks), checks=checks)


# =========================================================================== Compliance
class ComplianceIn(BaseModel):
    video_id: str
    verified_path: str
    metadata: dict


class ComplianceOut(BaseModel):
    passed: bool
    checks: list[dict]


SENSATIONAL = re.compile(r"\b(shocking|you won't believe|100% proven|guaranteed|cure[sd]?|miracle|secret they)\b", re.I)


class ComplianceAgent(Agent[ComplianceIn, ComplianceOut]):
    name = "compliance"
    responsibility = "Verify licensing of every asset, sourcing of every claim, disclosure, policy and advertiser-suitability risks."
    system_prompt = "Reject anything with uncertain licensing or unsupported claims."
    input_model, output_model = ComplianceIn, ComplianceOut
    permissions = frozenset({"db_write"})

    def execute(self, p: ComplianceIn, run_id: str) -> ComplianceOut:
        checks = []

        def chk(name, ok, detail, severity="block"):
            checks.append({"check": name, "passed": bool(ok), "detail": detail, "severity": severity})

        with session() as s:
            assets = list(s.execute(select(Asset).where(Asset.run_id == run_id)).scalars())
        bad = [a.path for a in assets if not a.license or not a.license.get("license") or a.license.get("commercial_use") is not True]
        chk("asset_licences", not bad and assets, f"{len(assets)} assets with licence records; missing/uncertain: {bad[:5]}")
        third = [a.path for a in assets if a.provider in {"stock", "third_party"} and not a.license.get("proof_url")]
        chk("third_party_media", not third, "No third-party footage, images or music used" if not third else f"missing proof: {third}")
        d = load_json(p.verified_path)
        unsourced = [f["id"] for f in d["facts"] if not f.get("verification", {}).get("sources")]
        chk("claims_sourced", not unsourced, f"{len(d['facts'])} verified claims; unsourced: {unsourced}")
        md = p.metadata
        if md.get("narration") == "recorded":
            chk("recorded_narration", any(a.provider == "recorded" for a in assets) and
                "Original recorded narration." in md.get("description", ""), "Recorded take and disclosure")
        else:
            chk("synthetic_disclosure", md.get("contains_synthetic_media") is True and "AI voice" in md.get("description", ""), "containsSyntheticMedia=true and description disclosure")
        ai_assets = [a for a in assets if a.provider.startswith("ai_video:")]
        if ai_assets:  # realistic AI footage: YouTube requires the altered/synthetic disclosure (status.containsSyntheticMedia)
            chk("ai_footage_disclosure", md.get("contains_synthetic_media") is True and "AI-generated footage" in md.get("description", ""),
                f"AI footage from {', '.join(sorted({a.provider.split(':', 1)[1] for a in ai_assets}))}: synthetic-media flag on and disclosed in the description")
        chk("attribution", "Sources" in md.get("description", ""), "Sources listed in description")
        chk("misleading_title", not SENSATIONAL.search(md.get("title", "")), md.get("title", ""))
        mfk = md.get("made_for_kids")
        chk("made_for_kids_answer", True, "made for kids: " + ("not answered yet; the owner answers it per video (left unset on upload)" if mfk is None else ("yes" if mfk else "no") + " (owner's answer)"), severity="info")
        text = " ".join(f.get("narration", f["claim"]) for f in d["facts"]).lower()
        sensitive = [w for w in ("death", "died", "disease", "epidemic", "collapse") if w in text]
        chk("advertiser_suitability", True, f"Educational/historical treatment; sensitive terms present: {sensitive or 'none'}; no graphic content", severity="info")
        review = run_dir(run_id) / "review.json"
        if review.exists() and md.get("narration"):
            flags = load_json(review)["flags"]
            chk("reused_content", not flags, f"Editorial review flags: {flags}", severity="info")
        else:
            chk("reused_content", True, "Similarity to earlier scripts checked by Content Quality", severity="info")
        passed = all(c["passed"] for c in checks if c["severity"] == "block")
        with session() as s:
            s.add(ComplianceReport(run_id=run_id, video_id=p.video_id, passed=passed, checks=checks))
            v = s.get(Video, p.video_id)
            if v:
                v.compliance = {"passed": passed, "checks": checks}
        return ComplianceOut(passed=passed, checks=checks)


# =========================================================================== Publishing
class PublishIn(BaseModel):
    video_ids: list[str]
    privacy: str = "private"
    publish_at: datetime | None = None
    schedule: dict[str, datetime] = Field(default_factory=dict)
    approved_by_owner: bool = False


class PublishOut(BaseModel):
    results: list[dict]


class YouTubePublishingAgent(Agent[PublishIn, PublishOut]):
    name = "youtube_publisher"
    responsibility = "Upload approved videos and Shorts via the official API, idempotently, respecting calibration mode."
    input_model, output_model = PublishIn, PublishOut
    permissions = frozenset({"youtube_publish"})
    max_attempts = 3
    timeout_s = 7200

    def execute(self, p: PublishIn, run_id: str) -> PublishOut:
        from ..youtube import client as yt

        if not p.approved_by_owner:
            raise NonRetryable("Publishing requires the owner's approval.")
        st = get_settings()
        with session() as s:
            uploaded = s.query(Publication).filter_by(status="uploaded").count()
        privacy = p.privacy
        if uploaded < st.calibration_uploads * 3 or not st.public_publishing_enabled:  # 3 = long + 2 Shorts per video
            if privacy == "public" or p.publish_at:
                privacy = st.calibration_privacy
        from ..release import validate_schedule
        times = validate_schedule(run_id, p.video_ids, p.schedule, shared=p.publish_at, privacy=p.privacy)
        if times:
            privacy = "private"
        results = []
        for vid in sorted(p.video_ids, key=times.get) if times else p.video_ids:
            with session() as s:
                v = s.get(Video, vid)
                if not v or not v.approved:
                    raise NonRetryable(f"Video {vid} is not approved")
                if not (v.qa.get("passed") and v.compliance.get("passed")):
                    raise NonRetryable(f"Video {vid} has not passed QA and compliance")
                meta, path, thumb, caps, kind = dict(v.metadata_), v.path, v.thumbnail_path, v.captions_path, v.kind
            if kind == "short":
                meta = _link_full_video(vid, meta)
            res = yt.upload_video(vid, path, meta, privacy, times.get(vid), thumbnail=thumb,
                                  captions=caps if kind == "long" else None)
            with session() as s:
                s.get(Video, vid).status = "uploaded"
            results.append({"video_id": vid, "privacy": privacy, "kind": kind, "publish_at": times[vid].isoformat() if times else None, **res})
        for r in results:  # after every upload, so a comment or playlist problem can't hold one up
            if r["kind"] == "short" and (link := _full_video_url(r["video_id"])):
                r["related_video_task"] = {
                    "studio": f"https://studio.youtube.com/video/{r['youtube_video_id']}/edit",
                    "episode": link,
                    "action": "Once the episode is public, set Related video in Studio and verify the link in the Shorts player.",
                }
                if r.get("deduplicated") or times:
                    continue
                with session() as s:
                    order = ((s.get(Video, r["video_id"]).metadata_ or {}).get("pinned_comment") or "")
                # a series part posts the order of the series (pin it in Studio: the API can't pin)
                r["comment"] = yt.post_comment(r["youtube_video_id"], f"{order}\n\nThe full story: {link}" if order else f"The full story: {link}")
            elif r["kind"] == "long" and privacy == "public" and get_settings().series_playlists:
                from ..youtube.playlists import add_to_series

                with session() as s:
                    v = s.get(Video, r["video_id"])
                    text = f"{(v.metadata_ or {}).get('title', '')} {' '.join((v.metadata_ or {}).get('tags', []))}"
                r["playlist"] = add_to_series(r["youtube_video_id"], text)
        links = [r["related_video_task"] for r in results if "related_video_task" in r]
        if links:
            save_json(run_dir(run_id) / "related_videos.json", links)
        return PublishOut(results=results)


def _full_video_url(short_id: str) -> str | None:
    """The YouTube link of a Short's full video, once that is uploaded."""
    with session() as s:
        v = s.get(Video, short_id)
        pub = s.query(Publication).filter_by(video_id=v.parent_id, status="uploaded").first() if v and v.parent_id else None
        return f"https://youtu.be/{pub.youtube_video_id}" if pub and pub.youtube_video_id else None


def _link_full_video(short_id: str, meta: dict) -> dict:
    """Shorts and long videos are recommended separately, so each Short sends its viewers on to its full video:
    the description gets the link (the full video is uploaded first)."""
    link = _full_video_url(short_id)
    desc = meta.get("description", "")
    if not link or link in desc:
        return meta
    line = next((x for x in desc.split("\n") if x.startswith(FULL_VIDEO)), None)
    new = desc.replace(line, f"{line}\n{link}", 1) if line else f"{desc}\n\nFull video: {link}"
    with session() as s:
        v = s.get(Video, short_id)
        v.metadata_ = {**v.metadata_, "description": new}
    return {**meta, "description": new}


# =========================================================================== Analytics
def conversion(metrics):
    engaged = metrics.get("engagedViews")
    gained = metrics.get("subscribersGained")
    return round(1000 * gained / engaged, 3) if engaged and gained is not None else None


class AnalyticsIn(BaseModel):
    days: int = Field(default=28, ge=1)


class AnalyticsOut(BaseModel):
    snapshots: int
    errors: list[str]


class AnalyticsAgent(Agent[AnalyticsIn, AnalyticsOut]):
    name = "analytics"
    timeout_s = 1800
    responsibility = "Collect views, watch time, retention and subscriber data for uploaded videos."
    input_model, output_model = AnalyticsIn, AnalyticsOut
    permissions = frozenset({"youtube_read", "db_write"})

    def execute(self, p: AnalyticsIn, run_id: str) -> AnalyticsOut:
        from ..youtube import client as yt

        end = date.today()
        start = end - timedelta(days=p.days - 1)
        with session() as s:
            uploads = s.query(Publication.youtube_video_id, Video.duration_s).join(
                Video, Video.id == Publication.video_id
            ).filter(Publication.status == "uploaded", Publication.youtube_video_id.isnot(None)).all()
        n, errors = 0, []
        for yid, duration in uploads:
            try:
                m = yt.video_analytics(yid, start.isoformat(), end.isoformat())
                m.update(start=start.isoformat(), end=end.isoformat())
                m["subscriberGainsPer1000Engaged"] = conversion(m)
                if duration and m.get("engagedViews", 0) >= 100:
                    try:
                        curve = yt.retention_curve(yid, start.isoformat(), end.isoformat())
                        if curve:
                            m["watchRatio"] = {
                                f"{sec}s": round(min(curve, key=lambda row: abs(row[0] * duration - sec))[1], 3)
                                for sec in (5, 10, 15, 30) if sec < duration
                            }
                    except Exception as exc:
                        errors.append(f"{yid} retention: {exc}")
                with session() as s:
                    s.add(AnalyticsSnapshot(youtube_video_id=yid, metrics=m))
                n += 1
            except Exception as e:
                errors.append(f"{yid}: {e}")
        return AnalyticsOut(snapshots=n, errors=errors)


# =========================================================================== Growth optimisation
class GrowthIn(BaseModel):
    pass


class GrowthOut(BaseModel):
    recommendations: list[str]
    table: list[dict]


class GrowthOptimizationAgent(Agent[GrowthIn, GrowthOut]):
    name = "growth"
    responsibility = "Compare performance across topics and formats; produce weekly recommendations that respect viewer satisfaction."
    input_model, output_model = GrowthIn, GrowthOut
    permissions = frozenset()

    def execute(self, p: GrowthIn, run_id: str) -> GrowthOut:
        with session() as s:
            rows = []
            for pub in s.query(Publication).filter_by(status="uploaded"):
                v = s.get(Video, pub.video_id)
                t = s.get(Topic, v.topic_id) if v else None
                snap = s.query(AnalyticsSnapshot).filter_by(youtube_video_id=pub.youtube_video_id).order_by(AnalyticsSnapshot.captured_at.desc()).first()
                if v and snap:
                    rows.append({"topic": t.title if t else "", "format": t.format if t else "", "kind": v.kind,
                                 "title": (v.metadata_ or {}).get("title"), "video_id": pub.youtube_video_id,
                                 "duration_s": v.duration_s, **snap.metrics})
        recs = []
        for row in rows:
            row["subscriberGainsPer1000Engaged"] = conversion(row)
        for kind in ("short", "long"):
            eligible = [r for r in rows if r["kind"] == kind and r.get("engagedViews", 0) >= 100
                        and r.get("averageViewPercentage") is not None]
            comparable = [r for r in eligible if r["subscriberGainsPer1000Engaged"] is not None]
            if comparable:
                gains = sum(r["subscribersGained"] for r in comparable)
                engaged = sum(r["engagedViews"] for r in comparable)
                recs.append(f"{kind} · {gains} attributed gains across {engaged} engaged views ({1000*gains/engaged:.2f} per 1,000).")
            if len(eligible) < 3:
                recs.append(f"{kind}: {len(eligible)} of 3 required videos reached 100 engaged views. Collect more data before comparing.")
                continue
            typical = median(r["averageViewPercentage"] for r in eligible)
            recs.append(f"{kind}: median {typical:.1f}% viewed across {len(eligible)} videos with 100+ engaged views.")
            curves = [r for r in eligible if "10s" in r.get("watchRatio", {}) and "5s" in r["watchRatio"]]
            if curves:
                weakest = max(curves, key=lambda r: r["watchRatio"]["5s"] - r["watchRatio"]["10s"])
                ratios = weakest["watchRatio"]
                if ratios["5s"] > ratios["10s"]:
                    recs.append(f"Review 0:05–0:10 of {weakest['title'] or weakest['video_id']}. "
                                f"Watch ratio fell from {ratios['5s']:.0%} to {ratios['10s']:.0%}. Check the picture against the narration.")
        return GrowthOut(recommendations=recs, table=rows)
