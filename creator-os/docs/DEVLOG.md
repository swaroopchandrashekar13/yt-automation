# Development log

## 2026-12-20: the engineer's cut and three-part Shorts series (growth strategy v2, Fatal Flaws)

Fatal Flaws' Shorts brought about 99% of its ~6,500 views but almost no subscribers, and its 4-minute videos can't earn
watch hours. Strategy v2 moves the channel to two 12-20 minute episodes a week, each cut into a three-part cliffhanger Shorts
series, from 28 Dec 2026. See docs/ENGINEERS_CUT.md.

- `episode.py`: the format, its six parts, the series rules, the release plan. `CREATOR_OS_EPISODE_FORMAT` (default
  `engineers_cut`) is fixed on each run when it is created; studio runs (yt-automation) keep their own format.
- Script: a six-part prompt (1,800-3,000 words) and a `series` of three Shorts; the app adds the sources part itself.
  Quality: length, parts in order, a figure in the first 75 words, numbers in the mechanism, the viewer's question, and a
  series that chains. Research asks for 40+ facts. Chat-written scripts get the same brief and checks.
- Shorts: Part 2 and 3 open with "PART n OF 3" and the recap; every part ends on its question, then "Part n tomorrow" or
  "The full story is linked below"; 36 s at most; a missing part stops the run rather than break the chain.
- Packaging: part titles "Story, Part n/3: Question?", the series hashtag first, the order of the series as the comment to
  pin, and `release_plan.md` in the run folder with the Related video links to set by hand, day by day.
- QA: a rendered engineer's cut under 10 minutes fails.
- `seed/knowledge/vajont-dam.json`: the first episode (Vajont), 43 facts, used by `tests/test_engineers_cut.py` end to end.

## 2026-12-17: a plan's usage limit pauses a run instead of failing it

Two runs failed at research with "You've hit your 5-hour limit · resets 12:30pm (Asia/Kolkata)" and needed a manual
restart. `usage_limit.py` recognises the message and reads the reset time (with its time zone); the orchestrator pauses
the run with `_resume_after` (reset + 5 minutes, or an hour when no time is named), and the idle worker puts it back in the
queue after that, so it carries on from the step it was on.

## 2026-12-17: titles for strangers, and series playlists

- Long titles: 35-60 characters in one of two forms, "<name> <year>: <hook>" or one specific question that names the
  subject (the form of the niche's breakout videos from small channels). The " | Fatal Flaws" ending is off by default
  (CREATOR_OS_SEO_BRAND_SUFFIX): the channel name shows under every title, and the ending pushed the subject past where
  search (about 60 characters) and phones (about 40) cut titles. The yt-package linter scored the old titles 44/100.
- youtube/playlists.py: every public full video goes into its series playlist (Space Disasters, Dam Failures, Bridge
  Collapses, Aviation Disasters, Building Collapses, Deadly Machines and Software, Engineering Investigations), made on the
  channel when first needed. Ids and added videos are kept in settings, so nothing is added twice. Best effort after the
  uploads. The 20 public full videos were backfilled.

## 2026-12-17: animated openings (HyperFrames) and Shorts that hold viewers

The channel's own analytics: Shorts bring ~90% of views but are watched for 14 of ~50 seconds (30%); long videos get
almost none. A scan of the niche's breakouts from the last 120 days (YouTube data) showed small channels winning with one
striking question, Shorts that open on the action, and long videos of 10 to 19 minutes.

### Built
- `agents/opening.py`: the first narrated scene (the hook) is animated with HyperFrames
  (heygen-com/hyperframes, Apache-2.0, pinned with CREATOR_OS_HYPERFRAMES_VERSION). The model writes one composition timed
  to the recorded sentences from the verified facts; HyperFrames' check and the app's own (known numbers only, no media,
  no website names) feed fixes back up to three times; the CLI renders it locally and it replaces that scene. Usage
  reports to HeyGen are off. Any failure keeps the scene's motion graphics. CREATOR_OS_OPENING=off turns it off.
- Shorts: a question as the title, a hook of at most 14 words that starts in the striking moment, 1-3 short lines,
  20-35 seconds, a payoff that loops back. The first frame shows the drawing mid-action under the question, not a fade
  from black.
- Shorts link their full video: the link goes in the description (the full video is uploaded first) and in a comment from
  the channel after the uploads. The API can't pin comments.
- Sound: effects synthesised from noise and sine waves (impact, whoosh, rumble, crack, tick), timed from each scene's own
  events, at most five a scene; Shorts get a beat that builds to a hit on the payoff and an impact on the first frame.
  All original, so nothing for Content ID to claim. Trending songs were ruled out for that reason.
- Every mix ends in a limiter: the drum hit and an impact together pushed a Short over QA's -0.5 dBFS true peak.
- First full run (The Vajont Dam Disaster) passed with the opening, the new Shorts, sound and thumbnail, and was uploaded.

### Fixed
- The opening's output path was relative, so the CLI wrote it inside its project folder.

## 2026-12-16: a visual director that draws the subject

Researched topics came out as text cards: their facts carry no visual, so rules read one from the narration. Frames
of three finished videos showed almost no pictures, sentences cut at 60 to 120 characters, and a timeline that put
February 2003 before October 2002.

### Built
- `media/diagram.py`: a new `diagram` scene. A list of elements on a 1600x900 canvas (shapes in textured materials,
  water that rises, growing cracks, flowing particles, bursts, building fronts whose cells fall, people for scale,
  labels that never cover each other), each with its own entry, movement and exit. Wide, tall and thumbnail views.
- `agents/director.py`: the language model plans every beat, then draws 3 to 5 sets, three at a time. Beats on one set
  share the drawing, so the viewer watches something happen to it. No extra cost on a Claude or ChatGPT plan.
- Nothing it returns is trusted: specs must render, numbers must be in the script or facts, text must be complete.
  Beats it can't serve fall back to the rules in `visuals.py`.
- Shorts and thumbnails reuse the drawings.

### Fixed
- Dates without a year are placed only when the script makes the year clear; whole sentences on title cards.
- Shorts cut facts at 120 characters and spoke a beat twice when two of its facts were used.
- The narration may not name Wikipedia or a website (script prompt, chat-script check and quality gate).
- Rejecting a video marked its topic as produced for good. It now frees the topic, and the run ends as cancelled.

### Limits
- Drawings are simplified and not to scale, and a model can place a part wrongly: watch each video before approving.

## 2026-12-16: dashboard usability

- Runs, uploads and compliance reports show video titles instead of ids (`title` on runs; `title`, `kind`, `run_id`
  and `updated_at` on publications, newest first).
- Home leads with what needs the owner: a review banner, then runs in progress with a progress bar and plain step names.
- Navigation is grouped, shows how many videos wait for review, and works on a phone. Links meet contrast.
- Videos and Shorts have search, an "on YouTube" filter and paging; a player loads only when it is near the screen.
- Cancel asks first, "Make video" can't be sent twice, and messages replace the browser's alert boxes.
- The review form starts on "public" when CREATOR_OS_PUBLIC_PUBLISHING_ENABLED is true (else unlisted); the
  confirmation names the visibility.

## 2026-12-14: budget AI video on an hourly 24 GB GPU (branch feature/gpu-setup)

The serverless profiles cost about $5 to $9 a video; the owner expected ₹23 to ₹48 an hour.

### Built
- `budget` profile, now the default: LTX-Video 2B on an RTX 4090 from RunPod's Community Cloud ($0.34/h on
  2026-12-14; RTX 3090, A5000 and L4 as fallbacks). `budget_wan` runs Wan 2.2 5B on the same card with CPU offload.
- The app rents a fresh pod (no volume) when a run reaches its AI step and deletes it as soon as no run has clips
  on it, then after the idle window as a backstop. Billed from creation at the price RunPod quotes.
- The worker answers 503 on /health until its model is loaded, and deletes its own pod after an idle time or a
  maximum uptime (best effort: whether a pod's own key may delete it isn't documented).
- A clip limit per video: `max_clips` on a profile (15 for budget), `CREATOR_OS_VIDEO_GEN_MAX_AI_CLIPS`, and per run
  in the dashboard, API (`max_ai_clips`), CLI (`--max-ai-clips`) and MCP. Key scenes are picked first, as with the budget.
- `gpu-setup --profile budget`: rents one pod, makes the test clip, always deletes the pod, writes the measured time,
  the real hourly price and a new worker token; costs shown in dollars and rupees. Sets budget as the default profile
  when the old default has nothing to run on. `gpu-status` lists rented pods; `gpu-teardown --profile budget` deletes them.
- Estimates include the machine's start time (~15 min, billed).

### Estimates (not measured)
- About $0.17 (₹16) and 30 minutes for a 6-minute video with 15 AI clips on `budget`; about $0.34 (₹32) on `budget_wan`.
  LTX-Video 2B has no reliable published 4090 timing, so 60 s a clip is a planning figure.

### Not verified
- Nothing was rented or run on a real GPU; RunPod's REST API and the worker are faked in the tests.

## 2026-12-14: one-command GPU setup for AI video (branch feature/gpu-setup)

### Built
- Model and GPU picked together from a fresh look at open video models: Wan 2.2 TI2V-5B (Apache-2.0) on a 48 GB card
  for `fast` and `standard` (one shared endpoint), Wan 2.2 T2V-A14B on an 80 GB card for `high`. LTX-2.5 left the
  defaults (licence conditions). Profiles now carry their GPU list, disk size and the tier's price.
- `creator-os gpu-setup`: reads the RunPod key from backend/.env or Settings, checks the GHCR image can be pulled,
  shows the plan and the 6-minute estimate, asks, creates or updates the RunPod template and scale-to-zero endpoint,
  sends a test clip through the pipeline's own provider code, records its cost, and writes the endpoint, price and
  measured time into backend/.env without touching other lines. `gpu-status` and `gpu-teardown` too.
- A profile can have its own endpoint and price, so `high` runs on its own 80 GB endpoint.
- `CREATOR_OS_DEFAULT_VISUALS` (motion_graphics | ai_video) for runs that don't choose, scheduled runs included; the
  dashboard's Visuals select starts on it; `cli run --visuals`; the MCP tool passes an explicit choice through.
- Worker: uses RunPod's model cache when present, preloads the model while a worker starts, shares weights between
  the text and image pipelines, re-encodes clips too big to return, reports load and generation time separately.
- `.github/workflows/gpu-worker.yml` builds gpu-worker/ into ghcr.io/<owner>/ai-creator-os-gpu-worker.
- Tests no longer pick up gpu-setup's lines from backend/.env.

### Not verified
- Nothing was run on a real GPU or a real RunPod account; RunPod's REST API is faked in the tests.

## 2026-12-14: varied visuals without research specs; fair duplicate check

### Fixed
- "Apollo 13's Oxygen Tank" failed the quality gate twice ("visual variety too low"): live research gives facts no
  visual spec, and the old fallback only knew big_stat, text_reveal and quote. `agents/visuals.py` now reads each
  beat for what it can show (quotes, comparisons, several amounts, dates and mission times on a timeline, cause and
  effect, lists, one number) and plans the storyboard so neighbouring scenes differ, there are at least 4 types and
  there is a thumbnail hero. `graphics.spec_problems` rejects specs that wouldn't render; the old Apollo script now
  plans 9 scene types.
- The "too similar to an earlier script" check counted drafts from runs that failed or were cancelled before
  anything was uploaded (for example the two rejected Apollo drafts), so a re-queued topic could be rejected by its
  own failed attempts. Those drafts no longer count; a run that uploaded and then failed still does.

### Verified here
- 144 fast tests and the slow end-to-end runs pass on Windows; the new duplicate-check test fails on the old code.

## 2026-12-14: packaging for views, from peer research (docs/GROWTH_STRATEGY.md)

### Built
- Research: 10 peer channels' public data (about 100 uploads each) and 11 topics' YouTube search results, pulled
  through the Data API, plus published studies. Findings and tables are in GROWTH_STRATEGY.md.
- SEO step: hook-first titles ("<specific hook>: The <event>", then " | <channel>" when it fits), a keyword-first
  description with chapters, sources, a series line and 3 hashtags, 10-15 tags, 2-4 word thumbnail text with the
  thumbnails re-drawn, Shorts hook titles. It looks up what already ranks for the topic (cached 14 days) and tells
  the model to be clearly different, and shows the peers' best titles as format examples.
- `creator_os/competition.py`, `creator-os topic-check` and `creator-os peer-research`; settings
  `CREATOR_OS_SEO_COMPETITOR_CHECK` and `CREATOR_OS_SEO_BRAND_SUFFIX`.
- `POST /api/runs/<id>/refresh-seo` re-packages a run waiting for approval.
- Scripts open with the consequence and the flaw the title promises (no greeting) and end with what changed afterwards.
- Thumbnails drop long captions from number visuals.
- Tests no longer pick up the owner's Claude Code / Codex model choices from backend/.env.

### Verified here
- 131 fast tests pass on Windows, plus the slow end-to-end runs. `peer-research` and `topic-check` ran against the
  real API. Hubble's metadata was re-packaged before upload.

## 2026-12-12: AI video spending fixes (branch feature/subscription-llm-mcp)

### Fixed
- Reaching the per-video cap, a monthly budget, a provider refusal or the time limit dropped clips already on the GPU:
  they were never collected, cancelled or recorded. Now only clips not yet sent fall back; jobs in flight are
  collected and charged, and finished clips are collected before the time limit cancels the rest.
- Spending counts what the provider bills: RunPod Serverless adds the wait before a clip ran (`delayTime`, which holds
  the cold start) and the endpoint's idle window to the run time; a pod the app starts is charged for its running time,
  start to stop; jobs the app cancels are charged for the time they ran. Details in AI_VIDEO.md.
- A budget too small for every clip ran out partway through: AI footage for the first scenes, motion graphics for the
  end of the video and every Short. Now the clips are picked before anything is sent: picture scenes first, then whole
  Shorts, then data scenes, each scene or Short whole, spread through the video. With paid calls off nothing is planned,
  so the GPU (or an hourly pod) is never contacted; before, a pod was started and then nothing was sent.
- A pod's own RunPod stop time was set only when the app started it, so a second run on a pod that was still on could
  be stopped partway through. Now the stop time is a lease (`VIDEO_GEN_POD_LEASE_MINUTES`, 30) moved forward with
  `PATCH /v2/pods/{id}` while the pod is used (each pass, and from the poller while a queued run has clips on it), and
  a pod started by hand gets one too. A pod the app loses track of stops within one lease.

### Verified here
- On Windows: 96 tests pass and 21 are skipped (the sign-in tests need Linux or macOS), plus the slow end-to-end AI
  run. The 12 new tests and the strengthened paid-calls test each fail on the code before these fixes.

### Not yet verified
- The counts against a real RunPod invoice, and the stop-time calls against a real RunPod pod (written from RunPod's
  API reference and pod lifecycle guide).

## 2026-12-12: optional AI video clips on rented GPUs (opt-in, branch feature/subscription-llm-mcp)

### Built
- `providers/video_gen.py`: the only GPU-aware module. Stand-in `mock` (ffmpeg test clips, $0), `runpod_serverless`
  (pay per second) and `http_worker` (an hourly machine running `gpu-worker/`, with optional RunPod Pod start/stop and
  RunPod's own stop time as a backstop). Quality profiles `fast` (LTX-2.5), `standard` (Wan 2.2 TI2V-5B, default) and
  `high` (Wan 2.2 A14B), overridable in `.env`.
- `ai_clips` step between keyframes and scene rendering, only for runs started with `visuals=ai_video`. Jobs are kept
  in a per-run manifest (never resubmitted or paid twice); the run waits in `awaiting_gpu` without holding the worker,
  and a poller re-queues it. Per-clip retries and timeouts, a whole-step time limit, a per-video cap, a monthly GPU
  budget and the global paid-call guard; every failure falls back to motion graphics for that clip.
- Renderer: AI clip as the scene background (conformed to exact frames), with captions, and the data graphics on top
  for data scenes. Shorts get vertical clips.
- Disclosure: description says the visuals include AI-generated footage; compliance blocks AI footage without it.
- API (`visuals`, `video_profile`, `video_start_from`, `/api/video-gen`, connection check, GPU keys as write-only
  secrets), MCP `start_video` options, dashboard (Command options and estimate, Settings card, approval summary).
- `gpu-worker/` (diffusers generator, RunPod handler, HTTP server, Dockerfile) and docs/AI_VIDEO.md.

### Verified here
- 109 tests pass (85 existing + 24 new), including one small end-to-end AI run on the stand-in GPU through QA,
  compliance and approval. The dashboard builds.

### Not yet verified
- The GPU worker on a real GPU and a real RunPod account (no account, no spending). GPU seconds per clip in the
  cost estimate are planning figures from model cards, not measurements.

## 2026-12-12: LLM steps on the owner's Claude or ChatGPT plan (branch feature/subscription-llm-mcp)

### Built
- **CLI providers** (`providers/cli_llm.py`): `claude_code` runs Claude Code headless (`claude -p --output-format json`)
  and `codex` runs `codex exec --json`, each signed in with the owner's own plan. Every call runs in an empty temp
  folder with no MCP servers and no file/shell tools; research and fact-checks get web search only. API-key variables
  are stripped from the CLI's environment (`CREATOR_OS_SUBSCRIPTION_ONLY`), so the CLIs can't silently bill an API key.
- **Chat-assistant provider** (`providers/assistant.py`, `llm_tasks` table, `/api/llm-tasks`): a pipeline step's LLM call
  is handed to the chat connected over MCP, which answers it on its own plan; unanswered tasks expire and the chain
  falls back. "Connected" comes from the MCP server's calls (`X-Creator-OS-Client` header, owner token still required).
- **MCP server** grown from 7 script tools to 15 tools plus a `make_video` prompt: system status with recommendations,
  any-topic runs, a per-run preferred provider with the rest of the chain as fallback, LLM tasks (get/answer/decline),
  pause/resume/cancel, a sign-in test, and a read-only video package. Optional run ids default to the latest run; API
  calls retry while the server restarts (reads only for timeouts, so a write is never sent twice). Still no approve or
  upload tool.
- Pausing or cancelling while a step waits for the chat now pauses the run instead of falling back to the next provider.
- **Any topic**: `start_video(topic_title=...)` / `POST /api/runs {"topic_title"}` creates an owner-requested topic that
  is researched live by the first web-search-capable provider. Sources without Gemini grounding metadata are probed;
  dead links (404/410, unknown host) are dropped, and the fact-checker rejects claims left without a working source.
- Grounded calls now skip providers that can't search (OpenRouter, Bedrock) instead of letting them "verify" from memory.
- `creator-os llm-check [--web]`, `/api/llm/providers`, `/api/llm/test`, and a Settings card with per-provider tests;
  the Command page takes a free-text topic.
- Docs: SUBSCRIPTION_LLM.md (Claude Desktop, Claude Code, Codex config snippets), CLAUDE_CODE_SETUP_PROMPT.md.

### Verified here
- 85 tests pass (63 existing + 22 new). The CLIs are faked with small executables that record their arguments,
  stdin and environment; one slow test renders a full video with (fake) Claude Code writing the script and SEO.
- The real `claude` 2.1.346 and `codex` 0.177.3 CLIs accept every flag used; neither is signed in in this
  environment, and `llm-check` reports that with the sign-in command.

### Not yet verified
- A real call through a signed-in Claude Code or Codex (needs the owner's own sign-in), and how the plan's usage
  limits hold up over a full run (research + fact-check + script + SEO is about 4 to 8 calls per video).
- Claude Desktop / Codex following the LLM-task loop in a live chat; the tool flow is tested with the MCP client
  in-process.
- Windows paths for the CLIs (`claude.exe`, npm `.cmd` shims): handled by `shutil.which` and stdin prompts, not run here.

## 2026-12-11: first milestone prototype

### Environment found
- Python 3.13, Node 22, ffmpeg 6.1, 4 CPU cores, no GPU.
- Reachable: PyPI, npm, Google Gemini API, YouTube Data API, Google OAuth, GitHub releases.
- Blocked by the build environment's network policy: Wikipedia, Hugging Face, OpenRouter, Debian package mirrors.
  So: research ran from curated seed packs, the Kokoro voice model came from its GitHub release,
  and the Docker image could not be built here.
- No YouTube channel connected and no LLM key provided, so everything ran on free/offline providers.

### Decisions
- **LangGraph** state machine as the CEO Orchestrator, SQLite checkpoints, interrupt for owner approval.
- **Original visuals only**: a procedural motion-graphics renderer instead of stock footage or
  image-generation APIs. Zero licensing risk and zero cost; the style is clean infographic, not cinematic.
- **Kokoro-82M** (Apache-2.0) for narration on CPU; espeak-ng as a fallback.
- **Per-sentence narration** so captions and chapter times are exact.
- **Citation audit** fact-check offline (a numeric claim needs a primary/official/academic source or two
  sources); live grounded re-checking when Gemini is configured.
- **Calibration mode** enforced in the publisher, not just the UI.

### Runs
| Run | Topic | Output | Result |
|---|---|---|---|
| run_758e8dc6 | John Snow's cholera map | 6:02 video, 2 Shorts (49 s, 50 s), 2 thumbnails | QA and compliance passed; fact-checker rejected 1 of 20 claims (single secondary source for a numeric claim) |
| run_eefa4d7b | Tacoma Narrows Bridge | 2:48 video, 2 Shorts (48 s, 37 s), 2 thumbnails | QA and compliance passed |
| run_33ab323c | Mars Climate Orbiter | – | used to test pause → resume → cancel through the API; cancelled as intended |

Measured on all finished videos: −14.7 LUFS integrated, true peak about −1.3 dBTP, 0 % dead air,
1920×1080 / 1080×1920 at 30 fps, captions in sync. Both runs are waiting at the approval step.

### Bugs found and fixed
- Shorts step crashed on a duplicated keyword argument; fixed and the run **resumed from its checkpoint**.
- Pause/cancel status was rolled back because the exception was raised inside the DB transaction (found by tests).
- Agent timeouts waited for the stuck call to finish; now the call is abandoned.
- Publisher read a detached DB object after the session closed.
- Vertical layouts: captions overlapped visuals in Shorts; visuals now render in a content box above captions.
- Weak offline tags (truncated titles, months, lone words); replaced with phrase-based tags.
- 130 MB of intermediate audio per run; now deleted after mixing.
- OAuth: plain-http loopback redirect and scope widening would have failed with oauthlib; handled.

### Tests (37, all passing, ~1 minute)
- Cost guard (disabled by default, daily/monthly limits, estimate labelled), encrypted secrets.
- Agent base: retries with backoff, non-retryable errors, timeouts, input validation, per-attempt logs.
- Each content agent on its own; fact-checker rejects weak/unsourced claims and thin dossiers; quality gate rejects repetitive scripts.
- QA rejects a wrong-size silent video; compliance rejects uncertain licences, unsourced claims, missing disclosure and clickbait titles.
- YouTube (Google's HttpMockSequence): resumable upload with 503 retries, dedupe of a second upload,
  recovery of an interrupted upload without re-uploading, permanent-error handling, scheduled-publish body,
  calibration privacy override, approval/QA/compliance requirements, OAuth round trip with single-use state and revoke.
- Orchestrator: pause → cancel, budget auto-pause before production, and a **full end-to-end run**
  (small render size, espeak voice) through approval and a mocked upload.
- API: auth, run lifecycle controls, approval needs a connected channel, write-only secrets, schedule validation.

### Not yet verified
- A real upload to YouTube (needs the owner's channel and approval).
- Gemini, OpenRouter and Bedrock calls (no keys in this environment).
- The Docker image (package mirrors blocked here) and PostgreSQL/S3 backends.
- The dashboard was built and exercised through its API, but not viewed in a browser here.
- Seed-pack facts were written from general knowledge with cited sources; the sources were not
  re-fetched in this environment. Review them, or add a Gemini key so claims are re-checked live.

### Next
1. Owner connects the channel; first calibration upload (unlisted).
2. Gemini key → live research for any topic.
3. Phase 2: niche discovery, market research, competitor intelligence (public API stats), content strategy.
4. Analytics loop and growth recommendations from real retention data.
