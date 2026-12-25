"""upload-sample: a finished sample folder goes up once, private by default, after an explicit yes."""
import json

import pytest

from creator_os import samples
from creator_os.db import Publication, Video, session
from creator_os.youtube import client

from test_youtube import ok_upload, yt_with


def make_sample(root, long_qa=True, shorts=2, run_id="run_sampletest01"):
    root.mkdir(parents=True, exist_ok=True)
    for name in ["long_form.mp4"] + [f"short_{i}.mp4" for i in range(1, shorts + 1)]:
        (root / name).write_bytes(b"\0" * 2048)
    (root / "long_form.en.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n")
    (root / "thumb_a.jpg").write_bytes(b"\xff\xd8\xff\xd9")
    meta = lambda t: {"title": t, "description": "d", "tags": ["x"], "category_id": 27, "contains_synthetic_media": True}
    (root / "metadata.json").write_text(json.dumps({
        "run_id": run_id,
        "long": {"metadata": meta("Long one"), "duration_s": 120.0, "qa": {"passed": long_qa}, "compliance": {"passed": True}},
        "shorts": [{"metadata": meta(f"Short {i} #Shorts"), "duration_s": 40.0, "qa": {"passed": True}} for i in range(1, shorts + 1)],
    }))
    return root


@pytest.fixture
def connected(monkeypatch):
    monkeypatch.setattr(client, "is_connected", lambda: True)
    monkeypatch.setattr(client, "channel_info", lambda yt=None: {"title": "My Channel"})
    monkeypatch.setattr(client.time, "sleep", lambda s: None)


def test_declining_uploads_nothing(tmp_path, connected, monkeypatch):
    monkeypatch.setattr(client, "upload_video", lambda *a, **k: pytest.fail("must not upload"))
    out = samples.upload_sample(make_sample(tmp_path / "s"), confirm=lambda q: "no", out=lambda *a: None)
    assert out == []
    with session() as s:
        assert s.query(Video).filter(Video.id.like("vid_run_sampletest01%")).count() == 0


def test_uploads_long_and_shorts_once_private(tmp_path, connected, monkeypatch):
    # long: insert + thumbnail + captions; each Short: insert only
    seq = ok_upload("ytLong") + [({"status": "200"}, "{}"), ({"status": "200"}, json.dumps({"id": "cap1"}))]
    seq += ok_upload("ytS1") + ok_upload("ytS2")
    monkeypatch.setattr(client, "youtube", lambda creds=None: yt_with(seq))
    folder = make_sample(tmp_path / "s")
    lines = []
    res = samples.upload_sample(folder, confirm=lambda q: "yes", out=lines.append)
    assert [r["youtube_video_id"] for r in res] == ["ytLong", "ytS1", "ytS2"]
    assert {r["privacy"] for r in res} == {"private"}
    assert res[0]["thumbnail"] == "set" and res[0]["captions"] == "uploaded"
    assert "captions" not in res[1] and "thumbnail" not in res[1]
    assert any("youtu.be/ytLong" in l for l in lines)

    # second run: same video ids, so nothing is uploaded again
    monkeypatch.setattr(client, "youtube", lambda creds=None: pytest.fail("must not call YouTube again"))
    again = samples.upload_sample(folder, confirm=lambda q: "yes", out=lambda *a: None)
    assert all(r["deduplicated"] for r in again)
    with session() as s:
        assert s.query(Publication).filter(Publication.video_id.like("vid_run_sampletest01%"), Publication.status == "uploaded").count() == 3


def test_refuses_public_failed_qa_missing_files_and_no_connection(tmp_path, connected, monkeypatch):
    monkeypatch.setattr(client, "upload_video", lambda *a, **k: pytest.fail("must not upload"))
    yes = lambda q: "yes"
    with pytest.raises(samples.SampleError, match="unlisted or private"):
        samples.upload_sample(make_sample(tmp_path / "a"), privacy="public", confirm=yes)
    with pytest.raises(samples.SampleError, match="QA and compliance"):
        samples.upload_sample(make_sample(tmp_path / "b", long_qa=False), confirm=yes)
    broken = make_sample(tmp_path / "c")
    (broken / "short_2.mp4").unlink()
    with pytest.raises(samples.SampleError, match="short_2.mp4"):
        samples.upload_sample(broken, confirm=yes)
    monkeypatch.setattr(client, "is_connected", lambda: False)
    with pytest.raises(samples.SampleError, match="not connected"):
        samples.upload_sample(make_sample(tmp_path / "d"), confirm=yes)


def test_real_sample_metadata_loads(tmp_path):
    """The exported sample format (as in samples/*/metadata.json) is read correctly."""
    s = samples.load_sample(make_sample(tmp_path / "e", shorts=2))
    assert [i["kind"] for i in s["items"]] == ["long", "short", "short"]
    assert s["items"][0]["captions"].name == "long_form.en.srt" and s["items"][0]["thumbnail"].name == "thumb_a.jpg"
