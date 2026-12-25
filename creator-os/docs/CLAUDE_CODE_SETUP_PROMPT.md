# Prompt: set up this branch with Claude Code in VS Code

Open the `ai-creator-os` folder in VS Code, open Claude Code, and paste this:

```text
Set up the feature/subscription-llm-mcp branch of this repo on my machine so AI Creator OS runs its LLM steps on my
own signed-in Claude (and, if installed, ChatGPT/Codex) account instead of API keys. Read docs/SUBSCRIPTION_LLM.md first
and follow it. Work step by step and tell me what you did after each step.

1. git fetch origin, then check out feature/subscription-llm-mcp. If I have uncommitted changes, stop and ask me first.
2. In backend/, create the venv if it doesn't exist (python -m venv .venv), activate it, and run
   pip install -r requirements.txt. Then run pytest and report the result.
3. If backend/.env doesn't exist, copy .env.example to backend/.env and tell me which values I must fill in myself
   (OWNER_TOKEN, ENCRYPTION_KEY). If it exists, don't print it or show any secret from it; only add the new settings from
   .env.example that are missing (CLAUDE_CODE_*, CODEX_*, CLI_TIMEOUT_S, SUBSCRIPTION_ONLY, ASSISTANT_*,
   VERIFY_SOURCE_URLS) and set CREATOR_OS_LLM_CHAIN=claude_code,codex,assistant,gemini,openrouter,bedrock,offline.
4. Check which CLIs I have: `claude --version` and `codex --version`. Don't install anything without asking me.
   If `claude` isn't on PATH for the backend, set CREATOR_OS_CLAUDE_CODE_COMMAND in backend/.env to its full path.
5. Run: python -m creator_os.cli llm-check --web  (from backend/ with the venv active) and show me the output.
   If a CLI says it isn't signed in, tell me the exact command to sign in (I'll do that myself).
6. Register the AI Creator OS MCP server with Claude Code at user scope, using the absolute paths of THIS clone and the
   venv's Python (see the Claude Code section of docs/SUBSCRIPTION_LLM.md; Windows uses .venv\Scripts\python.exe).
   Show me the command before you run it. Then run `claude mcp list` and confirm ai-creator-os is connected.
7. If dashboard/dist doesn't exist, run npm ci and npm run build in dashboard/.
8. Tell me how to start the server (uvicorn creator_os.api.main:app --port 8000 from backend/) and give me one example
   request to try in a new Claude Code chat, like "Use AI Creator OS to make a video about the Tacoma Narrows Bridge".

Rules: never upload, approve or publish anything; that stays in the dashboard. Don't commit or push. Don't put any
token, key or password in a commit, a file outside backend/.env, or your replies.
```

Afterwards, in a new Claude Code chat (or Claude Desktop / Codex once configured), try:

> Use AI Creator OS to make a video about the Great Molasses Flood of 1919.
