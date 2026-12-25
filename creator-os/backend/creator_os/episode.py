"""The engineer's cut: Fatal Flaws' episode format from 28 Dec 2026 (growth strategy v2).

One long documentary of 12-20 minutes in six parts, and a three-part Shorts series cut from it:

* Six parts, in this order: the decisive moment (the number or decision, in the first 30 seconds), the mechanism
  (a diagram or a simple calculation), the warnings (who saw it coming and how they were overruled), "what would you
  have done?" (a pause for the viewer), what changed, and the sources on screen.
* Shorts: Part 1, 2 and 3, each 25-35 seconds, posted on three days in a row. Each opens with a hook and answer.
  The recap follows that answer. Every part ends on a new question, then "Part n tomorrow" or, on the last part, "The full
  story is linked below." Titles read "Story, Part 2/3: Question?" and every part carries the series hashtag.
* Related video links lead directly to the full episode. YouTube has no API for
  them, so the release plan lists them for the owner to set in Studio by hand, day by day.

Only this app's own channel (Fatal Flaws) uses it. Studio runs (params.channel) keep their own format."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .config import get_settings

ENGINEERS_CUT = "engineers_cut"
CLASSIC = "classic"
QUICK = "quick_explainer"
FORMATS = (ENGINEERS_CUT, CLASSIC, QUICK)

# (part key, what it is) in the order the episode tells them
PARTS = [
    ("moment", "The decisive moment: the number, decision or turning point that made the outcome inevitable, in the first 30 seconds"),
    ("mechanism", "The mechanism: how it worked, with a simple calculation or comparison of numbers a diagram can show"),
    ("warnings", "The warnings: who saw it coming or doubted, what they said, and why they were overruled; the last hours before the outcome"),
    ("decide", "What would you have done? Put the viewer in the decision-maker's place at the key moment and ask; a short pause"),
    ("changed", "What changed: the rule, standard or practice that exists because of it"),
    ("sources", "Sources: who the facts come from, shown on screen"),
]
PART_KEYS = [k for k, _ in PARTS]
DECIDE_TITLE = "What would you have done?"

WORDS = (1800, 3000)  # 12 to 20 minutes at about 150 words a minute
MAX_WORDS_ALLOWED = 3300  # a little over 20 minutes is fine; much more is padding
LONG_MIN_SECONDS = 600  # QA: a rendered engineer's cut under 10 minutes isn't one
SHORT_SECONDS = (25, 35)
SHORT_MAX_SECONDS = 36.0  # the fit loop drops lines past this
PART_WORDS = (50, 95)  # spoken words per part, recap and end line included

# Fatal Flaws' series (strategy v2). The first match on the story's words wins.
SERIES = [
    ("Warned for Years: Dams", "#WarnedForYears", ("dam", "reservoir", "levee", "spillway")),
    ("Bridges That Moved", "#BridgesThatMoved", ("bridge", "span", "eyebar")),
    ("Spaceflight's Fatal Margins", "#FatalMargins", ("challenger", "columbia", "apollo", "orbiter", "shuttle", "rocket", "spacecraft")),
    ("When Software Kills", "#WhenSoftwareKills", ("software", "therac", "ariane", "code", "computer")),
]
DEFAULT_SERIES = ("Fatal Flaws", "#FatalFlaws")

RESEARCH_BRIEF = (
    "This is a 12-20 minute documentary (1,800-3,000 words of narration), so it needs at least 40 checkable facts, "
    "each with a source, covering: the decisive number or decision; the mechanism, with the figures for a simple "
    "calculation or comparison (sizes, loads, speeds, levels, margins); every documented warning, who gave it, when, "
    "and what was decided; the final hours, minute by minute where records allow; the outcome; and the rule, standard "
    "or practice that changed. Check every number against the official inquiry or investigation records where they exist."
)

PART_TITLE = re.compile(r"^(?P<story>.+?), Part (?P<n>\d)/(?P<of>\d): (?P<q>.+\?)$")


def episode_format(params: dict | None) -> str:
    """The format a run makes. Studio runs (a channel from yt-automation) always keep their own."""
    p = params or {}
    if p.get("channel"):
        return CLASSIC
    # set when the run is created (config.apply_episode_format); runs from before this setting existed stay classic
    return p["episode_format"] if p.get("episode_format") in FORMATS else CLASSIC


def is_engineers_cut(params: dict | None) -> bool:
    return episode_format(params) == ENGINEERS_CUT


def series_for(text: str) -> tuple[str, str]:
    """(series name, hashtag) for a story, from its title and words."""
    low = f" {text.lower()} "
    for name, tag, words in SERIES:
        if any(re.search(rf"\b{re.escape(w)}s?\b", low) for w in words):
            return name, tag
    return DEFAULT_SERIES


def end_line(n: int, of: int) -> str:
    return "The full story is linked below." if n >= of else f"Part {n + 1} tomorrow."


def part_label(n: int, of: int) -> str:
    return f"PART {n} OF {of}"


def part_title(story: str, n: int, of: int, question: str) -> str:
    q = " ".join(str(question or "").split()).rstrip(" ?.") + "?"
    return f"{story.strip()}, Part {n}/{of}: {q[:1].upper()}{q[1:]}"


def spoken_lines(part: dict) -> list[str]:
    """Deliver the first answer before the recap, including when the viewer starts on part three."""
    n, of = int(part.get("part") or 1), int(part.get("of") or 3)
    body = part.get("lines") or []
    out = [part.get("hook"), *body[:1], part.get("recap") if n > 1 else None, *body[1:], part.get("cliffhanger"), end_line(n, of)]
    return [" ".join(str(x).split()) for x in out if x and str(x).strip()]


def normalise_series(series: dict | None, verified_ids: set[str], story: str = "") -> dict | None:
    """Clean a series from the script writer or a research pack: number the parts, fix the titles' shape, keep only
    verified fact ids. None when there is no usable series."""
    if not isinstance(series, dict) or not isinstance(series.get("parts"), list):
        return None
    parts = [p for p in series["parts"] if isinstance(p, dict)][:3]
    of = len(parts)
    story = str(series.get("story") or story or "").strip()
    out = []
    for i, p in enumerate(parts, 1):
        m = PART_TITLE.match(str(p.get("title") or "").strip())
        question = m.group("q") if m else str(p.get("question") or p.get("title") or p.get("cliffhanger") or "").split(":")[-1]
        out.append({
            "part": i, "of": of,
            "title": part_title(m.group("story") if m else story, i, of, question) if (story or m) else str(p.get("title") or ""),
            "recap": " ".join(str(p.get("recap") or "").split()) if i > 1 else "",
            "hook": " ".join(str(p.get("hook") or "").split()),
            "lines": [" ".join(str(x).split()) for x in p.get("lines") or [] if str(x).strip()],
            "cliffhanger": " ".join(str(p.get("cliffhanger") or "").split()),
            "fact_ids": [f for f in p.get("fact_ids") or [] if f in verified_ids],
        })
    name, tag = series.get("name"), series.get("hashtag")
    if not (name and tag):
        name, tag = series_for(f"{story} {series.get('topic', '')}")
    return {"story": story, "name": name, "hashtag": tag if str(tag).startswith("#") else f"#{tag}",
            "question": " ".join(str(series.get("question") or DECIDE_TITLE).split()), "parts": out}


def series_problems(series: dict | None) -> list[str]:
    """What keeps a Shorts series from working as a chain of cliffhangers."""
    if not series or not series.get("parts"):
        return ["no Shorts series (3 parts, or 2 for a thin story)"]
    parts = series["parts"]
    out = []
    if not 2 <= len(parts) <= 3:
        out.append(f"the Shorts series needs 2 or 3 parts (has {len(parts)})")
    for p in parts:
        n = p["part"]
        if not PART_TITLE.match(p.get("title") or ""):
            out.append(f"part {n} title must read 'Story, Part {n}/{p['of']}: Question?'")
        if n > 1 and not p.get("recap"):
            out.append(f"part {n} needs a one-line recap of the part before")
        if not p.get("hook"):
            out.append(f"part {n} needs a hook")
        first = (p.get("lines") or [""])[0].strip()
        if not first or first.endswith("?"):
            out.append(f"part {n} needs a concrete answer in its first spoken line after the hook")
        elif re.match(r"(?i)^(picture (a|an|the|this)|imagine (a|an|the|this)|to understand|let's go back)\b", first):
            out.append(f"part {n} restarts the setup after the hook. Show the action or answer first.")
        elif len(f"{p.get('hook', '')} {first}".split()) > 18:
            out.append(f"part {n} needs the hook and first answer within 18 words")
        if not str(p.get("cliffhanger") or "").endswith("?"):
            out.append(f"part {n} must end on an open question")
        if not p.get("fact_ids"):
            out.append(f"part {n} must cite at least one verified fact")
        wc = len(" ".join(spoken_lines(p)).split())
        if not PART_WORDS[0] <= wc <= PART_WORDS[1]:
            out.append(f"part {n} has {wc} spoken words; 25-35 seconds is about {PART_WORDS[0]}-{PART_WORDS[1]}")
    return out


def as_shorts(series: dict | None) -> list[dict]:
    """The series as the pipeline's Shorts plans (title, hook, fact_ids, lines, payoff), with the series fields kept."""
    if not series:
        return []
    return [{"title": p["title"], "hook": p["hook"], "fact_ids": p["fact_ids"], "lines": p["lines"], "payoff": p["cliffhanger"],
             "part": p["part"], "of": p["of"], "recap": p["recap"], "cliffhanger": p["cliffhanger"],
             "series": series["name"], "hashtag": series["hashtag"], "story": series["story"]} for p in series["parts"]]


def pinned_comment(part_titles: list[str], long_title: str, question: str) -> str:
    """The order of the series and the episode's question (YouTube's API can post a comment but not pin it)."""
    order = "\n".join(f"{i}. {t}" for i, t in enumerate(part_titles, 1))
    return f"Watch in order:\n{order}\n{len(part_titles) + 1}. Full episode: {long_title}\n\n{question.rstrip('?')}?"


def next_slot(after: datetime | None = None) -> datetime:
    """The next publishing slot: the channel's fixed days and time (Tuesday and Friday, 8:30 PM IST by default)."""
    st = get_settings()
    tz = ZoneInfo(st.episode_timezone)
    names = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    days = {names.index(d.strip()[:3].lower()) for d in st.episode_days.split(",") if d.strip()[:3].lower() in names} or {1, 4}
    hh, mm = (int(x) for x in st.episode_time.split(":"))
    now = (after or datetime.now(tz)).astimezone(tz)
    for i in range(8):
        d = now + timedelta(days=i)
        slot = d.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if slot.weekday() in days and slot > now:
            return slot
    return now + timedelta(days=1)


def release_plan(long_title: str, part_titles: list[str], question: str, start: datetime | None = None) -> dict:
    """Day by day: what to publish and which Related video link to set or change in YouTube Studio (desktop only;
    the target must be public or unlisted, and the channel needs advanced features)."""
    day1 = start or next_slot()
    of = len(part_titles)
    days = []
    for i, t in enumerate(part_titles, 1):
        when = day1 + timedelta(days=i - 1)
        steps = [f"Publish the full episode: {long_title}"] if i == 1 else []
        steps.append(f"Publish Part {i}: {t}")
        steps.append(f"Set Part {i}'s Related video to the full episode")
        steps.append(f"Open Part {i} in the Shorts player and verify the link under the handle opens {long_title}")
        steps.append(f"Pin the comment on Part {i}")
        days.append({"day": i, "when": when.isoformat(timespec="minutes"), "steps": steps})
    if days:
        days[0]["steps"].insert(1, "Pin the episode's question as a comment on the full episode")
    return {"timezone": str(day1.tzinfo), "days": days, "parts": of,
            "pinned_comment": pinned_comment(part_titles, long_title, question),
            "note": "Uploads stay Private until the YouTube API audit, so publishing and Related video links are done by hand in "
                    "YouTube Studio on a desktop. A Related video must be public or unlisted, and needs advanced features."}


def release_plan_text(plan: dict) -> str:
    lines = ["# Release plan", "", plan["note"], ""]
    for d in plan["days"]:
        lines.append(f"## Day {d['day']}: {d['when']} ({plan['timezone']})")
        lines += [f"- [ ] {s}" for s in d["steps"]]
        lines.append("")
    lines += ["## Pinned comment", "", plan["pinned_comment"], ""]
    return "\n".join(lines)
