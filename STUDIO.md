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
5. **Animates** each scene with a slow push-in and cross-fades between scenes.
6. **Mixes** narration (and a licensed music bed, if you add one) to YouTube's
   loudness level and burns in captions.
7. **Packages** a thumbnail and the upload details: title, description with
   sources, chapters and the disclosure flag.

It costs nothing to run. No paid service is called.

## Set up (once)

You need Python 3.11 or newer and FFmpeg (ffmpeg.org lists builds for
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

- **Overview** shows what needs you: videos ready for review, in production,
  approved, and ones that need a fix.
- **New story** starts a story from its sources.
- **Edit story** is a text editor with live checks on the right.
- **Preview storyboard** draws every scene in a few seconds, without narration,
  so you can check the look before a full render.
- **Generate** runs the whole pipeline in the background. You can close the
  page; progress is saved.
- **Review**: Approve, Request changes (with a note) or Reject. Approving
  doesn't publish.
- **Settings**: monthly budget (starts at $0), captions on or off, and the
  publishing switch, which needs a second confirmation box.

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
| image | image file in the project folder, plus `<file>.licence.txt` |
| end | channel end card |

Every scene can have `narration`, an optional `speak` line for how the voice
should pronounce it, `fact: true`, and `sources: [ids]`.

## Channels

`channels/*.yaml` holds each channel's name, palette, fonts, motif and voice.
Kokoro voice names start with `a` (American) or `b` (British); change
`voice:` to try another.

## Command line

```
python -m studio list
python -m studio check dyson-trailer
python -m studio storyboard dyson-trailer
python -m studio render dyson-trailer
python -m pytest
```

## Not built yet

- Uploading to YouTube. It needs your channel connected through Google's API,
  and stays behind your approval.
- Script drafting with a writing model (a free local one, or a paid one if you
  approve a budget).
- Licensed stock footage and archive images.
