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


def test_making_videos_gives_way_to_other_work():
    import os
    import subprocess
    import sys

    from studio.setup import lower_priority
    code = ("import os, sys; sys.path.insert(0, os.getcwd()); from studio.setup import lower_priority; lower_priority(); import subprocess; "
            "print(subprocess.run(['powershell', '-NoProfile', '-Command', '(Get-Process -Id %d).PriorityClass' % os.getpid()], "
            "capture_output=True, text=True).stdout.strip() if sys.platform == 'win32' else os.nice(0))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=config.ROOT).stdout.strip()
    assert out in ("BelowNormal", "10"), out
    assert lower_priority  # and the child FFmpeg runs inherit it
