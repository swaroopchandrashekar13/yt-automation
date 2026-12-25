"""Competition research on YouTube: public data, read-only (docs/GROWTH_STRATEGY.md).

* topic_competition(query): the top search results for a topic (title, channel, its size, views, age) with simple
  demand and competition numbers. The SEO step uses it so each title is written to stand apart from what already
  ranks, and `creator-os topic-check` uses it to choose topics with demand and room.
* scan_peers(handles): how peer channels package their videos (cadence, length, title patterns, best performers).
  `creator-os peer-research` saves it; the SEO step shows the peers' best titles to the model as examples of the format.

Quota (YouTube Data API): a search costs 100 units, channel/video/playlist lookups 1 unit each, from the default
10,000 a day; uploads are limited separately by the channel. Results are cached in data/research/ for 14 days.
Every call is best effort: no connection or an API error returns nothing and never stops a run."""
from __future__ import annotations

import json
import re
import statistics as stx
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import get_settings
from .logging_setup import get_logger

log = get_logger("competition")
CACHE_DAYS = 14
# Channels closest to an engineering-failure explainer channel, from the 2026-12-14 research (docs/GROWTH_STRATEGY.md)
DEFAULT_PEERS = ["@PlainlyDifficult", "@FascinatingHorror", "@brickimmortar", "@DisasterBreakdown", "@PracticalEngineeringChannel",
                 "@RealEngineering", "@MustardChannel", "@MentourPilot", "@kylehill", "@TheB1M"]


def research_dir() -> Path:
    d = get_settings().data_dir / "research"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _load(name: str) -> dict:
    p = research_dir() / name
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except ValueError:
        return {}


def _save(name: str, data: dict) -> None:
    (research_dir() / name).write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def _key(query: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", query.lower()))


def _fresh(d: dict) -> bool:
    try:
        return _now() - datetime.fromisoformat(d["checked_at"]) < timedelta(days=CACHE_DAYS)
    except (KeyError, ValueError):
        return False


def iso_seconds(d: str) -> int:
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", d or "")
    if not m:
        return 0
    dd, h, mi, s = (int(x or 0) for x in m.groups())
    return dd * 86400 + h * 3600 + mi * 60 + s


def _client(yt):
    if yt is not None:
        return yt
    from .youtube import client as ytc

    if not ytc.is_connected():
        raise RuntimeError("YouTube is not connected")
    return ytc.youtube()


def verdict(d: dict) -> str:
    """Plain-words reading of demand and competition."""
    demand = d.get("median_views", 0) >= 50_000 or d.get("top_views", 0) >= 500_000
    crowded = d.get("big_channels", 0) >= 3 or d.get("videos_over_1m", 0) >= 3
    if demand and crowded:
        return "proven demand, crowded: only with a sharply different angle"
    if demand:
        return "proven demand, room to stand out"
    return "little demand so far: cheap to rank, few viewers searching"


def topic_competition(query: str, yt=None, refresh: bool = False, max_results: int = 10) -> dict:
    """Top YouTube results for `query` and their numbers. Cached per query for 14 days. {} when it can't be checked."""
    cache = _load("topics.json")
    k = _key(query)
    if not refresh and k in cache and _fresh(cache[k]):
        return cache[k]
    try:
        yt = _client(yt)
        items = yt.search().list(part="id", q=query, type="video", maxResults=max_results, relevanceLanguage="en").execute().get("items", [])
        ids = [it["id"]["videoId"] for it in items if it.get("id", {}).get("videoId")]
        if not ids:
            return {}
        vids = yt.videos().list(part="snippet,statistics", id=",".join(ids)).execute().get("items", [])
        chans = yt.channels().list(part="statistics", id=",".join({v["snippet"]["channelId"] for v in vids})).execute().get("items", [])
    except Exception as e:  # noqa: BLE001 - research must never stop a run
        log.warning("topic check failed", extra={"data": {"query": query, "error": str(e)[:300]}})
        return {}
    subs = {c["id"]: int(c.get("statistics", {}).get("subscriberCount", 0) or 0) for c in chans}
    now = _now()
    rows = []
    for v in vids:
        sn = v["snippet"]
        published = datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00"))
        rows.append({"title": sn["title"], "channel": sn.get("channelTitle", ""), "subs": subs.get(sn["channelId"], 0),
                     "views": int(v.get("statistics", {}).get("viewCount", 0) or 0), "years": round((now - published).days / 365, 1)})
    rows.sort(key=lambda r: -r["views"])
    views = [r["views"] for r in rows] or [0]
    d = {"query": query, "checked_at": now.isoformat(), "top_views": max(views), "median_views": int(stx.median(views)),
         "videos_over_1m": sum(v >= 1_000_000 for v in views), "big_channels": sum(r["subs"] >= 1_000_000 for r in rows),
         "newest_years": min((r["years"] for r in rows), default=0.0), "rows": rows}
    d["verdict"] = verdict(d)
    cache[k] = d
    _save("topics.json", cache)
    return d


def competitor_titles(topic: str, limit: int = 5, check: bool = True) -> list[dict]:
    """Titles already ranking for a topic (most viewed first), from the cache or, when `check`, a fresh search."""
    d = topic_competition(topic) if check else _load("topics.json").get(_key(topic), {})
    return [{"title": r["title"], "channel": r["channel"], "views": r["views"]} for r in (d.get("rows") or [])[:limit]]


def scan_peers(handles: list[str] | None = None, yt=None, per_channel: int = 50) -> dict:
    """How peer channels package videos. About 3 quota units per channel. Saves data/research/peers.json."""
    yt = _client(yt)
    out = {"checked_at": _now().isoformat(), "channels": {}}
    for h in handles or DEFAULT_PEERS:
        try:
            items = yt.channels().list(part="snippet,statistics,contentDetails", forHandle=h).execute().get("items", [])
            if not items:
                continue
            ch = items[0]
            uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]
            pl = yt.playlistItems().list(part="contentDetails", playlistId=uploads, maxResults=min(per_channel, 50)).execute()
            ids = [it["contentDetails"]["videoId"] for it in pl.get("items", [])]
            vids = yt.videos().list(part="snippet,contentDetails,statistics", id=",".join(ids)).execute().get("items", []) if ids else []
        except Exception as e:  # noqa: BLE001
            log.warning("peer scan failed", extra={"data": {"handle": h, "error": str(e)[:300]}})
            continue
        longs = [{"title": v["snippet"]["title"], "views": int(v.get("statistics", {}).get("viewCount", 0) or 0),
                  "seconds": iso_seconds(v["contentDetails"]["duration"]), "published": v["snippet"]["publishedAt"],
                  "tags": bool(v["snippet"].get("tags")), "hashtags": bool(re.search(r"#\w+", v["snippet"].get("description", "")))}
                 for v in vids]
        shorts = [v for v in longs if v["seconds"] <= 180]
        longs = [v for v in longs if v["seconds"] > 180]
        med = stx.median([v["views"] for v in longs]) if longs else 0
        titles = [v["title"] for v in longs]
        dates = sorted(datetime.fromisoformat(v["published"].replace("Z", "+00:00")) for v in longs)
        span = max(1, (dates[-1] - dates[0]).days) if len(dates) > 1 else 30
        out["channels"][h] = {
            "name": ch["snippet"]["title"], "subs": int(ch["statistics"].get("subscriberCount", 0) or 0),
            "long_per_month": round(len(longs) / span * 30, 1), "shorts_share_pct": round(100 * len(shorts) / max(len(vids), 1)),
            "long_minutes_median": round(stx.median([v["seconds"] for v in longs]) / 60, 1) if longs else 0,
            "long_views_median": int(med),
            "title_chars_median": int(stx.median([len(t) for t in titles])) if titles else 0,
            "titles_hook_then_name_pct": round(100 * sum(bool(re.search(r":| - | \| ", t)) for t in titles) / max(len(titles), 1)),
            "uses_tags_pct": round(100 * sum(v["tags"] for v in longs) / max(len(longs), 1)),
            "hashtags_pct": round(100 * sum(v["hashtags"] for v in longs) / max(len(longs), 1)),
            "best": [{"title": v["title"], "views": v["views"], "x_median": round(v["views"] / max(med, 1), 1)}
                     for v in sorted(longs, key=lambda v: -v["views"])[:5]],
        }
    _save("peers.json", out)
    return out


def peer_title_examples(limit: int = 8) -> list[str]:
    """The peers' best titles (well above each channel's median), as format examples. [] before any peer scan."""
    chans = _load("peers.json").get("channels", {})
    best = sorted((b for c in chans.values() for b in c.get("best", [])
                   if b.get("x_median", 0) >= 2 and len(re.findall(r"\b[A-Z]{4,}\b", b["title"])) <= 1),  # no shouting: our titles don't
                  key=lambda b: -b["x_median"])
    return [b["title"] for b in best[:limit]]
