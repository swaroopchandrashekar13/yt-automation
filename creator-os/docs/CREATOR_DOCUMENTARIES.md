# Creator-led documentaries

The creator route is opt-in and uses the existing production graph. Classic, Engineer's Cut and portal projects retain their original script flows. Run the following commands from backend with the project environment active.

## Vajont cinematic pilot

Run these from backend. The cinema book uses the original narration, a revised shot list and two bespoke covers. Use a fresh run for each voice comparison.

```powershell
python -m creator_os.cli prepare-cut ../seed/documentaries/vajont-cinema.json
python -m creator_os.cli estimate-elevenlabs ../seed/documentaries/vajont-cinema.json
```

The estimate counts script characters locally. The render commands below use the ID and digest from the reviewed run. Pick one per run.

```powershell
python -m creator_os.cli render-cut RUN_ID --approve-digest DIGEST --voice kokoro
python -m creator_os.cli render-cut RUN_ID --approve-digest DIGEST --voice elevenlabs-api --confirm-audio-rights
```

The second command sends each scene and Short to [ElevenLabs](https://elevenlabs.io/docs/api-reference/text-to-speech/convert-with-timestamps). It may spend credits. Confirm the voice and usage rights under your plan. After restarting the updated dashboard and API, save the API key in Settings. Set CREATOR_OS_ELEVENLABS_VOICE_ID and CREATOR_OS_ELEVENLABS_USD_PER_1000_CHARS in the backend environment. Use a conservative USD estimate for the selected plan and model. CREATOR_OS_ELEVENLABS_MODEL defaults to eleven_multilingual_v2. An estimate is not a provider quote. Paid calls require CREATOR_OS_ALLOW_PAID_CALLS and positive daily and monthly USD budgets. These switches affect other providers too. Leave them disabled for local production. Restart after configuration changes.

The API uses character timings to split scenes for mastering. Completed responses are reused on retries within the same run for unchanged narration, model and voice. If a pending marker remains, inspect usage in ElevenLabs before removing that specific marker to retry. A retry could incur a second charge. For already exported audio, use the import route below.

### Direct a new camera pass

```powershell
python -m creator_os.cli direct-cut ../seed/documentaries/vajont-cinema.json --out ../seed/documentaries/vajont-director.json
```

This optional command sends scene narration and permitted shot names through the configured LLM chain. It accepts only a constrained shot list, preserves the script and stops for review. Inspect each scene in the new JSON. The renderer cuts at equal intervals inside a scene. Check that the visual reveal lines up with the spoken answer. The local artwork illustrates concepts and does not simulate inundation. The mountain and dam shots are specific to Vajont.

### Cover test

Start with [IT HELD](https://www.canva.com/d/7jSAOx9BNZaLBoi) and compare [TOO SLOW?](https://www.canva.com/d/mw-zjofD6qhw2qQ). These are illustrations. The local JPEGs are the original artwork used to create the Canva projects. Changes in Canva do not automatically sync. Export revised JPEGs at 1280 × 720, under 2 MB, to seed/documentaries/vajont-art/thumb_a.jpg and thumb_b.jpg before rendering. For another investigation, create its own folder and set cover_art in the book to that folder name.

Keep the title constant during the test. Compare watch time per impression and retention at 30 seconds. A higher click rate with lower watch time per impression can mean the cover promised a different story. If impressions are scarce, record the result as inconclusive. For Shorts, compare stayed-to-watch rate, average percentage viewed and subscribers per thousand engaged views. Start with the ruler puzzle. The clock Short should reveal the two clock speeds before asking viewers to subscribe.

## Start an investigation

```powershell
python -m creator_os.cli prepare-cut ../seed/documentaries/vajont.json
```

Open the returned review.md in the run folder. Check the document links, locators, arithmetic, uncertainty, visual repeats, exact wording, rights and Shorts. Every clip must answer its question. Treat the review as an editorial decision. File checks validate document references, not the truth of an interpretation. Never use a clip of this experiment to infer actual flood depth.

The run waits in awaiting_editorial. The digest identifies the exact book. Change the source book and prepare a fresh run if edits are needed. Each new run has a separate media folder so a recording never overwrites a preview.

```powershell
python -m creator_os.cli render-cut RUN_ID --approve-digest DIGEST --voice kokoro
```

This is the free local preview. It requires the configured Kokoro model and does not fall back to another voice. Use the actual ID and digest printed by prepare-cut. The render uses the normal checkpointed voice, motion graphics, editing, thumbnail, QA, compliance and final review steps. Resume an interrupted render with `python -m creator_os.cli resume RUN_ID`. Review is separate from authorization to upload.

## Replace narration

Prepare a fresh cut for each voice. Copy audio into the new run's recordings folder. No credentials are needed. ElevenLabs support accepts exported audio. The application does not call ElevenLabs, train a voice or check an account's license. Use only authorized recordings with the appropriate rights.

* **Individual takes** — Follow the review.md filenames. scene01_000.wav is the first sentence of the opening. short1_000.wav is the first sentence of Short 1. WAV, FLAC, M4A and MP3 are accepted.
* **Continuous scene or Short** — Provide scene01.wav and scene01.json for the whole opening. With three sentences, the JSON contains two split positions in seconds, for example `[2.35, 6.8]`. Specify one fewer boundary than the number of sentences. A single sentence needs no sidecar. Avoid excess room tone at cuts. The assembler adds a short pause between takes.
* Supply one method per scene and all the Shorts. Missing, conflicting or changed takes stop production. High-pass filtering, light FFT denoising and loudness normalization precede muxing. Check the processed voice against the raw track before release. Captions use actual sentence durations. Individual word highlights are estimated within each sentence.

```powershell
python -m creator_os.cli render-cut RUN_ID --approve-digest DIGEST --voice recorded --confirm-audio-rights
python -m creator_os.cli render-cut OTHER_RUN_ID --approve-digest DIGEST --voice elevenlabs --confirm-audio-rights
```

For the listening test, record the first two scenes in your own voice and compare against the same script in Kokoro or a licensed export. Ask a listener which gap they would measure. Check the pronunciation of Vajont and Longarone. Choose the final voice before recording the rest.

## Book format

Use the pilot as an example. An arbitrary ordered list of scenes replaces fixed section names. Consecutive matching section names form chapters. Each scene has a source key, section, text and renderer visual. Every source requires a title, HTTPS link and location inside the document. A Short consists of a title, three or more lines and an equally long array of zero-based scene indices. Include the opening and final shot. Omit shorts for a documentary alone. Choose at least one thumbnail-capable visual.

The pilot uses the scale_lab renderer. Its 1:200 geometry and time ratio follow the gravity scaling described in the [2024 modelling study](https://pmc.ncbi.nlm.nih.gov/articles/PMC11554770/). The dated cards are original paraphrases. The 725 m crest minus the 700 m reference gives a nominal gap of 25 m, or 12.5 cm on the model. The historical lake stood slightly higher. Under Froude similarity at equal gravity, model time equals full time divided by the square root of the length ratio. The 120-second example is hypothetical. The uniform markers compare elapsed times. The mountain, water and arch drawings are illustrative. No measured slide path or flood simulation is implied.

## Release and measurement

After restarting the updated backend and dashboard, review the final files under Publishing. For a private staging upload leave all dates blank and select Private. For timed public releases enter one distinct local time per video. The API also accepts a schedule object mapping selected video IDs to ISO timestamps with UTC offsets. The CLI accepts this mapping as a JSON file via the approve command's --schedule option. Scheduling is a publication action. It requires explicit approval, public publishing enabled, calibration completed and private-only mode off. Studio is authoritative if dates change outside Creator OS. The validator checks the local publication ledger, not other channels or concurrent external edits.

Schedule the documentary first. Keep enough time to set and verify Related video for each Short in Studio. The publisher writes related_videos.json after upload. No platform link is set by a description URL. Check the player under the channel handle.

Use `python -m creator_os.cli analytics` to retrieve the latest rolling snapshots for uploaded videos. Use `python -m creator_os.cli growth` or Analytics in the dashboard to see gains per 1,000 engaged views and available retention points. The retention request starts at 100 engaged views. Compare similar reporting windows, with the separate seven-day scorecard for age-matched tests. The system does not estimate unavailable subscriber or retention data.

## Checks

```powershell
python -m pytest tests/test_creator_cut.py -q
npm.cmd --prefix ../dashboard run build
```

The audio tests use generated tones. Scheduling tests mock uploads. No YouTube upload, payment or account is required.
