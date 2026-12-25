from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from creator_os import documentary as doc
from creator_os.agents.common import load_json
from creator_os.media import cinema
from creator_os.providers import elevenlabs as el

ROOT = Path(__file__).resolve().parents[2] / "seed/documentaries"


def test_cinema():
    book = load_json(ROOT / "vajont-cinema.json")
    script, scenes, _, takes, _ = doc.compile_book(book)
    assert takes == doc.compile_book(load_json(ROOT / "vajont.json"))[3]
    for variant in ("a", "b"):
        with Image.open(ROOT / script["cover_art"] / f"thumb_{variant}.jpg") as im:
            assert im.size == (1280,720)
    for size in [(640,360),(360,640)]:
        for scene in scenes:
            spec = scene["visual"]
            for shot in spec["shots"]:
                if shot != "lab":
                    im = Image.new("RGBA",size)
                    cinema.draw(im,spec,shot,1,3)
                    assert im.getbbox() == (0,0,*size)


def test_director():
    book = load_json(ROOT / "vajont-cinema.json")
    shots = [["lab"] for _ in book["scenes"]]
    chain = SimpleNamespace(generate=lambda *a, **k: SimpleNamespace(json=lambda: dict(shots=shots)))
    out = doc.direct_shots(book,chain)
    assert doc.compile_book(out)[3] == doc.compile_book(book)[3]
    shots[1] = ["spill"]
    with pytest.raises(ValueError):
        doc.direct_shots(book,chain)


def test_provider(tmp_path,monkeypatch):
    st = el.get_settings().model_copy(update=dict(elevenlabs_voice_id="test",elevenlabs_usd_per_1000_chars=.2,
                                                  allow_paid_calls=False))
    monkeypatch.setattr(el,"get_settings",lambda: st)
    monkeypatch.setattr(el,"resolve",lambda *a:"fake")
    ledger,requests = [],[]
    monkeypatch.setattr(el.costs,"record",lambda *a,**k:ledger.append(a))
    monkeypatch.setattr(el.costs,"check_paid_call",lambda estimate: None)
    def post(url,**kwargs):
        requests.append(kwargs)
        text = kwargs["json"]["text"]
        times = [i/10 for i in range(len(text))]
        return SimpleNamespace(status_code=200,json=lambda: dict(audio_base64="YWJj",alignment=dict(
            characters=list(text),character_start_times_seconds=times,character_end_times_seconds=times)))
    monkeypatch.setattr(el.httpx,"post",post)
    takes = {"scene01":["One.","Two."]}
    with pytest.raises(ValueError,match="disabled"):
        el.generate(tmp_path,takes)
    st.allow_paid_calls=True
    assert el.generate(tmp_path,takes,True)["characters"] == 9
    assert not requests
    kit = el.generate(tmp_path,takes)
    assert load_json(kit / "scene01.json") == [.4]
    assert (kit / "scene01.mp3").read_bytes() == b"abc"
    assert el.generate(tmp_path,takes) == kit
    assert len(ledger) == len(requests) == 1
    assert ledger[0][3] == pytest.approx(.0018)
    with pytest.raises(ValueError):
        el.boundaries(["One."],dict(characters=[],character_start_times_seconds=[],character_end_times_seconds=[]))
