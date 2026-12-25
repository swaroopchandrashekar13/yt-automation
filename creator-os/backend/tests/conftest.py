"""Test configuration: an isolated data dir, offline providers, small render sizes."""
import os
import sys
import tempfile
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[2]
_tmp = Path(tempfile.mkdtemp(prefix="cos-test-"))
os.environ.update({
    "CREATOR_OS_DATA_DIR": str(_tmp),
    "CREATOR_OS_ENCRYPTION_KEY": Fernet.generate_key().decode(),
    "CREATOR_OS_LLM_CHAIN": "offline",
    "CREATOR_OS_TTS_CHAIN": "espeak",
    "CREATOR_OS_GEMINI_API_KEY": "",
    "CREATOR_OS_OWNER_TOKEN": "test-token",
    # ... and the owner's publishing choices (Fatal Flaws publishes public), so tests see this app's defaults
    "CREATOR_OS_CALIBRATION_PRIVACY": "private", "CREATOR_OS_CALIBRATION_UPLOADS": "3", "CREATOR_OS_PUBLIC_PUBLISHING_ENABLED": "false",
    "CREATOR_OS_PRIVATE_ONLY": "false", "CREATOR_OS_BLOCKED_HANDLES": "fatalflawsdocs", "CREATOR_OS_OWNER_ANSWERS": "true",
    "CREATOR_OS_FPS": "24",
    # the 4-6 minute format most tests are written for; test_engineers_cut.py asks for the engineer's cut itself
    "CREATOR_OS_EPISODE_FORMAT": "classic",
    "CREATOR_OS_LONG_WIDTH": "480", "CREATOR_OS_LONG_HEIGHT": "270",
    "CREATOR_OS_SHORT_WIDTH": "270", "CREATOR_OS_SHORT_HEIGHT": "480",
    "CREATOR_OS_YOUTUBE_CLIENT_SECRETS_FILE": str(_tmp / "no_client_secret.json"),
    # backend/.env is read too when tests run from backend/: blank the owner's CLI choices so tests see the defaults
    "CREATOR_OS_CLAUDE_CODE_MODEL_FAST": "", "CREATOR_OS_CLAUDE_CODE_MODEL_SMART": "", "CREATOR_OS_CLAUDE_CODE_EXTRA_ARGS": "",
    "CREATOR_OS_CODEX_MODEL_FAST": "", "CREATOR_OS_CODEX_MODEL_SMART": "", "CREATOR_OS_CODEX_EXTRA_ARGS": "",
    # ... and what `creator-os gpu-setup` writes there, so no test reaches a real GPU endpoint
    "CREATOR_OS_DEFAULT_VISUALS": "", "CREATOR_OS_OPENING": "off", "CREATOR_OS_VIDEO_GEN_PROVIDER": "", "CREATOR_OS_VIDEO_GEN_PROFILES": "{}",
    "CREATOR_OS_RUNPOD_ENDPOINT_ID": "", "CREATOR_OS_RUNPOD_API_KEY": "", "CREATOR_OS_ALLOW_PAID_CALLS": "false",
    "CREATOR_OS_VIDEO_GEN_DEFAULT_PROFILE": "standard", "CREATOR_OS_VIDEO_GEN_USD_PER_HOUR": "1.34",
    "CREATOR_OS_VIDEO_GEN_SERVERLESS_IDLE_S": "5", "CREATOR_OS_VIDEO_GEN_CLIP_TIMEOUT_S": "1200",
    "CREATOR_OS_DAILY_BUDGET_USD": "0", "CREATOR_OS_MONTHLY_BUDGET_USD": "0", "CREATOR_OS_VIDEO_GEN_MAX_USD_PER_VIDEO": "5",
    "CREATOR_OS_VIDEO_GEN_MONTHLY_BUDGET_USD": "40",
})
sys.path.insert(0, str(ROOT / "backend"))

from creator_os.config import reset_settings  # noqa: E402
from creator_os.db import init_db  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    """Every test gets its own database and settings."""
    monkeypatch.setenv("CREATOR_OS_DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    reset_settings()
    init_db()
    yield
    reset_settings()


@pytest.fixture
def data_dir():
    return _tmp
