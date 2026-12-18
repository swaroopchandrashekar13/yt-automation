---
name: growth-check
description: Check which growth tools this Claude Code session can reach (vidIQ, TubeAlfred, the YouTube Analytics and Social Media skills, Creator OS skills) without spending credits. Use when setting up a new computer or when a growth skill is missing.
disable-model-invocation: true
---

# Which growth tools can this session use?

Don't call any vidIQ or TubeAlfred tool except as said below. Report, in a short list:

1. **Plugins:** whether skills named `social-media-skills:*`, `youtube-analytics-skills:*` and
   `tubealfred-youtube:*` are available in this session.
2. **Connectors and servers:** whether tools whose names start with `mcp__claude_ai_vidIQ__`
   (or `mcp__vidiq__`) and `mcp__plugin_tubealfred-youtube_tubealfred__` (or `mcp__claude_ai_TubeAlfred__`)
   are listed. Listing tools costs nothing.
3. **Creator OS skills:** whether `growth-topic`, `growth-angle` and `growth-script` are available.
   If not, the user can run `/add-dir ../ai-creator-os` and pick "Yes, and remember this directory".
4. **Credits:** offer to check the vidIQ balance with `vidiq_balance` (free, but it asks for
   permission). Call it only if the user says yes.

For each missing piece, give the one fix from `GROWTH_TOOLS.md` (section "Set up on a new computer").
