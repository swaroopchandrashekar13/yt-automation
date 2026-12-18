# Continuous production

The studio and Creator OS work as one line. Each channel's stories move by themselves from
its topic pool to a Private upload, and you publish in YouTube Studio.

```
.\start.cmd          Creator OS and the studio in one process; the dashboard is http://127.0.0.1:8800
.\start.cmd -Phone   the same, plus a private link for your phone on the same Wi-Fi
.\start.cmd -OnDemand  stop when there's nothing to do (see below)
```

Press **Start production** once. The choice is remembered.

**It's always on.** Once started, Windows Task Scheduler ("Creator Studio") starts it, minimized, whenever you sign in,
and every 10 minutes starts it again if it has stopped. While a video is being made or uploaded the computer doesn't go
to sleep (closing the lid still does; it carries on where it left off when you open it). To stop the automatic start:
`.venv\Scripts\python -m studio keep-on --off`.

With `-OnDemand` it runs only when there's work instead: when no video is being made or uploaded, nothing is due within
the hour, no Creator OS run (Fatal Flaws included) is in progress, and the dashboard has been closed for 10 minutes, it
books its next start with Windows (waking the computer if it can) and stops. Videos are made one at a time across
all four channels, so a Fatal Flaws render and a studio render never compete for the processor.

**Fatal Flaws** is made in Creator OS exactly as before: its own research, look and approval, at http://127.0.0.1:8000.
The dashboard shows it as a fourth channel, read from Creator OS with GET requests only, and has no button that
changes it. The studio's three channels can never upload to it.

## The front page

One page for all four channels:

- **The numbers**: videos in production, finished videos waiting for you to upload, the ones that need you (a Private
  upload to review, or a Fatal Flaws video to approve in Creator OS), how many are on YouTube and how many of those are
  public, the queued topics, and failures. Each number is also a filter.
- **A card per channel**: how many it has in production, to upload, needing you and on YouTube, a strip of the nine
  stages with how many videos sit at each, and when its YouTube page was last read. Click a card to see only that
  channel.
- **To upload**: every finished video waiting for you, channel by channel (see "Uploading by hand" below).
- **Videos**: every video in one list, the most urgent first: failed, to upload, needs you, in production, not in
  production, on YouTube. Each row shows the channel, the title, the nine stages, where it is, and links to watch it on YouTube with its
  privacy (Private, Unlisted, Public). Open a row for its details, YouTube Studio links and buttons. Filter by status,
  channel or stage, or search titles; the filters stay while the page refreshes, and the address keeps them, so a
  filtered view can be bookmarked. Queued topics are left out of "All videos" and have a filter of their own.

The same data is at `GET /api/overview` as JSON.

**What's already on YouTube.** The page also reads each channel's own YouTube page, so videos you uploaded by hand,
or before the studio existed, show with their links. A connected channel (`python -m studio connect <slug>`) is read
through YouTube's API with its own sign-in: every upload, private and unlisted ones too, for about 3 quota units a look.
Any other channel, Fatal Flaws included, is read from its public feed: public videos only, the latest 15. Its channel id
comes from the channel's profile (`youtube.channel_id: UC…`), its sign-in, Creator OS (a GET request, for Fatal Flaws)
or its public page. The studio never uses a Fatal Flaws sign-in. The pages are read again every half hour while the
dashboard is open, and at once with **Check YouTube now**. A video the studio already knows isn't listed twice; it
takes the privacy YouTube reports now.

## Uploading by hand

This is the default: Settings has "I upload finished videos to YouTube myself". A finished video then goes to the
front page's **To upload** list instead of being uploaded, and it doesn't hold up its channel: the next video starts
on the channel's schedule. Each entry lists the files (video, Short, thumbnails, captions) and the title, description
and tags written for it, with Copy buttons.

When it's on YouTube, press **Mark as uploaded**. Paste its link if you like (watch, Shorts, youtu.be or YouTube Studio
links all work), and the video moves to the list with it; the link can also be added later. **It isn't uploaded after
all** puts it back. A tick frees the video's working files, as an upload by the queue does. If a video on the channel
has exactly the same title, the entry says so and fills in its link, but only your tick moves it. Fatal Flaws videos
finished in Creator OS but not uploaded are listed too; their ticks are kept in the studio and never sent to Creator OS.

Turn the setting off to have the queue upload finished videos itself, as Private, to connected channels (below).

| Stage | Where |
|---|---|
| Research, Fact-check, Script | Creator OS, through your Claude or ChatGPT plan |
| Voice, Visuals, Render, Thumbnail, Package | the studio, on this computer |
| Upload | you, by hand (the default); or the queue, always Private |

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
| `cadence.per_week` | how many new videos to start a week (at most 14; every profile is at 14) |
| `cadence.max_waiting_review` | stop starting new ones while this many finished videos wait for you, whether on YouTube for review or on the To upload list (at most 50) |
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

## Uploads by the queue

Only when uploading by hand is off. Always Private, with nothing scheduled, and only to the channel the story belongs to; the channel is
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

## Disk space

When a video and its Short are uploaded, the working files used to make them (animated scene clips, voice parts and
full-size scene pictures) are deleted. The video, the Short, captions, thumbnail and small scene previews stay. Making it
again recreates the working files identically, so the video doesn't change.

## Costs

Paid calls are off, and Creator OS's daily and monthly caps (`CREATOR_OS_DAILY_BUDGET_USD`,
`CREATOR_OS_MONTHLY_BUDGET_USD`) still apply. The queue always asks for the free visuals, so it never rents a GPU.
Research and scripts count against your Claude or ChatGPT plan's usage limits.

## Who can open the dashboard

Only this computer, unless you start with `-Phone`. Then other devices on your Wi-Fi need the private link,
which holds an access key kept in `studio.env`. Don't share the link. To change the key, delete the
`STUDIO_ACCESS_KEY` line and start again.
