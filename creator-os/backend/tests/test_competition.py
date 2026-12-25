"""Competition research (read-only YouTube data): demand/competition per topic with a 14-day cache, peer packaging
patterns, the SEO prompt using both, and the CLI commands. A fake YouTube client; no network."""
import json

import pytest

from creator_os import cli, competition
from creator_os.agents.distribution import SEOAgent
from creator_os.db import Channel, session
from creator_os.providers.llm import LLMChain, LLMResult


class _Req:
    def __init__(self, result):
        self.result = result

    def execute(self):
        return self.result


class _Endpoint:
    def __init__(self, name, fn, log):
        self.name, self.fn, self.log = name, fn, log

    def list(self, **kw):
        self.log.append((self.name, kw))
        return _Req(self.fn(**kw))


def _video(vid, title, views, channel="c_big", minutes=12, published="2024-01-01T00:00:00Z", tags=("a",), desc="Story. #Tag"):
    return {"id": vid, "snippet": {"title": title, "channelId": channel, "channelTitle": {"c_big": "Big Docs", "c_small": "Small Docs"}[channel],
                                   "publishedAt": published, "tags": list(tags), "description": desc},
            "statistics": {"viewCount": str(views)}, "contentDetails": {"duration": f"PT{minutes}M"}}


class FakeYouTube:
    def __init__(self):
        self.log = []
        self.videos_by_id = {
            "v1": _video("v1", "Ego in Engineering: The Quebec Bridge Collapse", 2_000_000),
            "v2": _video("v2", "The Bridge That Collapsed Twice", 600_000, channel="c_small"),
            "v3": _video("v3", "Quebec Bridge 1907", 10_000, channel="c_small"),
            "p1": _video("p1", "Joints Stuffed With Newspaper: The Ronan Point Disaster", 3_000_000),
            "p2": _video("p2", "A Normal Upload", 500_000),
            "p3": _video("p3", "Another Upload", 400_000, published="2024-03-01T00:00:00Z"),
            "s1": _video("s1", "A Short #Shorts", 90_000, minutes=1),
        }
        self.channel_items = {"c_big": {"id": "c_big", "statistics": {"subscriberCount": "1500000"}},
                              "c_small": {"id": "c_small", "statistics": {"subscriberCount": "20000"}}}

    def search(self):
        return _Endpoint("search", lambda **kw: {"items": [{"id": {"videoId": v}} for v in ("v1", "v2", "v3")]}, self.log)

    def videos(self):
        return _Endpoint("videos", lambda id, **kw: {"items": [self.videos_by_id[i] for i in id.split(",") if i in self.videos_by_id]}, self.log)

    def channels(self):
        def fn(**kw):
            if "forHandle" in kw:
                return {"items": [{"id": "c_big", "snippet": {"title": "Big Docs"}, "statistics": {"subscriberCount": "1500000"},
                                   "contentDetails": {"relatedPlaylists": {"uploads": "UU_big"}}}]} if kw["forHandle"] == "@big" else {"items": []}
            return {"items": [self.channel_items[i] for i in kw["id"].split(",") if i in self.channel_items]}
        return _Endpoint("channels", fn, self.log)

    def playlistItems(self):
        return _Endpoint("playlistItems", lambda **kw: {"items": [{"contentDetails": {"videoId": v}} for v in ("p1", "p2", "p3", "s1")]}, self.log)


def test_topic_competition_numbers_verdict_and_cache():
    yt = FakeYouTube()
    d = competition.topic_competition("Quebec Bridge collapse 1907", yt=yt)
    assert (d["top_views"], d["median_views"], d["videos_over_1m"], d["big_channels"]) == (2_000_000, 600_000, 1, 1)
    assert d["verdict"] == "proven demand, room to stand out" and d["rows"][0]["channel"] == "Big Docs" and d["rows"][0]["subs"] == 1_500_000
    calls = len(yt.log)
    assert competition.topic_competition("quebec bridge  collapse 1907", yt=yt)["top_views"] == 2_000_000  # cached: same key, no calls
    assert len(yt.log) == calls
    competition.topic_competition("Quebec Bridge collapse 1907", yt=yt, refresh=True)
    assert len(yt.log) > calls
    titles = competition.competitor_titles("Quebec Bridge collapse 1907", check=False)
    assert titles[0] == {"title": "Ego in Engineering: The Quebec Bridge Collapse", "channel": "Big Docs", "views": 2_000_000}


def test_verdicts():
    assert competition.verdict({"median_views": 600_000, "top_views": 9_000_000, "videos_over_1m": 4, "big_channels": 3}).startswith("proven demand, crowded")
    assert competition.verdict({"median_views": 100, "top_views": 1_000}).startswith("little demand")


def test_never_raises_without_youtube():
    assert competition.topic_competition("anything at all") == {}  # not connected in tests
    assert competition.competitor_titles("anything at all") == []


def test_scan_peers_patterns_and_title_examples():
    data = competition.scan_peers(["@big", "@missing"], yt=FakeYouTube())
    c = data["channels"]["@big"]
    assert "@missing" not in data["channels"] and c["name"] == "Big Docs" and c["subs"] == 1_500_000
    assert c["shorts_share_pct"] == 25 and c["long_minutes_median"] == 12.0 and c["long_views_median"] == 500_000
    assert c["titles_hook_then_name_pct"] == 33 and c["uses_tags_pct"] == 100 and c["hashtags_pct"] == 100
    assert c["best"][0] == {"title": "Joints Stuffed With Newspaper: The Ronan Point Disaster", "views": 3_000_000, "x_median": 6.0}
    assert competition.peer_title_examples() == ["Joints Stuffed With Newspaper: The Ronan Point Disaster"]  # only >= 2x median
    assert json.loads((competition.research_dir() / "peers.json").read_text(encoding="utf-8"))["channels"]["@big"]["name"] == "Big Docs"


def test_seo_prompt_uses_competitors_and_peer_examples(tmp_path, monkeypatch):
    with session() as s:
        s.add(Channel(name="Fatal Flaws", brand={"name": "Fatal Flaws"}, niche="one engineering failure and the design flaw behind it, in every video"))
    yt = FakeYouTube()
    competition.topic_competition("The Quebec Bridge Collapse", yt=yt)
    competition.scan_peers(["@big"], yt=yt)
    calls = len(yt.log)
    prompts = []
    monkeypatch.setattr(LLMChain, "available", lambda self, grounded=False: True)
    monkeypatch.setattr(LLMChain, "generate", lambda self, prompt, *a, **k: prompts.append(prompt) or LLMResult(json.dumps({
        "title": "The Weight Nobody Recalculated: The Quebec Bridge Collapse", "summary": "In 1907 the bridge fell. You'll see why.",
        "tags": ["quebec bridge collapse"], "hashtags": ["#QuebecBridge", "#Engineering"], "thumbnail_text": "WEIGHT IGNORED",
        "shorts_titles": []}), "fake", "fake-1"))
    script = {"title": "The Quebec Bridge Collapse", "topic_title": "The Quebec Bridge Collapse", "angle": "x",
              "sections": [{"beats": [{"text": "In 1907 it fell.", "fact_ids": ["f1"]}]}], "sources": []}
    sp = tmp_path / "script.json"
    sp.write_text(json.dumps(script))
    out = SEOAgent().run({"script_path": str(sp), "chapters": [], "duration_s": 100, "shorts": []}, "run_comp")
    assert len(yt.log) == calls  # the cached search was reused: no new YouTube call
    assert '"Ego in Engineering: The Quebec Bridge Collapse" (Big Docs, 2,000,000 views)' in prompts[0]
    assert "never reuse their wording" in prompts[0]
    assert "Joints Stuffed With Newspaper: The Ronan Point Disaster" in prompts[0] and "for the format only" in prompts[0]
    assert out.long["title"] == "The Weight Nobody Recalculated: The Quebec Bridge Collapse"
    assert out.long["competing_titles"][0] == "Ego in Engineering: The Quebec Bridge Collapse"


def test_cli_commands(monkeypatch, capsys):
    yt = FakeYouTube()
    monkeypatch.setattr(competition, "_client", lambda client=None: yt)
    cli.main(["topic-check", "Quebec Bridge collapse 1907"])
    out = capsys.readouterr().out
    assert "proven demand, room to stand out" in out and "Ego in Engineering" in out
    cli.main(["peer-research", "--handle", "@big"])
    out = capsys.readouterr().out
    assert "Big Docs (1,500,000 subs)" in out and "Joints Stuffed With Newspaper" in out and "peers.json" in out


@pytest.fixture(autouse=True)
def _clean_research():
    yield
    for name in ("topics.json", "peers.json"):
        p = competition.research_dir() / name
        if p.exists():
            p.unlink()
