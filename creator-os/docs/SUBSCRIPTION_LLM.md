# Run AI Creator OS on your Claude or ChatGPT plan (no API key)

Every language-model step in the pipeline (live research, fact-checking, the
script, YouTube titles and tags) can run on the Claude or ChatGPT account you are
already signed in to, instead of an API key. There are two routes, and you can
use both at once.

| Route | What does the thinking | Good for |
|---|---|---|
| **A. CLI providers** (`claude_code`, `codex`) | The official Claude Code CLI or OpenAI Codex CLI on this computer, signed in with your plan. The pipeline starts them in headless mode for each step. | Hands-off runs from the dashboard, the CLI or the scheduler. |
| **B. MCP tools** (`assistant`) | The chat you have open: Claude Desktop, Claude Code in VS Code or a terminal, or Codex (CLI or VS Code extension) signed in with ChatGPT. It calls the AI Creator OS tools, writes the script and answers the pipeline's other LLM requests. | Making a video conversationally, steering the script, topics that need research. |

Both use only the vendors' supported ways of using a signed-in account from your
own machine. Nothing in this project reads browser cookies, scrapes claude.ai or
chatgpt.com, automates their websites, or copies login tokens: each app keeps its
own sign-in. Usage counts against your plan's limits (Claude Pro/Max, ChatGPT
Plus/Pro/Business). The plans are for your own use, so keep this to your own
channel on your own computer rather than offering it to other people as a service.

Uploading is unchanged: nothing is uploaded until you approve the videos in the
dashboard, and none of the MCP tools can approve or upload.

---

## Route A: Claude Code / Codex CLI as the pipeline's LLM

### 1. Install and sign in (once)

**Claude Code** (Claude Pro or Max plan)

```bash
# macOS / Linux / WSL
curl -fsSL https://claude.ai/install.sh | bash
# Windows PowerShell
irm https://claude.ai/install.ps1 | iex
# or, with Node 18+: npm install -g @anthropic-ai/claude-code

claude            # opens Claude Code; type /login and choose your Claude account (not "API key")
claude update     # keep it current; AI Creator OS uses --tools and --no-session-persistence
```

**OpenAI Codex CLI** (ChatGPT Plus, Pro, Business, Edu or Enterprise)

```bash
npm install -g @openai/codex@latest
codex login       # choose "Sign in with ChatGPT"
codex login status
```

### 2. Configure (backend/.env)

The default chain already tries them first, and skips any that isn't installed:

```ini
CREATOR_OS_LLM_CHAIN=claude_code,codex,assistant,gemini,openrouter,bedrock,offline
# Optional: pick models (blank = the CLI's own default)
CREATOR_OS_CLAUDE_CODE_MODEL_FAST=sonnet
CREATOR_OS_CLAUDE_CODE_MODEL_SMART=opus
CREATOR_OS_CODEX_MODEL_FAST=
CREATOR_OS_CODEX_MODEL_SMART=
# If the CLI isn't on the server's PATH, give the full path, e.g. C:\Users\you\.local\bin\claude.exe
CREATOR_OS_CLAUDE_CODE_COMMAND=claude
CREATOR_OS_CODEX_COMMAND=codex
```

Leave `CREATOR_OS_SUBSCRIPTION_ONLY=true`. It removes `ANTHROPIC_API_KEY`,
`ANTHROPIC_AUTH_TOKEN`, `OPENAI_API_KEY` and `CODEX_API_KEY` from the CLI's
environment, so a key lying around in your shell can't quietly switch the CLI to
API billing. If you set it to `false`, CLI calls are treated as paid calls and the
cost guard (`CREATOR_OS_ALLOW_PAID_CALLS` and budgets) applies.

### 3. Check

```bash
cd backend && . .venv/bin/activate      # Windows: .venv\Scripts\activate
python -m creator_os.cli llm-check --web
```

You should see `claude_code  OK` (and `OK (web search)`). If it says *not signed
in*, run `claude` and `/login` again. In the dashboard, **Settings → AI writing and
research** shows the same table with a **Test** button per provider.

### What each call is allowed to do

Every call runs in a new empty temporary folder, never in your repo, with:

- Claude Code: `claude -p --output-format json --strict-mcp-config --no-session-persistence --tools ""`
  (no file, shell or MCP tools). Research and fact-checking get only
  `--tools WebSearch,WebFetch`.
- Codex: `codex exec --sandbox read-only --ephemeral --ignore-user-config --skip-git-repo-check --json`,
  with `codex --search exec ...` for research and fact-checking.

`--strict-mcp-config` and `--ignore-user-config` also mean the headless CLI never
loads the AI Creator OS MCP server itself, so it can't loop back into the pipeline.

---

## Route B: drive it from a chat over MCP

The AI Creator OS server must be running (`uvicorn creator_os.api.main:app --port 8000`).
The MCP server is a small process the chat app starts; it talks to that server
with the owner token from `backend/.env`.

In the snippets below, replace `REPO` with the absolute path of your clone, for
example `C:\\Users\\you\\code\\ai-creator-os` (JSON needs doubled backslashes on
Windows) or `/Users/you/code/ai-creator-os`. The Python is the backend venv:
`REPO\\backend\\.venv\\Scripts\\python.exe` on Windows,
`REPO/backend/.venv/bin/python` on macOS/Linux.

### Claude Desktop

**Settings → Developer → Edit Config** (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "ai-creator-os": {
      "command": "C:\\Users\\you\\code\\ai-creator-os\\backend\\.venv\\Scripts\\python.exe",
      "args": ["-m", "creator_os.mcp_server"],
      "env": {
        "PYTHONPATH": "C:\\Users\\you\\code\\ai-creator-os\\backend",
        "PYTHONUTF8": "1",
        "CREATOR_OS_MCP_CLIENT": "claude-desktop"
      }
    }
  }
}
```

Quit Claude Desktop completely (tray / menu bar too) and start it again. Turn on
web search in the chat if you want Claude to research new topics.

### Claude Code (VS Code extension or terminal)

macOS / Linux:

```bash
claude mcp add ai-creator-os --scope user \
  -e PYTHONPATH=/Users/you/code/ai-creator-os/backend -e PYTHONUTF8=1 -e CREATOR_OS_MCP_CLIENT=claude-code \
  -- /Users/you/code/ai-creator-os/backend/.venv/bin/python -m creator_os.mcp_server
```

Windows (PowerShell):

```powershell
claude mcp add ai-creator-os --scope user `
  -e PYTHONPATH=C:\Users\you\code\ai-creator-os\backend -e PYTHONUTF8=1 -e CREATOR_OS_MCP_CLIENT=claude-code `
  -- C:\Users\you\code\ai-creator-os\backend\.venv\Scripts\python.exe -m creator_os.mcp_server
```

Check with `claude mcp list`, or `/mcp` inside Claude Code.

### Codex CLI or the Codex VS Code extension (ChatGPT sign-in)

Add to `~/.codex/config.toml` (Windows: `%USERPROFILE%\.codex\config.toml`):

```toml
[mcp_servers.ai-creator-os]
command = "C:\\Users\\you\\code\\ai-creator-os\\backend\\.venv\\Scripts\\python.exe"
args = ["-m", "creator_os.mcp_server"]
env = { PYTHONPATH = "C:\\Users\\you\\code\\ai-creator-os\\backend", PYTHONUTF8 = "1", CREATOR_OS_MCP_CLIENT = "codex" }
tool_timeout_sec = 120
```

or `codex mcp add ai-creator-os --env PYTHONPATH=... --env PYTHONUTF8=1 -- <python> -m creator_os.mcp_server`.
Start Codex with `codex --search` so it can research topics on the web.

### ChatGPT desktop or web app

ChatGPT's own app only connects to MCP servers on a public HTTPS address
(developer-mode connectors), not to a local program. This project deliberately
doesn't open your server to the internet, so use the **Codex** setup above: it is
signed in with the same ChatGPT account and uses the same plan.

### Using it

Ask, for example:

> Use AI Creator OS to make a video about the Great Molasses Flood of 1919.

or use the **make_video** prompt (Claude Desktop: the + menu; Claude Code: `/mcp__ai-creator-os__make_video`).

What happens:

1. `get_system_status` and `start_video(topic_title=...)`. A curated topic
   (`list_topics`) starts from its verified research pack; any other topic is
   researched live.
2. Pipeline steps that need a language model and find the chat connected hand it
   an **LLM task**: research with web search, a fact-check verdict per claim,
   titles and tags. The chat reads it with `get_pending_llm_tasks`, does it and
   answers with `answer_llm_task` (or `decline_llm_task`, and the pipeline falls back).
3. The chat writes the script from the verified facts (`get_script_brief`,
   `submit_script`); the quality review can send it back with feedback.
4. Voice, rendering, Shorts, thumbnails, QA and compliance run locally. The chat
   follows with `get_run_status(wait_seconds=45)` and finally shows you
   `get_video_package`. You approve and upload in the dashboard.

Tools: `get_system_status`, `list_topics`, `start_video`, `get_script_brief`,
`submit_script`, `get_pending_llm_tasks`, `answer_llm_task`, `decline_llm_task`,
`get_run_status`, `list_runs`, `get_video_package`, `pause_run`, `resume_run`,
`cancel_run`, `test_llm_provider`. Prompt: `make_video`.

How the tools adapt to what is set up:

| | |
|---|---|
| `get_system_status` | Says which provider would write and which would search the web, the fallback order, and what to fix. If the server is down it says how to start it instead of failing. |
| `start_video(llm_provider=...)` | Tries that provider first for this run only (kept across resumes); the rest of `CREATOR_OS_LLM_CHAIN` stays as fallback. Warns when the provider isn't usable now, or when a new topic has no web-search provider. `shorts` (1-5) and `wait_seconds` (0-45) are optional. |
| `test_llm_provider` | One-word test call to check a sign-in. Without a name it tests the plan-billed providers only; API-key providers are tested only when named or with `include_paid=true`. |
| `get_run_status`, `get_script_brief`, `get_video_package` | `run_id` is optional: the latest run (waiting for a script, or finished) is used. |
| `list_topics`, `list_runs` | Filters: `include_produced`, `category`, `limit`; `status`, `limit`. |
| `submit_script`, `answer_llm_task` | Take an object or a JSON string (a ```json block is fine). |
| All tools | Retry for a few seconds while the server restarts. Reads also retry timeouts and 502/503/504; writes are never sent twice. A 404 points to `list_runs`. |

When is the chat used for a step? Providers are tried in `CREATOR_OS_LLM_CHAIN`
order. With the default order, an installed Claude Code or Codex CLI handles the
steps and the chat writes the script. To have the chat do everything, put
`assistant` first:

```ini
CREATOR_OS_LLM_CHAIN=assistant,claude_code,codex,offline
CREATOR_OS_ASSISTANT_TIMEOUT_S=600    # how long a step waits for the chat before falling back
CREATOR_OS_ASSISTANT_PRESENCE_S=300   # the chat counts as connected if it called in this recently
```

A chat that stops answering lets its task expire after the timeout; the step then
falls back to the next provider and the chat is treated as disconnected until it
calls a tool again, so a closed window never stalls a run for long. Scheduled runs
have no chat open, so they use the CLI providers, Gemini or the offline composer.

---

## Research and source checks

Topics without a curated pack are researched by the first provider that can search
the web (`claude_code`, `codex`, `assistant` or `gemini`). Providers that can't
search (OpenRouter, Bedrock) are never used for research or fact-checking, so
claims are never "checked" from model memory.

Gemini returns grounding metadata. The others don't, so with
`CREATOR_OS_VERIFY_SOURCE_URLS=true` (default) the server opens every cited URL;
a source that returns 404/410 or whose host doesn't exist is dropped, and a claim
left with no working source is rejected by the fact-checker. The check proves a
page exists, not that it says what the claim says; the fact-check verdict and
your own review of the sources on the Compliance page cover that.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `claude_code is not signed in` | Run `claude`, type `/login`, choose your Claude account. |
| `codex is not signed in` | `codex login` → Sign in with ChatGPT. |
| `this CLI version doesn't support a flag` | `claude update`, or `npm install -g @openai/codex@latest`. |
| `claude_code ... not set up` but it works in your terminal | The server can't find it on its PATH: set `CREATOR_OS_CLAUDE_CODE_COMMAND` to the full path (`where claude` / `which claude`). |
| Steps hit plan limits | Claude Code and Codex share your plan's usage window with your other chats. Wait for it to reset, or let the chain fall back to Gemini/offline. |
| The chat never gets tasks | `assistant` must be in `CREATOR_OS_LLM_CHAIN`, and the chat must have called a tool in the last `ASSISTANT_PRESENCE_S` seconds. Ask it to call `get_system_status`. |
| MCP tool says the server isn't reachable | Start `uvicorn creator_os.api.main:app --port 8000` in `backend/`, and check `CREATOR_OS_MCP_API_URL`. |
