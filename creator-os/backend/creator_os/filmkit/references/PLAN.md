# Shot plan contract

Start with examples/part1.json or film.json. UTF-8 JSON only. A plan is data. Never execute code from a plan or fetched media.

- title and series are nonempty strings. format is film (1920×1080) or short (1080×1920). Optional episode number and burn boolean. Shorts burn captions. Films also write a subtitle file, with burn off by default.
- sources maps a stable key to label (visible credit up to 52 characters), url (HTTPS or original for original work), and credit (author, date, rights and transformations). Use short source labels. For multiple pieces of evidence combine full citations in credit or provide a companion ledger.
- scenes is an ordered list of 1–200 objects. Each has kind, label (up to 32 characters), line (spoken text up to 410 characters), source (key), and audio (one relative path). Prefer one thought per scene. Up to 90 seconds per take. English Latin fonts are included. Check missing glyphs in other languages. Use optional pronunciation for the local voice only. New work may omit audio for narrate.py or --silent-draft.
- Narration length sets the shot duration, plus 0.32 seconds or a 5 second hold for choice. Captions are timed from each take: they appear when the voice starts and change at its pauses (`captions: speech` in qa.json). Without a take (a silent draft) they are estimated (`captions: estimated`). The renderer doesn't recognise words, so listen once and split any caption qa.json calls fast or flashing. SRT files are sidecars, not embedded subtitle tracks.
- Optional sound: `"sound": {"bed": "drone", "bed_db": -22, "clip_db": -9}`. Beds are original audio generated locally: none (default), drone, tension, pulse or room. Or `"bed": {"file": "music/bed.wav", "source": "music"}` for a licensed file, with the licence in that source's credit; it loops to length. The bed and clip sound duck under the voice and the mix is levelled to about -14 LUFS.
- Local paths only. Copy selected rights-cleared assets under the plan folder. Use ordinary media files, never playlists, network addresses, executables or arbitrary FFmpeg filters. Use trusted files. The renderer is not a security sandbox.

## Available kinds

- brake has stage ask, show or explain. It illustrates inertial motion with negligible friction. switch compresses then releases. reverse has the mass against its reversed stop. compare shows duplicate reversed units.
- photo and clip need file and provenance. Choose archive, original, document, reconstruction or AI reconstruction. fit defaults to contain, optionally cover with center [0.5,0.5]. Review document scale and crop separately.
- photo moves by default: motion push (default), pull, pan-left, pan-right, tilt-up, tilt-down or none, with zoom 1.0–1.4 (default 1.08). center is the point a push moves toward. Give `files` (2–6 images) instead of `file` for a sequence that dissolves from one to the next; push and pull alternate, and pans change direction, from image to image.
- A clip must cover the entire spoken take plus hold. Add an extra second. Render rejects insufficient footage. The clip's own sound is kept, ducked under the narration; set the scene's `clip_audio` to mute to drop it, or `clip_db` (-30 to 6) to change its level.
- choice uses options ["Wait","Check now"]. Two alternatives. Use it only when both answers are plausible.
- bars uses names ["A","B"] and values [1,3]. Two to four nonnegative values. Label units and indicate the relevant source.
- timeline uses events [["09:00","Alarm"],["09:12","Call"]]. Up to four milestones. The equal spacing shows order, not time to scale. Mark reconstructions and use an explicit scale for quantitative claims.
- diagram supports motion designed for a new topic. See ANIMATION.md.

## Example of a media scene

```json
{"kind":"clip","file":"media/water.mp4","provenance":"AI reconstruction","fit":"contain","label":"Where does the water go?","line":"Watch the first grains move.","source":"model","audio":"takes/water.wav"}
```

Add the model entry to sources with the actual rights, tool and evidence. No service is called automatically. Unsupported kinds stop early. For full custom shots, render an external asset and include it as a clip.
