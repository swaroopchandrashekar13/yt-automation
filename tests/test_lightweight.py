"""The dashboard stays light while it waits."""
import time

from studio import config, db


def test_profiles_are_read_again_only_when_a_file_changes(tmp_path, monkeypatch):
    import shutil
    shutil.copytree(config.CHANNELS_DIR, tmp_path / "channels")
    monkeypatch.setattr(config, "CHANNELS_DIR", tmp_path / "channels")
    first = config.load_channels()
    first["hard-light"].topics.clear()                       # a caller changing its copy changes nothing else
    assert config.load_channels()["hard-light"].topics
    reads = []
    real = config.yaml.safe_load
    monkeypatch.setattr(config.yaml, "safe_load", lambda t: reads.append(1) or real(t))
    for _ in range(5):
        config.load_channels()
    assert reads == []
    f = tmp_path / "channels" / "hard-light.yaml"
    f.write_text(f.read_text(encoding="utf-8").replace("tense, spare", "tense, very spare"), encoding="utf-8")
    assert "very spare" in config.load_channels()["hard-light"].script["tone"] and len(reads) == 3


def test_a_quiet_queue_pass_is_quick():
    from studio import production
    # conftest.py: no Creator OS to reach and no channel signed in, so the queue only waits
    production.set_production(True)
    production.tick()
    started = time.perf_counter()
    for _ in range(10):
        production.tick()
        production.summary()
    assert (time.perf_counter() - started) / 10 < 0.5

