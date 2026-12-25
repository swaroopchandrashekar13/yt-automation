# AI Creator OS

A multi-agent system that researches, writes, produces and (after your approval)
uploads YouTube videos and Shorts. Python + LangGraph + FastAPI, React dashboard,
official YouTube Data API only.

**Status: first milestone prototype.** The pipeline goes from topic to a finished
long-form video, two Shorts, thumbnails and metadata, checked by QA and
compliance, and then stops for your approval. Upload code is written against the
official API and tested with Google's HTTP mocks; it has not yet run against a
real channel. See `docs/DEVLOG.md` for exactly what has and hasn't been verified.

## Quick start (your own machine)

```bash
# 1. system tools
#    macOS: brew install ffmpeg espeak-ng      Debian/Ubuntu: sudo apt install ffmpeg espeak-ng
# 2. backend
cd backend && python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
../scripts/download_models.sh            # Kokoro voice model (Apache-2.0), ~340 MB
cp ../.env.example .env                  # then fill in OWNER_TOKEN and ENCRYPTION_KEY (see the file)
# 3. dashboard
cd ../dashboard && npm ci && npm run build
# 4. run
cd ../backend && uvicorn creator_os.api.main:app --port 8000
# open http://localhost:8000, enter your owner token in Settings
```

Or with Docker: `docker compose up --build` (see docs/SETUP.md).

## With the studio (yt-automation)

On Windows, the two services share one production checkout and one Python environment.
Follow the parent folder?s `WINDOWS.md`. Creator OS
researches and fact-checks; the studio renders in each channel's style and uploads
as Private. `python -m creator_os.cli export-story <run id | run folder | pack.json>
--channel the-unseen-years` writes a studio `story.yaml` (only verified, sourced
facts; dropped claims are listed at the top). The studio's production queue does this by itself: it starts
script-only runs over the API, each with its channel's own script brief (see docs/OPERATIONS.md). The studio
uploads its three channels as **private** only, and the studio's code blocks Fatal Flaws (@fatalflawsdocs).
Fatal Flaws itself is made and uploaded here, in Creator OS, with its own approval step and publishing settings
(`CREATOR_OS_PRIVATE_ONLY` and `CREATOR_OS_BLOCKED_HANDLES` are off unless you set them). A studio script run can
never be for Fatal Flaws, and it stops at the script, so Creator OS never uploads a studio channel's video.

Command line: `python -m creator_os.cli run`, `status`, `approve <run_id>`, `reject <run_id>`, `agents`, `upload-sample <folder>` (see docs/OPERATIONS.md).

**Your Claude or ChatGPT plan, no API key:** the pipeline's LLM steps run through Claude Code (`claude -p`) or the
Codex CLI signed in with your own account, and an MCP server (`python -m creator_os.mcp_server`) lets Claude Desktop,
Claude Code or Codex drive the whole pipeline from a chat: research, scripts, titles and status. Check your setup with
`python -m creator_os.cli llm-check --web`. See [docs/SUBSCRIPTION_LLM.md](docs/SUBSCRIPTION_LLM.md).

## Docs

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): agents, workflow, data model
- [docs/SETUP.md](docs/SETUP.md): Google Cloud / YouTube OAuth, Gemini key, deployment
- [docs/SUBSCRIPTION_LLM.md](docs/SUBSCRIPTION_LLM.md): Claude / ChatGPT plan via Claude Code, Codex and MCP
- [docs/SECURITY.md](docs/SECURITY.md): secrets, auth, what the system will never do
- [docs/COSTS.md](docs/COSTS.md): free-first providers, budgets, auto-pause
- [docs/AI_VIDEO.md](docs/AI_VIDEO.md): optional AI video clips on a rented GPU (off by default; `python -m creator_os.cli gpu-setup --profile budget` sets up the cheapest option, an hourly RunPod GPU rented per run, in one command)
- [docs/OPERATIONS.md](docs/OPERATIONS.md): running, approving, recovering, scheduling
- [docs/DEVLOG.md](docs/DEVLOG.md): what was built, tested and found

## Tests

```bash
cd backend && pytest            # 173 tests, ~4.5 minutes (includes three small end-to-end renders)
```
