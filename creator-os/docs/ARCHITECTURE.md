# Architecture

## Overview

```
 React dashboard (13 pages)  ──HTTPS + owner token──►  FastAPI (api/main.py)
                                                          │
                          run queue (runs table) ◄────────┤──► APScheduler (off by default)
                                   │
                           Worker thread (one run at a time; rendering is CPU-bound)
                                   │
                    LangGraph StateGraph  "CEO Orchestrator"  (orchestrator/graph.py)
                    SQLite checkpoint after every step  ·  pause/cancel gate before every step
                                   │
 discover_topic → research → fact_check → write_script → storyboard → quality_gate ─┬─► voice → keyframes
      → render_scenes → edit_video → shorts → thumbnails → seo → register_videos      └─► (retry script once, LLM only)
      → video_qa → compliance → await_approval (interrupt) ─► publish (YouTube Data API)
                                                       └────► END (rejected)
```

Every step is an **Agent** (`agents/base.py`) with: a responsibility, a system
prompt, Pydantic input and output schemas, a permission set, a retry policy with
exponential backoff, a timeout, an `agent_runs` row per attempt (input, output,
error, provider calls, duration), and key/value memory. `NonRetryable`, budget and
permission errors stop immediately; everything else is retried.

## The 22 agents

| Spec agent | Module / class | Status |
|---|---|---|
| CEO Orchestrator | orchestrator/graph.py | active |
| Topic Discovery | content.TopicDiscoveryAgent | active |
| Research | content.ResearchAgent | active (seed packs; live web research for any topic with Claude Code, Codex, the chat assistant or Gemini) |
| Fact Checking | content.FactCheckingAgent | active (citation audit offline; web-search re-check with any search-capable provider; dead source links dropped) |
| Scriptwriting | content.ScriptwritingAgent | active (LLM, or composes from verified narration offline) |
| Storyboard | content.StoryboardAgent | active |
| Content Quality | content.ContentQualityAgent + distribution.VideoQAAgent | active |
| Image Generation | production.ImageGenerationAgent | active (procedural key frames) |
| Video Generation | production.VideoGenerationAgent | active (motion-graphics renderer) |
| Voice Generation | production.VoiceGenerationAgent | active (Kokoro-82M, espeak-ng fallback) |
| Video Editing | production.VideoEditingAgent | active |
| Shorts Generation | production.ShortsGenerationAgent | active |
| Thumbnail Generation | production.ThumbnailGenerationAgent | active |
| SEO | distribution.SEOAgent | active |
| Compliance | distribution.ComplianceAgent | active |
| YouTube Publishing | distribution.YouTubePublishingAgent | partial: mock-tested, not yet live |
| Analytics | distribution.AnalyticsAgent | partial: needs uploads |
| Growth Optimization | distribution.GrowthOptimizationAgent | partial: rules only |
| Niche Discovery | – | planned |
| Market Research | – | planned |
| Competitor Intelligence | – | planned |
| Content Strategy | – | planned |

## Providers (fallback chains, `providers/`)

- **LLM**: Claude Code CLI and Codex CLI signed in with the owner's own plan (`providers/cli_llm.py`) → the chat
  assistant over MCP (`providers/assistant.py`, `llm_tasks` table) → Gemini (REST, JSON mode, Google Search grounding)
  → OpenRouter → Bedrock (Converse) → offline composer. Calls that need web search (research, fact-checking) skip
  providers that can't search. See SUBSCRIPTION_LLM.md.
- **MCP server** (`mcp_server.py`): 15 tools and a `make_video` prompt for Claude Desktop, Claude Code and Codex.
  It is a client of the HTTP API with the owner token (with retries while the server restarts); it has no approve or
  upload tool. A run can prefer one provider (`llm_provider`, stored as the run's `llm_chain`) with the rest as fallback.
- **Voice**: Kokoro-82M ONNX on CPU (Apache-2.0) → espeak-ng.
- **Images/video**: original procedural motion graphics (PIL + ffmpeg): title, chapter, big stat, timeline, compare, flow, bars, quote, dot map, wave, orbit scenes. No stock or third-party footage.
- **AI video (optional, opt-in per run)**: `providers/video_gen.py` is the only file that knows about GPU providers
  (stand-in `mock`, `runpod_serverless`, `http_worker` with optional RunPod Pod start/stop). The `ai_clips` step
  (`agents/ai_video.py`) sits between keyframes and scene rendering, keeps every job in a manifest, waits in
  `awaiting_gpu` without holding the worker, and falls back to motion graphics per clip. The renderer draws the
  clip as the scene background with captions (and the data graphics for data scenes) on top. See AI_VIDEO.md.
- **Music**: procedural score generated per video (original work).

Every asset gets a licence record (`assets.license`) that Compliance checks.

## Media pipeline

Narration is synthesised per sentence, so caption timings are exact. Scenes render
in parallel processes (`render_workers`), are concatenated losslessly, then mixed
with music (sidechain ducking) and normalised to −14 LUFS (target true peak −1.5 dBTP; QA rejects anything above −0.5).
Shorts are vertical 1080×1920 with word-by-word captions in a safe area below the
visuals, and are written to stand alone. QA checks resolution, frame rate, duration,
loudness, peak, dead air and caption sync on the rendered files.

## Data

SQLAlchemy models (`db.py`), SQLite by default, PostgreSQL by URL:
channels, niches, competitors, runs, topics, research_sources, scripts, assets,
videos, publications, agent_runs, cost_entries, compliance_reports,
analytics_snapshots, llm_tasks (requests waiting for the chat assistant), secrets (encrypted), settings. Media goes to the local data
directory or S3 (`storage.py`).

## Reliability

- Checkpoint after every step; a crashed or paused run resumes where it stopped.
- On restart, runs that were `running` are re-queued and resume from the checkpoint.
- Uploads are idempotent: a `publications` row with key `upload:<video_id>` is
  written before the upload; a retry of an uploaded video returns the existing
  YouTube id; a retry of an interrupted upload first looks for the video on the
  channel and stops rather than risk a duplicate if it can't check.
- Resumable uploads retry 5xx and network errors with backoff.
