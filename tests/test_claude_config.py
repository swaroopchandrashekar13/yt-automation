"""The Claude Code project config: growth tools ask first, write tools are blocked, skills are valid."""
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
SKILLS = ("growth-package", "growth-review", "growth-check")


def test_every_vidiq_and_tubealfred_call_asks_first():
    ask = SETTINGS["permissions"]["ask"]
    for prefix in ("mcp__claude_ai_vidIQ__*", "mcp__vidiq__*",
                   "mcp__plugin_tubealfred-youtube_tubealfred__*", "mcp__claude_ai_TubeAlfred__*"):
        assert prefix in ask
    assert "allow" not in SETTINGS["permissions"]


def test_vidiq_tools_that_change_youtube_are_denied():
    deny = set(SETTINGS["permissions"]["deny"])
    for server in ("claude_ai_vidIQ", "vidiq"):
        for tool in ("vidiq_update_video", "vidiq_update_video_thumbnail", "vidiq_video_upload",
                     "vidiq_reply_to_comment", "vidiq_youtube_comment_remove", "vidiq_social_post_publish"):
            assert f"mcp__{server}__{tool}" in deny


def test_no_mcp_servers_or_secrets_committed():
    assert not (ROOT / ".mcp.json").exists()
    text = (ROOT / ".claude" / "settings.json").read_text(encoding="utf-8").lower()
    for word in ("token", "apikey", "api_key", "secret", "password"):
        assert word not in text


def test_skills_have_valid_frontmatter():
    for name in SKILLS:
        text = (ROOT / ".claude" / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
        assert text.startswith("---\n")
        meta = yaml.safe_load(text.split("---\n")[1])
        assert meta["name"] == name
        assert 20 < len(meta["description"]) <= 1024
