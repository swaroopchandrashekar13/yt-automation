# Operations

## Daily use

1. **Home → Make video.** Pick a topic, type your own or let the app choose.
2. Watch progress in **Home** or **Runs and agents** (each agent's attempts, timings and errors).
3. When the run reaches *awaiting approval*, review the video, Shorts, thumbnails,
   description, QA and compliance in **Videos** / **Shorts**.
4. **Publishing → Approve and upload** (or Reject). Calibration mode makes the
   first three videos unlisted whatever you pick.

CLI equivalents: `python -m creator_os.cli run [--topic slug]`, `status [run_id]`,
`approve <run_id> [--privacy unlisted] [--publish-at ISO]`, `reject <run_id>`.

## Pause, resume, cancel

- Pause and cancel take effect before the next step starts (a step in progress finishes first).
- Resume continues from the last checkpoint; nothing already done is redone.
- A failed run can be resumed after fixing the cause; it restarts at the failed step.
- If the server restarts mid-run, the run is re-queued and resumes from its checkpoint.

## AI video runs (optional)

- Pick **Visuals → AI video clips** when starting a run (off by default, or the default when
  `CREATOR_OS_DEFAULT_VISUALS=ai_video`). Setup: `python -m creator_os.cli gpu-setup`, see [AI_VIDEO.md](AI_VIDEO.md).
- `gpu-status` shows the RunPod endpoints and their running workers, and any machine the `budget`
  profiles have rented; `gpu-teardown` deletes one.
- The `budget` profiles rent a machine when a run reaches its AI step and delete it when no run has
  clips on it. After the first few runs, check RunPod's **Pods** page that nothing is left running.
- Each run can limit how many clips get AI footage ("AI clips at most", `--max-ai-clips`,
  `max_ai_clips`); `budget` uses 15 unless the run says otherwise.
- While clips are on the GPU the run shows *awaiting GPU* and the worker moves on to other runs;
  it checks back every `CREATOR_OS_VIDEO_GEN_POLL_SECONDS`.
- Pause leaves clips already on the GPU to finish and collects them on resume. Cancel also cancels
  clips still on the GPU. After a restart, jobs already sent are polled again, never resent.
- Any clip that fails, times out or would pass a spending cap uses motion graphics; the approval card
  lists how many clips fell back and why. Watch AI scenes closely before approving.

## Script-only runs (for the studio)

The studio's queue (yt-automation, PRODUCTION.md) uses Creator OS for research, fact-checking and the script only:

```
POST /api/runs  {"topic_title": "...", "topic_angle": "...", "stop_after": "script", "client_ref": "studio-12-...",
                 "channel": {"name": "Hard Light", "handle": "@HardLightStories", "about": "...", "tone": "...",
                             "opening": "...", "structure": "...", "ending": "...", "research": "...",
                             "words": {"min": 600, "max": 975}}}
```

- `stop_after: "script"` ends the run once the quality check passes. No voice, video or upload step runs, and the topic counts as made.
- The run also chooses the words on screen for each line (`agents/onscreen.py`, one or two model calls; numbers are checked against the facts)
  and keeps the script's first Short as its own piece.
- `channel` replaces this app's own script instructions with that channel's. Runs without it are unchanged.
- `client_ref` makes the request safe to repeat: the same reference returns the run that already exists.
- Fatal Flaws is refused as a channel here.

`CREATOR_OS_PRIVATE_ONLY=true` makes every upload from this app Private with nothing scheduled, whatever an approval
asks for. It's off by default, and the studio's setup script leaves it off, because Fatal Flaws is uploaded from
here with its own publishing settings. The studio's own uploads are always Private, whatever this says.

## Budget pauses

A run paused with "Budget guard: …" needs either a cheaper provider chain or a
higher budget in the server config, then Resume.

## Uploads

- Upload state is in **Publishing → Uploads** and the `publications` table.
- Retrying is safe: an uploaded video is never uploaded twice. If an upload was
  interrupted, the next attempt checks the channel for it first; if it can't check,
  it stops and asks you to look in YouTube Studio.
- Quota errors (403 quotaExceeded) are not retried; try again after Google's daily reset.

### Uploading a finished sample folder

A sample folder (`long_form.mp4`, `long_form.en.srt`, `short_1.mp4`, `short_2.mp4`,
`thumb_a.jpg`, `metadata.json`) can be uploaded as it stands. Run it from `backend/`
with the venv active, so it uses the same `.env`, database and YouTube connection as
the dashboard:

```bash
python -m creator_os.cli upload-sample ../samples/02-tacoma-narrows-bridge
```

It shows the channel, the three videos and the privacy, and uploads only after you
type `yes`. Uploads are unlisted by default (`--privacy private` is the other choice;
public isn't offered). The long form gets its thumbnail and English captions. Running
it again for the same folder does not upload a second copy. The `samples/` folder is
in `.gitignore`, so the videos never go into the repo.

## Schedule

**Settings → Automation schedule** (UTC cron). Off by default. Enabled jobs:
long-form production (twice weekly), analytics (daily), growth review (weekly).
Scheduled runs still stop at approval. Topic research, competitor analysis, daily
Shorts and niche reassessment are listed but inactive until those agents exist.

## Logs and data

- JSON logs on stdout (`run_id` and `agent` on every line).
- `data/creator_os.db` (or your PostgreSQL), `data/checkpoints.db`, media under `data/media/<run_id>/`.
- Back up `data/` and your `.env`. Losing `ENCRYPTION_KEY` means reconnecting YouTube.
- Intermediate audio is deleted after each mix; scene clips are kept for resume and can be removed once a run is completed.

## Adding topics

Without an LLM key, topics come from curated packs in `seed/knowledge/*.json`
(sources with reliability ratings, claims, narration lines, visuals, Shorts plans).
Add a pack to add a topic. With a Gemini key, Research builds the dossier live.

## Choosing topics and packaging

Before queueing ideas, check demand and competition on YouTube (100 quota units per topic, cached 14 days):

```bash
python -m creator_os.cli topic-check "Quebec Bridge collapse" "Millennium Bridge wobble"
```

Prefer "proven demand, room to stand out". About once a month, refresh what peer channels do; the SEO step
uses their best titles as format examples:

```bash
python -m creator_os.cli peer-research
```

Titles, descriptions, hashtags, tags, thumbnail text and Shorts titles follow the rules in
[GROWTH_STRATEGY.md](GROWTH_STRATEGY.md). A run made before a rule change can be re-packaged while it waits
for approval with `POST /api/runs/<run id>/refresh-seo`.
