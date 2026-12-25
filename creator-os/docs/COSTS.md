# Costs

## Current default: $0 per video

| Stage | Provider | Cost |
|---|---|---|
| Research, fact-check, script | offline composer, or Gemini free tier | $0 |
| Voice | Kokoro-82M on your CPU (espeak-ng fallback) | $0 |
| Visuals, thumbnails | procedural motion graphics on your CPU | $0 |
| Music | procedural score on your CPU | $0 |
| Upload, analytics | YouTube Data / Analytics API quota | $0 (quota-limited) |

Your own costs are the host machine (CPU, ~25 MB storage per finished 6-minute
video plus about the same in intermediates) and electricity or VM time. Measured on
4 CPU cores: a 6-minute video plus two Shorts took about 8 minutes end to end; a 3-minute video plus two Shorts took about 3 minutes.

## Optional AI video clips

Off by default. The cheapest option, and the recommended first one, is the `budget` profile: an
RTX 4090 rented by the hour on RunPod's Community Cloud ($0.34/hour, about ₹32, on 2026-12-14) only
while a run needs it, with AI footage for up to 15 key scenes. Estimated at about $0.17 (₹16) per
6-minute video and about $0.11 (₹10) for a Short on its own; these are planning figures until
`gpu-setup --profile budget` measures a test clip. On the serverless profiles, clips cost
roughly $0.09 (`fast`), $0.17 (`standard`) or $1.00 (`high`) each at RunPod's December 2026 prices,
so about $5 (`fast`) or $9 (`standard`) for a 6-minute video before the cap. `gpu-setup` measures the real
figure with a test clip. Each video is capped at `CREATOR_OS_VIDEO_GEN_MAX_USD_PER_VIDEO`
($5) and GPU spending at `CREATOR_OS_VIDEO_GEN_MONTHLY_BUDGET_USD` ($40) a month. When those don't
cover every clip, the app picks which scenes get AI footage before sending anything (picture
scenes first, spread through the video) and the rest use motion graphics. GPU spend is recorded as `gpu:<provider>` and also counts
toward the budgets below. It includes cold starts and idle windows and, for a pod the app starts,
the pod's whole running time. Details: [AI_VIDEO.md](AI_VIDEO.md).

## Guards

- `CREATOR_OS_ALLOW_PAID_CALLS=false` by default. Every provider call that could
  cost money goes through `costs.check_paid_call()` first.
- Paid calls also need `DAILY_BUDGET_USD` and `MONTHLY_BUDGET_USD` above zero; a
  call that would cross either limit raises `BudgetExceeded`.
- Before production starts, the orchestrator estimates the video's cost
  (`estimate_video_cost`, with its assumptions listed). If the estimate isn't
  covered, the run **pauses** with the reason instead of spending.
- Every call is recorded in `cost_entries` (provider, model, tokens, USD, run,
  video). The Financial page shows today's and this month's spend by provider.
- Budgets and the paid-call switch are server settings, so the dashboard can't raise them.

## Price table

`CREATOR_OS_PRICE_TABLE` holds USD per million input/output tokens per model. The
defaults are placeholders taken at build time and may be out of date: check your
provider's current pricing before enabling paid calls.

## Revenue

No RPM, CPM or revenue forecast is made anywhere. Revenue figures will come only
from the YouTube Analytics API once the channel is monetised.
