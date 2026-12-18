"""Every test runs in its own folders and can't reach anything real: no running Creator OS, no YouTube sign-in,
no videos, database or upload log of yours, no Windows scheduled task or sleep setting. A test that needs one of these
sets up a fake itself."""
import pytest


@pytest.fixture(autouse=True)
def nothing_real(tmp_path_factory, monkeypatch):
    from studio import config

    home = tmp_path_factory.mktemp("studio")
    monkeypatch.setattr(config, "OUTPUT_DIR", home / "output")
    monkeypatch.setattr(config, "DB_PATH", home / "output" / "studio.db")
    monkeypatch.setattr(config, "SECRETS_DIR", home / "secrets")          # no channel tokens
    monkeypatch.setenv("CREATOR_OS_URL", "http://127.0.0.1:9")           # nothing listens there
    monkeypatch.delenv("STUDIO_CLIENT_SECRETS", raising=False)
    monkeypatch.delenv("STUDIO_ACCESS_KEY", raising=False)
    monkeypatch.delenv("PORTAL_URL", raising=False)                     # never sends anything to the portal
    monkeypatch.delenv("PORTAL_SYNC_KEY", raising=False)
    from studio import creator_api
    creator_api._seen.clear()                                             # nothing remembered from another test
    from studio import ondemand
    monkeypatch.setattr(ondemand, "_set_state", lambda flags: None)       # never touches the computer's sleep
    monkeypatch.setattr(ondemand, "stay_awake", lambda *a, **k: None)     # no thread outliving its test
    monkeypatch.setattr(ondemand, "book", lambda when, run=None: "booked (test)")
    monkeypatch.setattr(ondemand, "keep_running", lambda run=None: "kept (test)")
    from studio import published
    monkeypatch.setattr(published, "refresh_soon", lambda force=False: False)   # never reads YouTube
    def no_youtube(url, timeout=15):
        raise AssertionError(f"a test tried to read {url}")
    monkeypatch.setattr(published, "_get", no_youtube)
