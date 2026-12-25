# yt-automation

This repository runs Studio and Creator OS together. Start both on Windows with `start.cmd`.
See [Production architecture and rollout](PRODUCTION-PLAN.md) for the migration, tests and Quick Explainer workflow.
The independent TraceForge Portal stays in its own repository.

Creator OS in `creator-os/` owns Fatal Flaws. Studio handles three documentary channels,
The Unseen Years, Fortune and Folly and Hard Light.

- `WINDOWS.md`: setting up both services as one VS Code workspace on Windows, and connecting your channels.
- `PRODUCTION.md`: continuous production: the queue, what each channel's profile sets, uploads and what happens when something fails.
- `STUDIO.md`: how to use the video pipeline, its dashboard and the Private upload stage.
- `studio/`: the pipeline (checks, scenes, narration, captions, assembly, dashboard).
- `channels/`: each channel's profile: look, voice, script style, length, cadence and topic pool.
- `projects/`: sourced story packs, one folder per video.
- `brand/`: logos, profile pictures, banners and the free fonts they use.
- `research/phase-16-validation-report.md`: market research, positioning, risks and plans (16 Dec 2026).

Studio uploads for those three channels are always Private,
and you publish each video yourself in YouTube Studio.
