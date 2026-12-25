# Unified production plan

## Ownership and migration

The production checkout is yt-automation. Studio owns the local queue, portal sync, and the three channel profiles in channels/. Creator OS lives in creator-os/ and owns research, fact checking, the Fatal Flaws workflow and its dashboard. The Portal remains a separate checkout at ../agent-platform. Its endpoints, job payloads and approval rules are unchanged.

The source snapshot comes from ai-creator-os at ffa89256f10b20bf91940894dbccc092b5f8924c. The original checkout retains its history. CI workflows now run from the production root. The renderer comes from the supplied Fatal Flaws Studio 1.1.0 package. Its notices, fonts, plan references and test fixtures live in creator-os/backend/creator_os/filmkit/. The host plugin and its chat commands are unnecessary at runtime.

This laptop uses a copied SQLite snapshot, media, research, models, local credentials and sample files. These stay ignored. Historical logs and serialized checkpoints may mention the old source path. A fresh clone needs local configuration and media. The two database copies do not synchronize. Keep the previous checkout as a backup and run only one scheduler. Reconcile any newer approvals or uploads before restoring a backup.

## Run and roll back

1. From the production root, use the setup instructions in WINDOWS.md. A fresh machine also needs the dashboard build in creator-os/dashboard.
2. Start both services with `start.cmd`. Studio listens on port 8800 and Creator OS on 8000. If an older session is already running, restart it between jobs to pick up the new code.
3. In Creator OS, select **Make a video ? Format ? Quick Explainer**. Start with **Mars Climate Orbiter** for a short curated case. Previously produced topics can trigger duplicate prevention.
4. Leave **Channel default** selected for normal jobs. To use this format for subsequent Fatal Flaws jobs including Portal requests, set `CREATOR_OS_EPISODE_FORMAT=quick_explainer` in creator-os/backend/.env and restart between jobs. Restore `engineers_cut` to roll back. Existing job parameters stay pinned. Keep the current default until editorial review.
5. For the other three channels, Creator OS still stops at the script and Studio renders. Portal uploads require the existing expiring approval for the exact package and private destination. Direct Creator OS publishing retains its own owner controls.

## Production contract

Quick Explainer targets 60?180 seconds with 170?390 words, at least three sections and up to 410 characters per beat. Start with an incident and a concrete question. Explain one mechanism, show evidence and resolve the question. The director can request a choice, sequence, comparison or inertia demonstration. Other scenes use local motion graphics. Quick Explainer disables rented GPU footage. Existing voice, research and subscription settings still apply.

The editor combines verified citations and local audio with the ordered storyboard. The renderer emits a film plan, review MP4, timeline, board, captions, source ledger and QA report. The two default independent Shorts use the same renderer with motion on original panels and burned captions. The normal thumbnail, metadata, registration, compliance and approval stages follow. A draft, preview, failed decode, estimated caption track, black interval or invalid running time blocks release. Caption speed and intentional holds require human review. Speech detection does not verify the words.

For an optional archival image, put the file under the run's evidence/ directory before editing. Key evidence/approved.json by storyboard scene ID. Match the exact narration, one verified fact ID, file hash and rights record. A changed file or line fails validation. A document can specify an excerpt in source pixels [left, top, right, bottom]. The example uses placeholders.

```json
{
  "s0_0": {
    "approved": true, "line": "Exact approved narration.", "fact_id": "f1",
    "file": "scan.png", "sha256": "replace-with-file-sha256",
    "provenance": "document", "label": "Report, page 12",
    "credit": "Author, year, page, crop details", "license": "Verified license",
    "url": "https://example.org/report", "commercial_use": true
  }
}
```

## Validation and remaining rollout

Run the following from the production root in PowerShell. The renderer suite is isolated because its standalone script shares Studio's name.

```powershell
$py = (Resolve-Path .venv/Scripts/python.exe).Path
& $py -m pytest -q tests
Push-Location creator-os/backend
& $py -m pytest -q tests/test_quick.py
& $py creator_os/filmkit/tests/test_studio.py
& $py -m pytest -q tests
Pop-Location
```

For an isolated HD acceptance run, execute the following from the production root. It uses local Kokoro, FFmpeg, FFprobe, a seed pack and the real workflow. It exercises the HTTP API in memory without binding ports, starting a scheduler or requesting an upload. It writes a fresh SQLite database and renders into a new ignored output folder. The check requires one landscape film, two portrait Shorts, audio, captions, a film thumbnail, QA and compliance passes, working dashboard media requests, and an unapproved run awaiting owner review.

```powershell
.venv/Scripts/python.exe creator-os/backend/verify_quick.py
```

To repeat only the dashboard and media checks, append `--check output/quick-hd-<id>` using the verification folder printed at startup.

The reference comparisons use original local voice takes and editor-selected images. From creator-os/backend use `benchmark_films.py` with the migrated fatal-preview assets. The separate `pilot_quick.py` uses the existing Mars research pack, offline citation checks, storyboard, Kokoro voice and still panels. Neither script registers a video or uploads. Their outputs are 640?360 previews at 12 fps.

Before promoting this mode, review captions, citations, document framing, pronunciation and pacing. Make one new HD episode and its Shorts through the complete queue, verify the approval boundary, and record elapsed time and cost. Future work includes scene-level revision controls, automated sourcing with rights review, additional animation templates, and channel-specific rollout after comparison. Portal UI work stays outside this migration.
