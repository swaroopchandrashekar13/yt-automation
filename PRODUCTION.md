# Continuous production

The studio and Creator OS work as one line. Each channel's stories move by themselves from
its topic pool to a Private upload, and you publish in YouTube Studio.

```
.\start.cmd          both apps, and the dashboard at http://127.0.0.1:8800
.\start.cmd -Phone   the same, plus a private link for your phone on the same Wi-Fi
```

Press **Start production** once. The choice is remembered, so after a restart the queue carries
on as soon as `.\start.cmd` runs. It works only while the computer is on and that window is open.

| Stage | Where |
|---|---|
| Research, Fact-check, Script | Creator OS, through your Claude or ChatGPT plan |
| Voice, Visuals, Render, Thumbnail, Package | the studio, on this computer |
| Upload | YouTube, always Private |

Facts are checked before the script is written, so the script only ever sees verified ones.

## What a channel is

`channels/<slug>.yaml` is the channel's whole pipeline:

| Field | What it sets |
|---|---|
| `voice`, `music` | narrator and background music |
| `palette`, `fonts` | colours and typefaces (`palette.mark` is its colour on the dashboard) |
| `look.layout` | `centred`, `stark` or `ledger`: how every scene is composed |
| `look.motion`, `look.captions`, `transition` | camera movement, caption style, cuts |
| `thumbnail.style` | `spotlight`, `headline` or `account`. A `thumbnail.png` in a story's folder wins |
| `length` | `min_minutes` and `max_minutes`, which set how long a script to ask for |
| `shorts.enabled` | whether each video also gets a vertical Short |
| `cadence.per_week` | how many new videos to start a week |
| `cadence.max_waiting_review` | stop starting new ones while this many wait for you |
| `script` | what the channel is, its tone, how its stories open, are built and end, and what research it needs |
| `wording` | the closing line and the chapter labels |
| `topics` | the topic pool, worked through from the top |

Changes are picked up within seconds; no restart is needed. `python -m studio channels` checks every profile.

**No two channels may share** a voice, music, layout, camera movement, caption style, transition, title
font, background or accent colour, thumbnail style, script opening, script structure or sign-off. If two
do, production stops for both until one is changed. This keeps the channels from looking like one template
with the topic swapped. It can't promise monetisation: YouTube judges whole channels, and how much each
script brings that's new counts too. Read every script before you publish.

## When something goes wrong

- **Trying again:** a failed stage is retried after 2 and then 15 minutes. After the third failure the
  video is marked Failed, with the reason under **Errors and holds** and a **Try again now** button.
- **Too few facts:** if fewer than 6 claims pass the fact-check, or the script comes out more than a quarter under
  the channel's shortest length, the topic is researched once more from the
  start, then marked Failed. Claims that rest only on news reports don't count; an interview with the person does.
- **On hold:** nothing is wrong with the video; it's waiting for something. It uses up no tries and
  carries on by itself. Reasons: today's YouTube quota, a channel that isn't connected, Creator OS not
  running, your plan's usage limit, a budget cap, or a missing Kokoro voice (the robotic draft voice is
  never used for production).
- **Restarts:** every stage is saved. A render that was cut off starts again and reuses its finished
  scenes. An upload that was cut off is looked up on the channel first, so it isn't sent twice.

## Uploads

Always Private, with nothing scheduled, and only to the channel the story belongs to; the channel is
checked with YouTube before every upload. No setting changes that. Fatal Flaws (@fatalflawsdocs) is
blocked in the code of both apps.

Channels take turns: the one with the fewest uploads that day goes first. When the quota can't cover an
upload, it waits for the reset at midnight Pacific.

Google's table (read 17 Dec 2026) gives uploads their own allowance of 100 a day, at 1 unit each. The old
figure of about 1,600 units no longer applies. Captions cost 400 units and a thumbnail 50, out of 10,000
a day, so a video with its Short uses about 850. If Google changes this, edit `COSTS` in
`studio/youtube/quota.py`. Another app on the same Google Cloud project shares the allowance, and the
studio can't see what that app used.

After you've dealt with a video in YouTube Studio, press **Mark as reviewed** so the channel can go on.

## Costs

Paid calls are off, and Creator OS's daily and monthly caps (`CREATOR_OS_DAILY_BUDGET_USD`,
`CREATOR_OS_MONTHLY_BUDGET_USD`) still apply. The queue always asks for the free visuals, so it never rents a GPU.
Research and scripts count against your Claude or ChatGPT plan's usage limits.

## Who can open the dashboard

Only this computer, unless you start with `-Phone`. Then other devices on your Wi-Fi need the private link,
which holds an access key kept in `studio.env`. Don't share the link. To change the key, delete the
`STUDIO_ACCESS_KEY` line and start again.
