"""Per-channel profiles: complete, valid, and no two channels alike."""
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from studio import config
from studio.stages import assemble, captions, music, visuals
from studio.story import Scene, Story, load_story

SHOWCASE = Path(__file__).parent / "fixtures" / "showcase" / "story.yaml"


@pytest.fixture()
def channels():
    return config.load_channels()


def test_every_profile_is_complete(channels):
    assert len(channels) == 3
    for ch in channels.values():
        assert config.validate_channel(ch) == [], ch.slug
        assert set(ch.script) == set(config.SCRIPT_FIELDS), ch.slug
        assert ch.look["layout"] and ch.thumbnail["style"] and ch.length and ch.cadence and ch.wording["sign_off"]
        assert isinstance(ch.shorts["enabled"], bool) and len(ch.topics) >= 8
        assert ch.words["min"] == ch.length["min_minutes"] * config.WORDS_PER_MINUTE


def test_no_two_channels_share_anything_viewers_recognise_them_by(channels):
    assert config.lookalikes(channels) == {}


def test_topic_pools_do_not_overlap(channels):
    titles = [t["title"].lower() for ch in channels.values() for t in ch.topics]
    assert len(titles) == len(set(titles))


@pytest.mark.parametrize("change, shared", [
    (lambda c: c.voice.update(voice="bm_george"), "the narrator's voice"),
    (lambda c: c.look.update(layout="centred"), "the layout"),
    (lambda c: c.thumbnail.update(style="spotlight"), "the thumbnail style"),
    (lambda c: c.music.update(generate="warm"), "the music"),
    (lambda c: c.fonts.update(title="brand/fonts/Fraunces.ttf"), "the title font"),
])
def test_a_channel_that_copies_another_is_not_produced(channels, change, shared, tmp_path, monkeypatch):
    from studio import production
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    change(channels["hard-light"])
    assert any(shared in p for p in config.lookalikes(channels)["hard-light"])
    monkeypatch.setattr(config, "load_channels", lambda: channels)
    production.sync_topics()
    assert shared in production.channel_state(channels["hard-light"])["reason"]
    assert production.channel_state(channels["fortune-and-folly"])["reason"] is None


@pytest.mark.parametrize("change, message", [
    (lambda c: c.look.update(layout="fancy"), "look.layout"),
    (lambda c: c.look.update(motion="spin"), "look.motion"),
    (lambda c: c.thumbnail.update(style="shouty"), "thumbnail.style"),
    (lambda c: c.length.update(min_minutes=9, max_minutes=5), "length"),
    (lambda c: c.length.update(max_minutes="ten"), "length"),
    (lambda c: c.cadence.update(per_week=0), "per_week"),
    (lambda c: c.cadence.update(max_waiting_review=0), "max_waiting_review"),
    (lambda c: c.script.update(mood="dark"), "script"),
    (lambda c: c.wording.update(chapter_label="{title}"), "chapter_label"),
    (lambda c: c.topics.append({"angle": "no title"}), "topics"),
])
def test_mistakes_in_a_profile_are_explained(channels, change, message):
    ch = channels["hard-light"]
    change(ch)
    assert any(message in p for p in config.validate_channel(ch))


def test_the_same_story_looks_different_on_every_channel(channels, tmp_path):
    story = load_story(SHOWCASE)
    pictures = {}
    for slug, ch in channels.items():
        shots = visuals.render_scenes(story, ch, tmp_path / slug, 320, 180)
        shots.append(visuals.render_thumbnail(story, ch, tmp_path / slug / "thumb.jpg"))
        # grey, with each picture's own average removed: what differs is the composition, not just the colours
        pictures[slug] = []
        for p in shots:
            a = np.asarray(Image.open(p).convert("L").resize((64, 36)), dtype=float)
            pictures[slug].append((a - a.mean()) / (a.std() + 1e-6))
    slugs = list(pictures)
    for i, a in enumerate(slugs):
        for b in slugs[i + 1:]:
            for n, (x, y) in enumerate(zip(pictures[a], pictures[b])):
                alike = abs(float((x * y).mean()))     # 1 is the same composition, 0 has nothing in common
                assert alike < 0.75, (a, b, n, alike)


@pytest.mark.parametrize("size", [(320, 180), (180, 320)])
def test_every_layout_draws_every_kind_of_scene(channels, tmp_path, size):
    story = load_story(SHOWCASE)
    for slug, ch in channels.items():
        for p in visuals.render_scenes(story, ch, tmp_path / slug, *size):
            assert Image.open(p).size == (size[0] * visuals.SCALE, size[1] * visuals.SCALE)


@pytest.mark.parametrize("size", [(320, 180), (180, 320)])
def test_long_text_stays_clear_of_the_captions(channels, tmp_path, size):
    """The longest text the checks allow still ends above the caption band."""
    long = "Interdepartmental communications about transcontinental reorganisation requirements"
    items = [{"value": "Contractor software", "label": long} for _ in range(5)]
    story = Story(id="t", channel="hard-light", title=long, path=SHOWCASE, scenes=[
        Scene(kind="title", title=long, subtitle=long), Scene(kind="text", text=long * 2), Scene(kind="quote", text=long * 2, attribution=long),
        Scene(kind="list", title=long[:50], items=[long] * 5), Scene(kind="compare", title=long[:50], items=items[:2]),
        Scene(kind="milestones", title=long[:50], items=items), Scene(kind="stat", value="1,234,567,890", label=long)])
    for slug in ("hard-light", "fortune-and-folly"):
        blank = visuals.render_scenes(Story(id="b", channel=slug, title="", path=SHOWCASE, scenes=[Scene(kind="text", text=" ")] * 7),
                                      channels[slug], tmp_path / f"{slug}-blank", *size)
        for scene, a, b in zip(story.scenes, visuals.render_scenes(story, channels[slug], tmp_path / slug, *size), blank):
            x, y = (np.asarray(Image.open(p).convert("L"), dtype=int) for p in (a, b))
            changed = np.nonzero((abs(x - y) > 24).any(axis=1))[0]
            limit = {"hard-light": (0.72, 0.60), "fortune-and-folly": (0.83, 0.66)}[slug][size[1] > size[0]]
            assert changed.max() / x.shape[0] <= limit, (slug, scene.kind, changed.max() / x.shape[0])


def test_caption_styles_differ(channels, tmp_path):
    styles = {}
    for slug, ch in channels.items():
        out = tmp_path / f"{slug}.ass"
        captions.write_ass([(0, 1, "He went back")], out, "X", 1920, 1080, ch.palette["text"], ch.look.get("captions"))
        text = out.read_text(encoding="utf-8")
        styles[slug] = next(line for line in text.splitlines() if line.startswith("Style:")).split(",", 4)[4]
        assert ("HE WENT BACK" in text) == (slug == "hard-light")
    assert len(set(styles.values())) == 3


def test_camera_movement_is_part_of_a_clips_identity(tmp_path):
    still = tmp_path / "s.png"
    still.write_bytes(b"x")
    keys = {assemble.shot_key(assemble.Shot(still, still, 1, 0, 0, motion=m), 0, 320, 180, 24) for m in config.MOTIONS}
    assert len(keys) == 3


def test_music_moods_differ_by_more_than_their_chords():
    assert len({music.TEXTURES.get(m, "") for m in ("warm", "tense", "minimal")}) == 3
