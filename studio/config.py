"""Paths, channel profiles and project settings."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(os.environ.get("STUDIO_ROOT", Path(__file__).resolve().parent.parent))


def _load_local_env(path: Path) -> None:
    """studio.env (written by scripts/setup.ps1, never committed): KEY=VALUE lines such as
    CREATOR_OS_HOME. A variable already set in the environment wins."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"'))


_load_local_env(ROOT / "studio.env")
CHANNELS_DIR = ROOT / "channels"
PROJECTS_DIR = ROOT / "projects"
OUTPUT_DIR = Path(os.environ.get("STUDIO_OUTPUT", ROOT / "output"))
DB_PATH = Path(os.environ.get("STUDIO_DB", OUTPUT_DIR / "studio.db"))
MODELS_DIR = Path(os.environ.get("STUDIO_MODELS", ROOT / "models"))
# OAuth client file and one token per channel. Never committed (see .gitignore).
SECRETS_DIR = Path(os.environ.get("STUDIO_SECRETS", ROOT / "secrets"))

# Channels on the same Google account that this studio must never upload to or
# change, whatever a profile or a token says. Compared without "@" and case.
BLOCKED_HANDLES = ("@fatalflawsdocs",)


def norm_handle(handle: str | None) -> str:
    return str(handle or "").strip().lstrip("@").lower()


def is_blocked(handle: str | None) -> bool:
    return norm_handle(handle) in {norm_handle(h) for h in BLOCKED_HANDLES}

# Publishing stays off until the owner turns it on in settings. Even then,
# each video still needs its own approval.
DEFAULT_SETTINGS = {
    "publish_enabled": False,
    "monthly_budget_usd": 0.0,
    "width": 1920,
    "height": 1080,
    "fps": 30,
    "burn_captions": True,
    "make_shorts": True,
    "music_enabled": True,
    # After a render finishes, upload the video and its Short to the channel as
    # Private (only for channels you've connected). Off until you turn it on.
    "auto_upload_private": False,
    # YouTube Data API daily limits for your Google Cloud project (reset at midnight
    # Pacific time). Google's defaults: 10,000 units, and 100 videos.insert calls.
    "quota_units_per_day": 10000,
    "quota_uploads_per_day": 100,
    # The production queue (studio/production.py). Off until you press Start production;
    # after that it carries on by itself, also after a restart.
    "production_on": False,
    "paused_channels": [],
    # The owner uploads finished videos to YouTube by hand. A finished video then waits on the front page's
    # "To upload" list instead of holding up its channel, and the next video starts on schedule. Off: the queue
    # uploads each finished video itself, as Private, to connected channels.
    "upload_by_hand": True,
}

MOTIFS = ("timeline", "ledger", "beam")
TRANSITIONS = ("fade", "fadeblack", "fadewhite", "dissolve", "smoothleft", "smoothright", "wipeleft", "slideleft")
MUSIC_MOODS = ("warm", "tense", "minimal", "off")
VOICE_ENGINES = ("kokoro", "espeak", "silent")
LAYOUTS = ("centred", "stark", "ledger")                  # studio/stages/looks.py
THUMBNAIL_STYLES = ("spotlight", "headline", "account")
MOTIONS = ("zoom", "push", "drift")
WORDS_PER_MINUTE = 150                                    # documentary narration, pauses included
SCRIPT_FIELDS = ("about", "tone", "opening", "structure", "ending", "research")


def hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))


@dataclass
class Channel:
    slug: str
    name: str
    tagline: str
    handle: str
    palette: dict
    fonts: dict
    motif: str = "timeline"
    voice: dict = field(default_factory=dict)
    music: dict = field(default_factory=dict)
    transition: str = "fade"
    shorts: dict = field(default_factory=lambda: {"enabled": True})
    # Upload settings: category_id (27 = Education), default_language.
    youtube: dict = field(default_factory=dict)
    # How it looks: layout, motion and captions (case, align, weight, slant, box, low).
    look: dict = field(default_factory=dict)
    thumbnail: dict = field(default_factory=dict)          # style
    length: dict = field(default_factory=dict)             # min_minutes, max_minutes
    cadence: dict = field(default_factory=dict)            # per_week, max_waiting_review
    script: dict = field(default_factory=dict)             # the brief Creator OS writes from (SCRIPT_FIELDS)
    wording: dict = field(default_factory=dict)            # sign_off, chapter_label
    topics: list = field(default_factory=list)             # the topic pool: {title, angle}
    # Growth strategy v2: format (series or classic), days and time to publish, wedge, parts, series. See STUDIO.md.
    episode: dict = field(default_factory=dict)

    @property
    def series_cut(self) -> bool:
        """12-20 minute episodes in six parts, each with a three-part Shorts series."""
        return (self.episode or {}).get("format") == "series"

    @property
    def per_week(self) -> float:
        return float((self.cadence or {}).get("per_week", 1))

    @property
    def max_waiting_review(self) -> int:
        return int((self.cadence or {}).get("max_waiting_review", 3))

    @property
    def words(self) -> dict:
        """The narration length to ask for, from the video length."""
        lo, hi = float(self.length.get("min_minutes", 4)), float(self.length.get("max_minutes", 8))
        return {"min": round(lo * WORDS_PER_MINUTE), "max": round(hi * WORDS_PER_MINUTE)}

    def color(self, key: str) -> tuple[int, int, int]:
        return hex_rgb(self.palette[key])

    def font_path(self, key: str) -> Path:
        return ROOT / self.fonts[key]


def validate_channel(ch: Channel) -> list[str]:
    """Problems that would break or spoil a render, in plain words. Empty means ready."""
    problems = []
    for key in ("bg", "text", "accent", "muted"):
        value = str(ch.palette.get(key, ""))
        if len(value) != 7 or not value.startswith("#"):
            problems.append(f"palette.{key} should be a colour like #1A2B3C, not {value!r}")
        else:
            try:
                hex_rgb(value)
            except ValueError:
                problems.append(f"palette.{key} isn't a valid colour: {value!r}")
    for key in ("title", "body", "body_strong"):
        if key not in ch.fonts:
            problems.append(f"fonts.{key} is missing")
        elif not ch.font_path(key).exists():
            problems.append(f"font file not found: {ch.fonts[key]}")
    if ch.motif not in MOTIFS:
        problems.append(f"motif should be one of {', '.join(MOTIFS)}")
    if ch.transition not in TRANSITIONS:
        problems.append(f"transition should be one of {', '.join(TRANSITIONS)}")
    engine = ch.voice.get("engine", "kokoro")
    if engine not in VOICE_ENGINES:
        problems.append(f"voice.engine should be one of {', '.join(VOICE_ENGINES)}")
    speed = ch.voice.get("speed", 1.0)
    if not isinstance(speed, (int, float)) or not 0.5 <= float(speed) <= 2.0:
        problems.append("voice.speed should be between 0.5 and 2.0")
    mood = ch.music.get("generate", "off") or "off"
    if mood not in MUSIC_MOODS:
        problems.append(f"music.generate should be one of {', '.join(MUSIC_MOODS)}")
    track = ch.music.get("track")
    if track:
        tp = ROOT / track
        if not tp.exists():
            problems.append(f"music track not found: {track}")
        elif not tp.with_name(tp.name + ".licence.txt").exists():
            problems.append(f"music track needs a licence note: {track}.licence.txt")
    vol = ch.music.get("volume", 0.1)
    if not isinstance(vol, (int, float)) or not 0 <= float(vol) <= 0.5:
        problems.append("music.volume should be between 0 and 0.5")
    if not str(ch.handle).startswith("@"):
        problems.append("handle should start with @")
    if is_blocked(ch.handle):
        problems.append(f"{ch.handle} is a channel this studio must never touch")
    cat = (ch.youtube or {}).get("category_id", 27)
    if not str(cat).isdigit():
        problems.append("youtube.category_id should be a number, like 27 for Education")
    return problems + _validate_pipeline(ch)


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validate_pipeline(ch: Channel) -> list[str]:
    problems = []
    for where, value, allowed in (("look.layout", ch.look.get("layout", "centred"), LAYOUTS),
                                  ("look.motion", ch.look.get("motion", "zoom"), MOTIONS),
                                  ("thumbnail.style", ch.thumbnail.get("style", "spotlight"), THUMBNAIL_STYLES)):
        if value not in allowed:
            problems.append(f"{where} should be one of {', '.join(allowed)}, not {value!r}")
    lo, hi = ch.length.get("min_minutes", 4), ch.length.get("max_minutes", 8)
    if not (_number(lo) and _number(hi) and 2 <= lo <= hi <= 40):
        problems.append("length needs min_minutes and max_minutes between 2 and 40, the smaller first")
    week = ch.cadence.get("per_week", 1)
    if not (_number(week) and 0 < week <= 14):
        problems.append("cadence.per_week should be more than 0 and at most 14")
    waiting = ch.cadence.get("max_waiting_review", 3)
    if not (isinstance(waiting, int) and not isinstance(waiting, bool) and 1 <= waiting <= 50):
        problems.append("cadence.max_waiting_review should be a whole number from 1 to 50")
    try:
        str(ch.wording.get("chapter_label") or "").format(n=1)
    except (KeyError, IndexError, ValueError):
        problems.append("wording.chapter_label can only contain {n}, the number of the chapter, like: Part {n}")
    extra = sorted(set(ch.script) - set(SCRIPT_FIELDS))
    if extra:
        problems.append(f"script: unknown field {', '.join(extra)} (allowed: {', '.join(SCRIPT_FIELDS)})")
    problems += _validate_episode(ch)
    for n, topic in enumerate(ch.topics or [], 1):
        if not (isinstance(topic, dict) and str(topic.get("title") or "").strip() and set(topic) <= {"title", "angle"}):
            problems.append(f"topics: entry {n} needs a title (and may have an angle)")
    return problems


EPISODE_FIELDS = ("format", "days", "time", "timezone", "wedge", "parts", "series")
EPISODE_PARTS = ("moment", "mechanism", "warnings", "decide", "changed")   # Creator OS's six parts (sources is added there)
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _validate_episode(ch: Channel) -> list[str]:
    ep = ch.episode or {}
    if not ep:
        return []
    problems = []
    extra = sorted(set(ep) - set(EPISODE_FIELDS))
    if extra:
        problems.append(f"episode: unknown field {', '.join(extra)} (allowed: {', '.join(EPISODE_FIELDS)})")
    if ep.get("format", "classic") not in ("series", "classic"):
        problems.append("episode.format should be series or classic")
    days = [str(d).strip().lower()[:3] for d in ep.get("days") or []]
    if ch.series_cut and (not days or any(d not in WEEKDAYS for d in days) or len(set(days)) != len(days)):
        problems.append("episode.days should list the publishing days, like [tue, fri]")
    time = str(ep.get("time", "20:30"))
    hh, _, mm = time.partition(":")
    if not (hh.isdigit() and mm.isdigit() and int(hh) < 24 and int(mm) < 60):
        problems.append(f"episode.time should be a 24-hour time like 20:30, not {time!r}")
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(str(ep.get("timezone", "Asia/Kolkata")))
    except Exception:
        problems.append(f"episode.timezone isn't a time zone: {ep.get('timezone')!r}")
    parts = ep.get("parts") or {}
    if not isinstance(parts, dict) or set(parts) - set(EPISODE_PARTS):
        problems.append(f"episode.parts may only describe: {', '.join(EPISODE_PARTS)}")
    for n, s in enumerate(ep.get("series") or [], 1):
        if not (isinstance(s, dict) and s.get("name") and str(s.get("hashtag") or "").lstrip("#").isalnum()):
            problems.append(f"episode.series: entry {n} needs a name and a hashtag of letters and numbers")
    if ch.series_cut and float(ch.length.get("min_minutes", 0)) < 12:
        problems.append("a series-cut channel's length.min_minutes should be at least 12 (the episodes are 12-20 minutes)")
    return problems


# What a viewer recognises a channel by. If two channels shared one of these, their videos
# would look or sound like one template with the topic swapped, which YouTube won't monetise.
IDENTITY = {
    "the narrator's voice": lambda c: (c.voice.get("engine", "kokoro"), c.voice.get("voice")),
    "the music": lambda c: c.music.get("track") or c.music.get("generate", "off"),
    "the layout": lambda c: c.look.get("layout", "centred"),
    "the camera movement": lambda c: c.look.get("motion", "zoom"),
    "the caption style": lambda c: tuple(sorted((c.look.get("captions") or {}).items())),
    "the transitions": lambda c: c.transition,
    "the title font": lambda c: c.fonts.get("title"),
    "the background colour": lambda c: str(c.palette.get("bg")).lower(),
    "the accent colour": lambda c: str(c.palette.get("accent")).lower(),
    "the thumbnail style": lambda c: c.thumbnail.get("style", "spotlight"),
    "the script's opening": lambda c: c.script.get("opening", ""),
    "the script's structure": lambda c: c.script.get("structure", ""),
    "the sign-off": lambda c: c.wording.get("sign_off", ""),
}


def lookalikes(channels: dict[str, Channel]) -> dict[str, list[str]]:
    """For each channel, what it shares with another one. Production doesn't start for a channel listed here."""
    out: dict[str, list[str]] = {}
    chans = list(channels.values())
    for i, a in enumerate(chans):
        for b in chans[i + 1:]:
            for what, of in IDENTITY.items():
                if of(a) == of(b):
                    out.setdefault(a.slug, []).append(f"{what} is the same as {b.name}'s")
                    out.setdefault(b.slug, []).append(f"{what} is the same as {a.name}'s")
    return out


_cache: dict = {}


def load_channels() -> dict[str, Channel]:
    import copy

    files = sorted(CHANNELS_DIR.glob("*.yaml"))
    stamp = (str(CHANNELS_DIR), tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in files))
    if _cache.get("stamp") != stamp:
        channels = {}
        for path in files:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            channels[data["slug"]] = Channel(**data)
        _cache.update(stamp=stamp, channels=channels)
    return copy.deepcopy(_cache["channels"])


def load_channel(slug: str) -> Channel:
    channels = load_channels()
    if slug not in channels:
        raise KeyError(f"No channel profile named {slug!r} in {CHANNELS_DIR}")
    return channels[slug]
