from pathlib import Path

import pytest

from studio import config
from studio.stages import assemble, captions, compliance
from studio.story import Scene, Source, Story

ROOT = Path(__file__).resolve().parent.parent


def channel():
    return config.load_channel("the-unseen-years")


def story(**kw):
    s = Story(id="t", channel="the-unseen-years", title="T", sources=[Source(id="a", title="A", url="https://example.org")],
              scenes=[Scene(kind="title", title="T", narration="Hello.")], path=ROOT / "projects" / "x" / "story.yaml")
    for k, v in kw.items():
        setattr(s, k, v)
    return s


def errors(s):
    return [i.message for i in compliance.check(s, channel()) if i.level == "error"]


def test_all_channels_load_with_fonts():
    chans = config.load_channels()
    assert set(chans) == {"the-unseen-years", "fortune-and-folly", "hard-light"}
    for ch in chans.values():
        for key in ("title", "body", "body_strong"):
            assert ch.font_path(key).exists(), (ch.slug, key)


def test_clean_story_passes():
    assert errors(story()) == []


def test_fact_without_source_is_blocked():
    s = story(scenes=[Scene(kind="text", text="x", narration="It sold a million.", fact=True)])
    assert any("no source" in e for e in errors(s))


def test_stat_and_quote_need_sources_and_attribution():
    s = story(scenes=[Scene(kind="stat", value="9", narration="n"), Scene(kind="quote", text="q", narration="n", sources=["a"])])
    errs = errors(s)
    assert any("no source" in e for e in errs)
    assert any("name of the person" in e for e in errs)


def test_unknown_source_and_vague_claims():
    s = story(scenes=[Scene(kind="text", narration="Studies show this works.", sources=[]),
                      Scene(kind="text", narration="x", sources=["nope"])])
    errs = errors(s)
    assert any("Vague claim" in e for e in errs)
    assert any("not in the sources list" in e for e in errs)


def test_synthetic_voice_must_be_disclosed():
    assert any("ai_disclosure" in e for e in errors(story(ai_disclosure=False)))


def test_image_needs_licence_note(tmp_path):
    img = tmp_path / "p.jpg"
    img.write_bytes(b"x")
    s = story(path=tmp_path / "story.yaml", scenes=[Scene(kind="image", image="p.jpg", narration="n")])
    assert any("licence" in e for e in errors(s))
    (tmp_path / "p.jpg.licence.txt").write_text("CC0, from ...")
    assert not any("licence" in e for e in errors(s))


def test_caption_cues_fill_the_sentence_exactly():
    cues = captions.cues("In 1978 he started. It took a very long time to get anywhere at all with it.", 2.0, 6.0)
    assert cues[0][0] == 2.0 and cues[-1][1] == pytest.approx(8.0)
    assert all(len(c[2].split()) <= captions.MAX_WORDS for c in cues)


def test_shot_plan_overlaps_by_crossfade():
    shots = [assemble.Shot(Path("a"), Path("a"), 3.0, 0.5, 0.5) for _ in range(3)]
    total = assemble.plan(shots)
    assert shots[1].start == pytest.approx(4.0 - assemble.XFADE)
    assert total == pytest.approx(12.0 - 2 * assemble.XFADE)


def test_demo_story_passes_checks():
    from studio.story import load_story
    s = load_story(ROOT / "projects" / "dyson-trailer" / "story.yaml")
    assert errors(s) == []


def test_initials_do_not_split_sentences():
    from studio.stages.voice import sentences
    parts = sentences("Among them were N. R. Narayana Murthy and Nandan Nilekani. Then he spoke.")
    assert parts == ["Among them were N. R. Narayana Murthy and Nandan Nilekani.", "Then he spoke."]


def test_a_short_can_be_its_own_piece(tmp_path):
    import yaml

    from studio.stages import package
    from studio.story import load_story
    scenes = [{"kind": "text", "text": "a", "narration": "one two"}, {"kind": "end", "narration": "bye"},
              {"kind": "text", "text": "b", "narration": "three", "short_only": True}, {"kind": "end", "short_only": True}]
    path = tmp_path / "story.yaml"
    data = {"id": "t", "channel": "the-unseen-years", "title": "Long title", "short_title": "Why?", "scenes": scenes}
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    s = load_story(path)
    assert s.main_scenes() == [0, 1] and s.short_scenes() == [2, 3] and s.word_count == 3
    assert package.build_short(s, channel(), 30, "kokoro", tmp_path)["title"] == "Why?"
    path.write_text(yaml.safe_dump({**data, "scenes": scenes[::-1]}), encoding="utf-8")
    with pytest.raises(ValueError, match="after all the others"):
        load_story(path)
