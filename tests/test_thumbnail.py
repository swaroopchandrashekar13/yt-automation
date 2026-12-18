"""A story can bring its own finished thumbnail (thumbnail: in story.yaml)."""
from pathlib import Path

import pytest
import yaml
from PIL import Image

from studio.config import load_channel
from studio.stages.visuals import THUMBNAIL_MAX_BYTES, render_thumbnail
from studio.story import load_story, save_story

FIXTURE = Path(__file__).parent / "fixtures" / "showcase" / "story.yaml"
PILOTS = Path(__file__).resolve().parent.parent / "projects"


def story_dir(tmp_path: Path, **extra) -> Path:
    data = yaml.safe_load(FIXTURE.read_text()) | extra
    folder = tmp_path / "story"
    folder.mkdir()
    (folder / "story.yaml").write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
    return folder


def test_own_thumbnail_is_used_as_a_1280x720_jpeg(tmp_path):
    folder = story_dir(tmp_path, thumbnail="thumbnail.png")
    Image.new("RGB", (1280, 720), (200, 30, 40)).save(folder / "thumbnail.png")
    story = load_story(folder / "story.yaml")
    out = render_thumbnail(story, load_channel(story.channel), tmp_path / "thumbnail.jpg")
    with Image.open(out) as img:
        assert img.format == "JPEG" and img.size == (1280, 720)
        r, g, b = img.getpixel((640, 360))
        assert r > 180 and g < 60 and b < 70


def test_other_sizes_are_fitted_and_kept_under_youtubes_2_mb(tmp_path):
    folder = story_dir(tmp_path, thumbnail="big.png")
    Image.effect_noise((3000, 2000), 120).convert("RGB").save(folder / "big.png")
    story = load_story(folder / "story.yaml")
    out = render_thumbnail(story, load_channel(story.channel), tmp_path / "thumbnail.jpg")
    with Image.open(out) as img:
        assert img.size == (1280, 720)
    assert out.stat().st_size <= THUMBNAIL_MAX_BYTES


def test_without_one_the_pipeline_draws_a_thumbnail(tmp_path):
    folder = story_dir(tmp_path)
    story = load_story(folder / "story.yaml")
    assert story.thumbnail_file is None
    out = render_thumbnail(story, load_channel(story.channel), tmp_path / "thumbnail.jpg")
    with Image.open(out) as img:
        assert img.size == (1280, 720)
    save_story(story)
    assert "thumbnail" not in yaml.safe_load((folder / "story.yaml").read_text())


@pytest.mark.parametrize("value, message", [
    ("missing.png", "was not found"),
    ("../elsewhere.png", "in the story's folder"),
    ("/tmp/abs.png", "in the story's folder"),
    ("notes.txt", "PNG or JPG"),
])
def test_bad_thumbnail_values_are_refused_when_the_story_loads(tmp_path, value, message):
    folder = story_dir(tmp_path, thumbnail=value)
    with pytest.raises(ValueError, match=message):
        load_story(folder / "story.yaml")


def test_saving_keeps_the_thumbnail(tmp_path):
    folder = story_dir(tmp_path, thumbnail="thumbnail.png")
    Image.new("RGB", (1280, 720)).save(folder / "thumbnail.png")
    save_story(load_story(folder / "story.yaml"))
    assert load_story(folder / "story.yaml").thumbnail == "thumbnail.png"


@pytest.mark.parametrize("pilot", ["dyson-unseen-years", "infosys-the-offer", "newton-south-sea"])
def test_pilots_use_their_chosen_canva_thumbnail(pilot):
    story = load_story(PILOTS / pilot / "story.yaml")
    assert story.thumbnail == "thumbnail.png"
    with Image.open(story.thumbnail_file) as img:
        assert img.size == (1280, 720)
