# Optional AI video clips on a rented GPU

AI Creator OS normally makes every visual with procedural motion graphics on your CPU, for $0.
This option, which is **off unless you pick it for a run**, replaces scene backgrounds with clips
from an open-source video model running on a GPU that you rent. Charts, titles, numbers and
captions are still drawn by the motion-graphics renderer on top, so data scenes stay exact.

Nothing about the normal workflow changes unless you make AI clips the default
(`CREATOR_OS_DEFAULT_VISUALS=ai_video`): a run without `visuals: "ai_video"` never calls
the GPU provider, never waits for a GPU and costs the same as before. Approval and upload work
exactly as before: nothing is uploaded until you approve it on the Review and publish page.

> Status: the app side (job handling, fallbacks, budgets, rendering, dashboard, MCP option, and
> the `gpu-setup` command against a fake RunPod API) is tested end to end with a stand-in GPU that
> makes test clips with ffmpeg. The GPU worker in `gpu-worker/` has **not been run on a real GPU**.
> `gpu-setup`'s test clip is the first real check; if it fails, the endpoint's logs in the RunPod
> console say why (often a diffusers version to pin).

## Start here: the budget option

The cheapest way to try AI clips, and the recommended first setup, is the `budget` profile (the
default profile). It rents one 24 GB GPU by the hour only while a run needs it:

- **The GPU:** an RTX 4090 on RunPod's Community Cloud, $0.34 an hour (about ₹32) on
  2026-12-14 (runpod.io/gpu-models/rtx-4090; Secure Cloud is $0.89). If no 4090 is free it takes
  an RTX 3090, RTX A5000 or L4, in that order. Prices change; `gpu-setup` shows RunPod's own
  price for the machine it rents.
- **Rented per run, deleted when done.** When a run reaches its AI step, the app creates a fresh
  machine, sends it the run's clips one after another, and deletes the machine as soon as no run
  has clips on it. Nothing is rented between runs and no disk is kept, so idle time costs nothing.
  Several runs (or a long video and its Shorts) that arrive while the machine is on share it.
- **The model:** LTX-Video 2B (`Lightricks/LTX-Video`, 768×512, 5 s at 24 fps, 30 steps), which
  fits comfortably on a 24 GB card. `budget_wan` uses Wan 2.2 5B instead (960×544, with parts of
  the model moved to the CPU so it fits): sharper, about three times slower.
- **Key scenes only.** A budget video gets AI footage for at most **15 clips** (of the ~55 a
  6-minute video and its Shorts could use), picked in the order under "When the budget doesn't
  cover every clip": picture scenes first, spread through the video. The rest stay motion
  graphics. Change it per run (dashboard "AI clips at most", `--max-ai-clips`, `max_ai_clips` in
  the API and MCP), for every run (`CREATOR_OS_VIDEO_GEN_MAX_AI_CLIPS`, which applies to profiles
  that don't set their own), or at setup (`gpu-setup --max-ai-clips 25`). `0` means no limit.

Estimated time and cost on a 4090 at $0.34/hour and ₹93 to the dollar. **None of these is
measured yet**: the per-clip times come from model cards and public benchmarks (LTX-Video 2B has
no reliable published 4090 timing, so 60 s is a cautious planning figure; Wan 2.2 5B took 5.6
minutes for a 720p clip on an RTX 3090 in a public test). `gpu-setup`'s test clip measures the
real time on the rented card and the estimates use that from then on.

| | `budget` (LTX-Video) | `budget_wan` (Wan 2.2 5B) |
|---|---|---|
| Per clip | ~60 s, ~$0.006 (~₹0.5) | ~180 s, ~$0.017 (~₹1.6) |
| Machine start and model download | ~15 min, ~$0.085 (~₹8) per rental | same |
| 6-minute video, 15 AI clips | ~30 min, **~$0.17 (~₹16)** | ~60 min, **~$0.34 (~₹32)** |
| 6-minute video, all ~55 clips | ~70 min, ~$0.40 (~₹37) | ~3 h, ~$1.02 (~₹95) |
| A Short on its own (~5 clips) | ~20 min, ~$0.11 (~₹10) | ~30 min, ~$0.17 (~₹16) |
| Each extra Short while the machine is on | ~5 min, ~$0.03 (~₹3) | ~15 min, ~$0.09 (~₹8) |

The start time is the least certain figure: a Community machine has to pull the worker image and
download the model (about 10 GB for LTX-Video) every time it's rented, and that depends on the
host's connection. It's billed, which is why a short run costs more per clip than a long one.

Things to know about the budget option:

- **Community Cloud machines are other people's hardware**, vetted by RunPod but less reliable
  than Secure Cloud, and sometimes none is free. If no machine can be rented, the run waits up to
  30 minutes (the profile's `boot_minutes`, or `VIDEO_GEN_WAIT_FOR_GPU_MINUTES` if longer) and
  then uses motion graphics for every clip. It never fails the run. Set
  `{"budget": {"cloud_type": "SECURE"}}` in `CREATOR_OS_VIDEO_GEN_PROFILES` for Secure Cloud at
  about $0.89/hour.
- **Two safety nets against a forgotten machine.** The app deletes the machine when the clips are
  done, or after `VIDEO_GEN_IDLE_STOP_MINUTES` of no clips. The worker also deletes its own
  machine after twice that idle time (at least 5 minutes), or once it has been up longer than
  `VIDEO_GEN_MAX_MINUTES_PER_VIDEO` plus the start time, in case the app has stopped. That self-delete uses the key
  RunPod gives every machine, and RunPod doesn't document whether that key may delete its own
  machine, so treat it as best effort and check RunPod's **Pods** page after your first runs.
  `gpu-status` lists any machine the app rented, and `gpu-teardown --profile budget` deletes it.
- **LTX-Video's licence** (the Open Weights License for 0.9.6 and later) allows commercial use
  for free below $10M yearly revenue and requires that its outputs are disclosed as AI-generated.
  The app already marks uploads with AI clips as synthetic media and says so in the description.
  Wan 2.2 is Apache-2.0. Newer LTX-2 models need 32 GB or more, so they aren't used here.
- **One clip at a time.** A rented 24 GB machine runs one clip after another, so a long video
  takes longer than on serverless with several workers, but it's far cheaper per clip.

## How it works

```
keyframes ──► ai_clips ──► render_scenes ──► edit ──► shorts ──► … ──► approval
               │  submits one job per clip to the provider, then frees the worker
               │  (run status "awaiting_gpu"); a poller re-queues the run every
               │  CREATOR_OS_VIDEO_GEN_POLL_SECONDS to collect finished clips
               ▼
       data/runs/<run>/ai_video/manifest.json   (every job, its state and cost)
```

- **One clip per scene**, or up to three for long scenes, so clips need little slow-motion.
  Shorts get their own vertical clips (hook, each fact, payoff) when
  `CREATOR_OS_VIDEO_GEN_AI_SHORTS=true`.
- **Start image:** `auto` sends the scene's keyframe for picture scenes (maps, waves, orbits)
  and a text prompt for the rest; `keyframe` always sends the keyframe; `text` never does.
- **Overlay:** `auto` keeps the motion-graphics chart/title on top of AI footage for data
  scenes (titles, stats, timelines, comparisons, quotes) and shows the AI clip with only a light
  scrim and captions for picture scenes. `always` and `never` are the other choices.
- **The manifest is the memory.** After a restart, a pause or a crash, the step reads it and
  polls jobs it already submitted. It never submits (or pays for) the same clip twice.
- The finished upload keeps `containsSyntheticMedia=true` (it was already on for the AI voice),
  and the description says the visuals include AI-generated footage. YouTube requires that
  disclosure for realistic AI scenes and for altered depictions of real events. Compliance
  blocks a video with AI clips if either is missing. No on-screen label is added.

## What happens when something goes wrong

The AI step can never fail a run. Each problem falls back to motion graphics for the affected
clips and the rest of the run carries on:

| Problem | What the app does |
|---|---|
| A clip fails | Retried up to `CLIP_RETRIES` times, then that scene uses motion graphics |
| The worker says the request can never work (bad input, 400/404/413/422) | No retry; that clip uses motion graphics |
| A clip runs past `CLIP_TIMEOUT_S` | Cancelled on the provider and charged for the time it ran; that scene uses motion graphics |
| Wrong or missing API key (401/403) | Nothing more is sent; clips already on the GPU are still collected; the rest use motion graphics and the run note says to check the key |
| No provider set up, or the GPU can't be reached | Waits up to `WAIT_FOR_GPU_MINUTES`, then all clips use motion graphics |
| The whole step runs past `MAX_MINUTES_PER_VIDEO` | Finished clips are collected first; jobs still running are cancelled and charged for the time they ran |
| The budget can't cover every clip | Decided before anything is sent: picture scenes first, then whole Shorts, then data scenes, spread through the video (see "When the budget doesn't cover every clip"); the rest use motion graphics |
| Clips cost more than planned and the next one would pass the per-video cap, the monthly GPU budget or the global budget | Nothing more is sent; clips already on the GPU are paid for, so they are still collected; the rest use motion graphics |
| A finished clip can't be read or conformed | That scene uses motion graphics |
| You cancel the run | Clips still on the GPU are cancelled (best effort) and charged for the time they ran |
| You pause the run | Clips already on the GPU finish; they're collected when you resume |

The Review and publish page shows how many clips came from the model, what they cost and why any fell
back. `get_run_status` in the MCP tools shows the same summary.

## Picking the model and the GPU

The model decides how much GPU memory a clip needs, and the memory decides which GPU you rent, so
they are picked together. Open video models checked in December 2026:

| Model | Size | Licence | Fits on | Notes |
|---|---|---|---|---|
| **LTX-Video 0.9.x** | 2B | LTX-Video Open Weights License (free below $10M revenue; outputs disclosed as AI) | 24 GB | Fast, lower detail. **The pick for `budget`.** |
| **Wan 2.2 TI2V-5B** | 5B | Apache-2.0 | 48 GB comfortably (24 GB only with offloading) | One checkpoint for text and image starts, 1280×704 at 24 fps, 5 s. **The pick for `fast` and `standard`, and `budget_wan`.** |
| **Wan 2.2 T2V-A14B** | 14B active (MoE) | Apache-2.0 | 80 GB | Sharper motion and detail; about 4x the GPU time. **The pick for `high`.** |
| LTX-2.5 | 22B | LTX Community License (paid above $10M revenue) | 32 GB+ | Fast, but the licence has conditions; not a default any more. |
| HunyuanVideo 1.5 | 8.3B | Tencent licence: not for the EU, UK or South Korea | 24 GB+ | Left out for its territory limits. |
| MiniMax H3 | 33B | Excludes the US, EU, UK and South Korea | 80 GB | Left out for its territory limits. |
| Kandinsky 6.0, LongCat-Video | 3B to 29B | MIT | 24 to 80 GB | Possible later; less tested with diffusers. |
| Wan 2.5 and later | | Not open-weight | | Hosted only. |

Profiles and the GPUs that `gpu-setup` rents for them (RunPod prices read on 2026-12-14; check
before you rely on them):

| Profile | Model | Clip | GPU (in priority order) | Price | Planning figure per clip |
|---|---|---|---|---|---|
| `budget` (default) | LTX-Video 2B, 30 steps | 768×512, 5 s at 24 fps | Hourly Community Cloud RTX 4090, then 3090, A5000, L4; rented per run | $0.34/h | ~60 GPU s |
| `budget_wan` | Wan 2.2 TI2V-5B, 20 steps, CPU offload | 960×544, 5 s at 24 fps | same as `budget` | $0.34/h | ~180 GPU s |
| `fast` | Wan 2.2 TI2V-5B, 25 steps | 960×544, 5 s at 24 fps | L40S, RTX 6000 Ada, L40 (48 GB PRO), then A6000, A40 | $1.89/h | ~150 GPU s |
| `standard` | Wan 2.2 TI2V-5B, 40 steps | 1280×704, 5 s at 24 fps | same endpoint as `fast` | $1.89/h | ~300 GPU s |
| `high` | Wan 2.2 T2V-A14B | 1280×720, 5 s at 16 fps | A100 80 GB, then H100 | $2.99/h | ~1200 GPU s |

The `budget` profiles are on an hourly machine (below); the others are on RunPod Serverless.
`fast` and `standard` run the same model, so they share one endpoint; `high` gets its own,
because it needs a bigger card. `high` is text-to-video only: an image-to-video A14B would need a
second 80 GB endpoint, so its clips start from the scene's text prompt. A 48 GB card is chosen for
the 5B model because the model, its text encoder and decoding 121 frames at 720p don't fit on a
24 GB card without moving parts to the CPU, which makes every clip much slower.

The planning figures are estimates from model cards and public benchmarks. `gpu-setup` replaces
the figure for the profile it deploys with the time its test clip actually took, and the cost
estimates use that from then on.

Wan 2.2's 4-step "Lightning" LoRAs would cut the time per clip by about 10x, but loading them in
diffusers is unreliable at the moment (black or NaN frames reported on recent versions), so the
profiles don't use them yet.

No model is guaranteed to look right. AI clips can show wrong details, warped hands, garbled text
or faces that look like real people, and they don't know what a real event looked like. Watch
every AI scene before you approve, and keep the motion-graphics overlay for anything that has to
be accurate. Nothing here predicts views or channel growth.

You can change or add profiles with `CREATOR_OS_VIDEO_GEN_PROFILES` (JSON, merged over the
defaults; `gpu-setup` writes its endpoint ids and measured times there), for example:

```
CREATOR_OS_VIDEO_GEN_PROFILES='{"standard": {"steps": 30}, "cheap": {"model": "Wan-AI/Wan2.2-TI2V-5B-Diffusers", "width": 832, "height": 480, "frames": 121, "fps": 24, "steps": 25, "guidance": 5.0, "est_gpu_s_per_clip": 120, "license": {"license": "Apache-2.0", "commercial_use": true}}}'
```

A profile can carry its own `endpoint_id` and `usd_per_hour`, for a model on its own endpoint.

### Serverless or an hourly machine

| | Pay-per-second serverless | Hourly GPU machine |
|---|---|---|
| Supported provider | RunPod Serverless (`runpod_serverless`), set up by `gpu-setup` | Any machine running `gpu-worker/server.py` (`http_worker`); the `budget` profiles rent a RunPod Pod per run and delete it, and a pod you made can be started and stopped by the app |
| You pay for | Each worker from its start, through the clip, to the end of its idle window | Every hour the machine is on, busy or idle |
| Example price | 48 GB (L40S) $1.89/h, A100 80 GB $2.99/h, H100 $5.89/h | RunPod Pods: RTX 4090 Community $0.34/h, L40S about $1.09/h, A100 80 GB about $2.09/h, H100 about $2.89/h |
| Parallel clips | Up to `MAX_PARALLEL_JOBS` workers at once | One clip at a time per machine |
| Good for | A few videos a week, nothing to pay while idle | Many videos in one batch; cheaper per GPU hour, but you pay for idle time |

An always-on hourly machine would pay for many idle hours for a channel making a few videos a
week. The `budget` profiles avoid that by renting the machine only for a run, which makes the
cheap hourly price usable; serverless remains the choice when you want several clips at once on
bigger cards. Modal and other serverless GPU services can run the same worker code, but the
app has no adapter for them yet; `http_worker` works with any host that exposes the worker over HTTPS.

The app never creates provider accounts, signs in or adds payment details. You create the RunPod
account, add credit and make the API key; `gpu-setup` then uses that key to create the endpoint.

## Expected cost

A 6-minute video is roughly 45 long-form clips plus about 10 for two Shorts. For the `budget`
profiles see the table under "Start here: the budget option" (about $0.17, ₹16, for 15 AI clips).
For the serverless profiles:

| Profile | Per clip | About 55 clips | With the default $5 per-video cap |
|---|---|---|---|
| `fast` | ~$0.09 | ~$5 | nearly all clips AI |
| `standard` | ~$0.17 | ~$9 | about 30 clips AI, picked as described below; the rest motion graphics |
| `high` | ~$1.00 | ~$55 | about 5 clips AI, for picture scenes |

These are estimates until `gpu-setup`'s test clip measures the real time on your endpoint. The
first clip after an idle spell also pays for the worker's start (loading the model, and on a brand
new endpoint downloading it, about 10 to 20 GB for the 5B model). To let `standard` make every
clip of a 6-minute video, raise the per-video cap, for example `gpu-setup --max-usd-per-video 12`.
When you start an AI run, the dashboard and the API show the estimate.

### When the budget doesn't cover every clip

Before anything is sent, the app works out how many clips the tightest limit covers (the
per-video cap, what's left of the monthly GPU budget, what's left of the global daily and
monthly budgets at the planning figure per clip, or the clip limit: 15 for the `budget` profiles,
or what the run asks for), and picks them in this order:

1. Scenes where the footage is the picture (maps, waves, orbits).
2. Whole Shorts, in order.
3. Data scenes (titles, numbers, timelines, comparisons, quotes), where the chart is drawn over
   the footage anyway.

Each scene and each Short gets all of its clips or none. Within each group the picks are spread
through the video (the first scene, the middle, then the quarters, and so on) instead of being
taken from the start, so a short budget gives a mix through the whole video rather than AI
footage at the start and motion graphics at the end. Clips that aren't picked are marked as
motion graphics straight away, with the reason on the approval page. If clips turn out to cost
more than planned, the cap still stops sending during the run, and the clips left out are the
ones lowest in this order.

With paid calls switched off, or a global budget already used up, nothing is planned and the
GPU is never contacted, so an hourly machine isn't started.

### How spending is counted

The caps and the Financial page use what the provider bills, recorded under `gpu:<provider>`:

- **RunPod Serverless** bills a worker from the moment it starts until it scales down. For each
  clip the app counts the run time RunPod reports (`executionTime`), plus the wait before it ran
  (`delayTime`, which holds the cold start), plus the idle window after it
  (`VIDEO_GEN_SERVERLESS_IDLE_S`, set it to your endpoint's idle timeout). `delayTime` also
  includes time spent queueing, which RunPod doesn't bill, so the count errs on the high side and
  the caps stop a little early rather than late. Keep `MAX_PARALLEL_JOBS` at or below your
  endpoint's maximum workers so clips don't queue behind each other.
- **A machine the `budget` profiles rent** is counted at the hourly price RunPod quotes when it's
  created, from that moment (start and model download included) until the app deletes it. Time
  during a run counts toward that run's per-video cap.
- **A RunPod Pod the app starts and stops** (`http_worker` with `RUNPOD_POD_ID`) is counted by its
  running time: from the start request (booting and the model download included) until the app
  stops it after `IDLE_STOP_MINUTES`, or until RunPod's own stop time. Time during a run counts
  toward that run's per-video cap; idle time between runs counts toward the monthly budgets.
- **A machine the app doesn't start** (`http_worker` without a pod id) is counted by the clip time
  the worker reports, because the app can't see when the machine is on. Your real bill is higher.
- **Jobs the app stops** (a clip timeout, the time limit, or cancelling the run) are charged for
  the time they ran, counted from the check before they were first seen running.
- When a cap is reached, clips already on the GPU are kept and collected, since they're paid for.
  Only clips that haven't been sent fall back to motion graphics.

These are the app's own counts, not your invoice: check the provider's billing page after your
first few videos.

### Default limits and why

| Setting | Default | Why |
|---|---|---|
| `VIDEO_GEN_MAX_USD_PER_VIDEO` | `5.00` | Small faceless channels typically earn little or nothing per video for months; keeping each video under a few dollars lets you try AI visuals on 6 to 8 videos a month without much risk |
| `VIDEO_GEN_MONTHLY_BUDGET_USD` | `40.00` | About two videos a week at the cap |
| `VIDEO_GEN_MAX_MINUTES_PER_VIDEO` | `180` | The rest of the pipeline takes minutes; three hours keeps a run finishing the same day |
| `VIDEO_GEN_CLIP_TIMEOUT_S` | `1200` | Four times the planning figure for `standard`, to allow for queues and cold starts; `gpu-setup --profile high` raises it to 3000 |
| `VIDEO_GEN_CLIP_RETRIES` | `2` | Most failures are transient; more retries mostly pay for the same failure |
| `VIDEO_GEN_MAX_PARALLEL_JOBS` | `3` | Finishes a typical video in about 2 hours on `standard` without many workers at once |
| `VIDEO_GEN_WAIT_FOR_GPU_MINUTES` | `15` | Long enough for a cold start, short enough not to hold the run |
| `VIDEO_GEN_IDLE_STOP_MINUTES` | `10` | Stops an hourly machine soon after the last clip |
| `VIDEO_GEN_POD_LEASE_MINUTES` | `30` | RunPod's own stop time for a pod the app manages, moved forward while it's used; longer than a typical wait in the queue, short enough to limit the cost if the app goes away |
| `VIDEO_GEN_SERVERLESS_IDLE_S` | `5` | RunPod Serverless's default idle timeout; `gpu-setup` sets its endpoints to 60 s (and this to match) so a worker stays loaded between a run's clips instead of loading the model again for each one |

Raise them in `backend/.env` once you've seen what a few videos cost. The GPU spend also counts
toward the global daily and monthly budgets, and nothing is sent at all unless
`CREATOR_OS_ALLOW_PAID_CALLS=true`.

## Setup

### The short way: one command

You need a RunPod account with credit, and the worker image on GitHub's container registry.
Start with the budget profile (step 4); the serverless profiles can be added later.

1. **Create the RunPod account and add credit.** Sign up at runpod.io, open **Billing** and add
   credit (RunPod is prepaid; $10 to $25 is enough to start). RunPod's own default spend limit is
   $80 an hour across your account; you can lower it under Billing.
2. **Make an API key.** In RunPod, **Settings → API Keys → Create API Key**, with read/write
   access. Put it in `backend/.env` as `CREATOR_OS_RUNPOD_API_KEY=...`, or paste it in the
   dashboard under **Settings → AI video** (stored encrypted). Never commit it or share it.
3. **Build the worker image.** On GitHub, open the repository's **Actions** tab, pick
   **GPU worker image** and press **Run workflow** (it also runs when `gpu-worker/` changes on
   `main`). It pushes `ghcr.io/<your user>/ai-creator-os-gpu-worker:latest`. RunPod pulls it
   without a login, so open the package (your GitHub profile → **Packages** →
   `ai-creator-os-gpu-worker` → **Package settings**) and, if it shows Private, change it to Public.
   The image holds code only, no keys or model weights.
4. **Run the setup** from the `backend` folder. For the budget option:
   ```
   python -m creator_os.cli gpu-setup --profile budget --allow-paid-calls --daily-budget 2 --monthly-budget 10
   ```
   It shows the model, the GPU, the price in dollars and rupees and the estimate for a 6-minute
   video, and asks before it rents anything. Then it rents one Community Cloud machine, waits for
   it to start (pulling the image and downloading the model, often 10 to 20 minutes), makes one
   test clip through the pipeline's own code, deletes the machine (also if anything fails),
   records what the test cost (usually under $0.15, about ₹14) and writes the measured time, the
   price RunPod charged and a new worker token into `backend/.env`. It creates no endpoint.

   For a serverless profile instead:
   ```
   python -m creator_os.cli gpu-setup --profile standard --allow-paid-calls --daily-budget 15 --monthly-budget 60 --max-usd-per-video 12
   ```
   It shows the model, GPU, price and the estimate for a 6-minute video, and asks before it does
   anything. Then it creates a template and a Serverless endpoint on your RunPod account (0
   workers while idle, so it costs nothing until a clip is sent), makes one test clip through the
   pipeline's own code (about $0.20, plus the first start's model download; the first clip on a
   new endpoint can take 10 to 30 minutes), checks the clip plays, records its cost and writes the
   endpoint, the price and the measured time into `backend/.env`. Every other line in `.env`
   stays as it was.
5. **Restart the app.** In the dashboard, Command → Visuals → "AI video clips". To make AI clips
   the default for every new run, add `--make-default` (or set `CREATOR_OS_DEFAULT_VISUALS=ai_video`);
   a run can still pick motion graphics.

Options: `--max-ai-clips` sets how many clips a budget video gets (default 15); `--profile high` deploys Wan 2.2 A14B on an 80 GB card as a second endpoint (about $1 a
clip); `--skip-test` creates the endpoint without a test clip; `--image` uses another image;
`--yes` skips the question; the budget flags are optional and only write what you pass.
`--allow-paid-calls` turns on `CREATOR_OS_ALLOW_PAID_CALLS`, which every paid provider in the app
needs, so leave it off if you want to switch that on yourself. Run it again any time: it updates
the same endpoint.

`python -m creator_os.cli gpu-status` lists the endpoints, how many workers are running, and any
machine the budget profiles have rented. `python -m creator_os.cli gpu-teardown --profile standard`
deletes an endpoint, and `--profile budget` deletes any machine still rented for it and removes its
settings; AI runs then use motion graphics until you set one up again.

Optional: in the RunPod console, open the endpoint and put the model id
(`Wan-AI/Wan2.2-TI2V-5B-Diffusers`) in its **Model** field. RunPod then keeps the weights cached
near the workers, so a cold start skips the download. The worker uses that cache when it's there.

### By hand: RunPod Serverless

1. Build `gpu-worker/` and push it to a registry RunPod can pull from.
2. Create a Serverless endpoint from the image with a GPU that fits the profile (48 GB for
   `fast`/`standard`, 80 GB for `high`), container disk of 60 GB (140 GB for `high`),
   `MODE=serverless`, `PRELOAD_MODELS=<model id>` and an idle timeout of 60 s.
3. In `backend/.env`:
   ```
   CREATOR_OS_VIDEO_GEN_PROVIDER=runpod_serverless
   CREATOR_OS_RUNPOD_ENDPOINT_ID=<endpoint id>
   CREATOR_OS_VIDEO_GEN_USD_PER_HOUR=<the endpoint's price per GPU hour>
   CREATOR_OS_VIDEO_GEN_SERVERLESS_IDLE_S=60
   ```
4. Add the RunPod API key in Settings or as `CREATOR_OS_RUNPOD_API_KEY` in `.env`.

### By hand: hourly machine (`http_worker`)

1. Start a GPU machine from the image with `MODE=http`, port 8000 exposed over HTTPS, and
   `WORKER_TOKEN` set to a long random string.
2. In `backend/.env`:
   ```
   CREATOR_OS_VIDEO_GEN_PROVIDER=http_worker
   CREATOR_OS_VIDEO_WORKER_URL=https://<pod-id>-8000.proxy.runpod.net
   CREATOR_OS_VIDEO_GEN_USD_PER_HOUR=<the machine's hourly price>
   CREATOR_OS_VIDEO_GEN_MAX_PARALLEL_JOBS=1
   # optional, RunPod Pods only: the app starts the pod when a run needs it and stops it when idle
   CREATOR_OS_RUNPOD_POD_ID=<pod id>
   ```
3. Add the same token as "GPU worker token" in Settings (or `CREATOR_OS_VIDEO_WORKER_TOKEN`), and
   the RunPod API key if you set a pod id.

With a pod id, the app also manages RunPod's own stop time, as a backstop for when the app isn't
there to stop the pod (a crash, a shutdown, a lost connection). It starts the pod with a stop time
`VIDEO_GEN_POD_LEASE_MINUTES` (30) ahead and moves it forward whenever less than half of that is
left while the pod is in use: on every pass of a run, and from the poller while a run has clips on
the pod but is queued behind other runs. So a run that starts on a pod that is already on isn't
stopped partway through, and a pod the app has lost track of stops by itself within 30 minutes.
A paused run doesn't keep the pod on. If you started the pod yourself, the app gives it a stop
time the first time it uses it. Don't lock the pod in RunPod: a locked pod ignores its stop time
and rejects a new one. Stopping a pod wipes its container disk, so mount a volume at
`/root/.cache/huggingface` or the model downloads again (and is billed again) after each start.

With a pod id, the caps count the pod's running time (see "How spending is counted"). Without
one, start and stop the machine yourself: an idle machine keeps costing money, and the caps can
only count clip time, so the real bill is higher.

### Allow paid calls and check (by-hand setups)

```
CREATOR_OS_ALLOW_PAID_CALLS=true
CREATOR_OS_DAILY_BUDGET_USD=10
CREATOR_OS_MONTHLY_BUDGET_USD=50
```

Restart the server, open Settings → AI video and press **Check connection**. It asks the
provider whether it's up; it doesn't start a machine or run a job.

### Trying it for free first

`CREATOR_OS_VIDEO_GEN_PROVIDER=mock` uses the stand-in GPU: it makes ffmpeg test-pattern clips
locally at $0, so you can see the whole flow, the fallbacks and the approval screen.
`CREATOR_OS_VIDEO_GEN_MOCK_FAIL=storm,flood` makes clips whose prompt contains those words fail.

## Using it

- **Dashboard:** Command → Visuals → "AI video clips on a rented GPU", then pick a quality
  profile and what each clip starts from. The estimate shows after you start. The selection
  starts on the server's default (`CREATOR_OS_DEFAULT_VISUALS`).
- **Default for every run:** `CREATOR_OS_DEFAULT_VISUALS=ai_video` makes runs that don't choose,
  scheduled runs included, use AI clips. A run that picks `motion_graphics` keeps it.
- **Command line:** `python -m creator_os.cli run --visuals ai_video --video-profile budget --max-ai-clips 15`.
- **API:** `POST /api/runs` with `{"visuals": "ai_video", "video_profile": "budget", "video_start_from": "auto", "max_ai_clips": 15}`
  (`max_ai_clips` 0 to 500, 0 = no limit, left out = the profile's limit). The estimate it returns
  counts the limited clips and says how many there would be without the limit.
  `GET /api/video-gen` shows the provider, profiles, limits and this month's GPU spend;
  `POST /api/video-gen/test` checks the connection.
- **MCP:** `start_video(topic_title=..., visuals="ai_video", video_profile="budget", max_ai_clips=15)`;
  leave `visuals` empty for the server's default and `max_ai_clips` out for the profile's limit.

While clips are being made the run shows **awaiting GPU**. Other runs keep going in the meantime.
Pause and cancel work as usual.

## Limitations

- Neither `budget` model has been timed on a real 4090 by this app; the figures above are estimates.
- Not run on a real GPU yet (see the status note at the top); `gpu-setup`'s test clip is the first real run.
- `high` is text-to-video only, so its clips don't start from the scene's keyframe.
- Clips are about 5 seconds; longer scenes use up to three clips, then slow-motion or a loop.
- Models know nothing about the specific event in your script; footage is illustrative, not archival.
- The `budget` profiles download the model on every rental (no disk is kept between runs, so
  there's no storage charge); that start time is billed each time.
- Only RunPod (serverless, rented pods, and pod start/stop) has a built-in adapter. Other hosts work through `http_worker`.
- Serverless results are kept by RunPod for 30 minutes; if the app is down longer than that, those clips are lost and fall back.
- Clip output is returned inline (base64), which suits ~5 s 720p clips. Larger outputs need the worker changed to upload to storage and return `video_url`.
