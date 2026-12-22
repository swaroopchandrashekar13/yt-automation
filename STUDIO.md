# Studio: the video pipeline

Studio turns a sourced story into a finished, captioned, branded video, then
waits for your review. Nothing is published unless you switch publishing on
in Settings and approve that video.

## What it does

1. **Checks** the story: every factual scene must name a source, quotes need
   the speaker, images and music need a licence note, and the synthetic voice
   is disclosed.
2. **Draws** each scene in the channel's brand (fonts, colours, motif).
3. **Records** narration with Kokoro, a free voice that runs on your computer.
   If Kokoro isn't set up yet, it uses espeak-ng as a rough draft voice.
4. **Times captions** sentence by sentence and writes an .srt file.
5. **Animates** each scene with a slow push-in and the channel's own
   transition between scenes. Unchanged scenes are reused from the last
   render, so a one-scene fix re-renders in a fraction of the time.
6. **Mixes** narration with a music bed to YouTube's loudness level and burns
   in captions. The bed is either a licensed track you add, or an original
   ambient bed the studio generates on your computer in the channel's mood
   (warm, tense or minimal). The music dips automatically under the voice.
7. **Cuts a Short**: a 9:16 vertical version from the story's strongest
   scenes, laid out to stay clear of the Shorts buttons and caption area.
8. **Packages** a thumbnail and the upload details for both videos: title,
   description with sources, chapters and the disclosure flag. Both are
   marked private until you publish.

It costs nothing to run. No paid service is called.

## Set up (once)

On Windows, follow [WINDOWS.md](WINDOWS.md): one script sets up both repos.
Elsewhere you need Python 3.11 or newer and FFmpeg (ffmpeg.org lists builds for
Windows, Mac and Linux).

```
python -m venv .venv
.venv\Scripts\activate          # Windows
source .venv/bin/activate       # Mac or Linux
pip install -r requirements.txt
python -m studio setup          # downloads the free Kokoro voice (about 350 MB)
python -m studio serve
```

Then open http://127.0.0.1:8800.

A graphics card isn't needed. A one-minute video takes about a minute and a
half on a 4-core computer.

## Using the dashboard

- **Production** is the front page: all four channels, and every video with its
  channel, its stage and, once it's on YouTube, links to watch it, including
  videos found on each channel's YouTube page. Finished videos wait in its
  **To upload** list until you upload them and tick them. See
  [PRODUCTION.md](PRODUCTION.md).
- **Stories** lists every story: ready for review, in production, approved, and
  ones that need a fix.
- **New story** starts a story from its sources.
- **Edit story** is a text editor with live checks on the right.
- **Preview storyboard** draws every scene in a few seconds, without narration,
  so you can check the look before a full render.
- **Generate** runs the whole pipeline in the background. You can close the
  page; progress is saved. Renders queue and run one at a time, and the
  page shows each one's place in the queue.
- **Render all waiting** on the Stories page queues every story that has no
  video yet and no problems to fix.
- **Review**: Approve, Request changes (with a note) or Reject. Approving
  doesn't publish.
- **Settings**: monthly budget (starts at $0), captions, Shorts and music on
  or off, a health check of every channel profile, and the publishing
  switch, which needs a second confirmation box.

## Story format

Each story lives in `projects/<id>/story.yaml`. See
`projects/dyson-trailer/story.yaml` for a full example.

| Scene kind | Fields |
|---|---|
| title | title, subtitle |
| chapter | label, title |
| date | value (a year), label |
| stat | value, label (needs a source) |
| text | text shown on screen |
| quote | text, attribution (needs a source) |
| list | title (optional), items: 2 to 5 points |
| compare | title (optional), items: exactly 2, each `{value, label}` (needs a source) |
| milestones | title (optional), items: 2 to 5, each `{value, label}` (needs a source) |
| image | image file in the project folder, plus `<file>.licence.txt` |
| end | channel end card |

Every scene can have `narration`, an optional `speak` line for how the voice
should pronounce it, `fact: true`, `sources: [ids]`, `hold` (extra seconds on
screen, up to 10) and `short: true` to put it in the Short. If no scene is
marked, the Short takes the opening, the closing and the strongest number,
date and quote scenes. A Short can also be written as its own piece: scenes with
`short_only: true`, after all the others, appear only there, and `short_title` is its title.
Stories from the production queue do this. A story can also list `tags`. A misspelled field is
reported by name, so typos don't pass silently.

`tests/fixtures/showcase/story.yaml` uses every scene kind.

## Channels

`channels/*.yaml` holds each channel's name, handle, palette, fonts, motif,
voice, transition (`fade`, `fadeblack`, `dissolve`, `slideleft`, and others
listed in `studio/config.py`), music and Shorts setting, and the layout, length,
cadence, script brief and topic pool described in [PRODUCTION.md](PRODUCTION.md). Kokoro voice names
start with `a` (American) or `b` (British); change `voice:` to try another.

For music, set `generate:` to a mood (`warm`, `tense` or `minimal`) for an
original bed, or `track:` to a file in `assets/music/` with a
`<file>.licence.txt` beside it. A track wins over a generated bed.

Every profile is checked before each render: colours, font files, motif,
transition, voice, music and handle. `python -m studio channels` runs the
same check.

## Episodes and Shorts series (growth strategy v2)

All three channels now make 12-20 minute episodes in six parts, each with a three-part cliffhanger Shorts series, set by
the `episode:` block in `channels/<slug>.yaml`:

- `format: series` (or `classic` for the old 4-11 minute videos with one Short). The script request to Creator OS
  carries the channel's `wedge`, its own words for the six `parts` and its `series` with their hashtags, so each
  channel keeps its own voice. This needs Creator OS with the series cut for studio channels (ai-creator-os PR 10).
- `days`, `time` and `timezone`: when episodes go out (Hard Light Wednesday and Saturday, The Unseen Years Monday and
  Thursday, Fortune and Folly Thursday and Sunday, all 20:30 Asia/Kolkata).

In story.yaml the parts are `short_only` scenes with `part: 1`, `2` or `3`, after the episode's scenes, and a `series:`
block holds the parts' titles ("Story, Part 2/3: Question?"), the series name, its hashtag and the episode's question.
Parts 2 and 3 open on a "PART n OF 3" card with a one-line recap; every part ends on "Part n tomorrow." or "The full story
is linked below."

A render then makes the episode plus `<id>-part1.mp4` to `-part3.mp4` (no single Short), each with its own captions and
`metadata-partN.json` (title, the series hashtag first, the next part, and the order of the series to pin), and
`release_plan.md`, which the dashboard lists with the files to upload:

- Day 1: publish the episode and Part 1; Part 1's Related video is the episode; pin the comments.
- Day 2: publish Part 2, linked to the episode; change Part 1's Related video to Part 2.
- Day 3: publish Part 3, linked to the episode; change Part 2's Related video to Part 3.

YouTube has no API for a Short's Related video, so those links are set by hand in YouTube Studio on a desktop. The channel
needs advanced features, and the linked video must be public or unlisted. `python -m studio upload ID` uploads every
part as Private too (`--only part2` for one).

## Command line

```
python -m studio doctor                       # check tools, voice model, Creator OS, YouTube connections
python -m studio queue [start|stop]           # the production queue
python -m studio list
python -m studio check dyson-trailer
python -m studio storyboard dyson-trailer
python -m studio render dyson-trailer
python -m studio channels                     # check every channel profile
python -m studio render-all --channel the-unseen-years
python -m studio make dyson-trailer           # render, then upload the video and Short as Private
python -m studio make --from-creator-os <run id or pack.json> --channel hard-light
python -m studio connect the-unseen-years     # one YouTube token per channel (see WINDOWS.md)
python -m studio youtube                      # connections and today's quota
python -m studio upload dyson-trailer [--only main|short]
python -m studio uploads [--channel hard-light]
python -m pytest                              # includes a full render per channel
```

## YouTube uploads

Uploads always go up as **Private** with nothing scheduled; that is hard-coded.
Each channel profile has its own token, checked against the profile's handle
before every upload, and Fatal Flaws (@fatalflawsdocs) is blocked in the code.
Made-for-kids and YouTube's altered-content question stay unset unless the story's
`youtube:` block answers them. Setup and the OAuth client steps are in
[WINDOWS.md](WINDOWS.md).

## On your portal

The same dashboard can show on your portal (portal.swaroopchand.in), on its
**YouTube channels** page, behind the portal's sign-in. "Mark as uploaded" and
its undo work there too.

1. On the portal's YouTube channels page, press **Make a sync key**.
2. Copy the two lines it shows into `studio.env`:

   ```
   PORTAL_URL=https://portal.swaroopchand.in
   PORTAL_SYNC_KEY=tfs_...
   ```

3. Restart the studio.

The studio calls the portal about once a minute; the portal never calls this
computer, so nothing here is opened to the internet. It sends what the front
page shows, without file paths or the Creator OS address. Ticks made on the
portal are applied here, exactly like ticks on the studio's own page, the next
time the studio is running; Fatal Flaws ticks stay in the studio only. Remove
the two lines to stop. Details are in `studio/portal_sync.py`.

## One story format for both repos

Creator OS (ai-creator-os) researches and fact-checks; the studio renders. Its
`creator-os export-story` command, or `python -m studio make --from-creator-os`,
turns a Creator OS run or research pack into a studio `story.yaml`. Only verified
facts with a source come across; anything else is dropped and listed at the top
of the file.

## Not built yet

- Publishing from the studio. You publish in YouTube Studio; the studio only
  uploads Private.
- Script drafting with a writing model in the studio itself (Creator OS does this;
  bring its stories over with `make --from-creator-os`).
- Licensed stock footage and archive images.
