# yt-automation (the studio)

Renders faceless documentary videos for The Unseen Years, Hard Light and Fortune and Folly from
`projects/<id>/story.yaml`, using the channel profiles in `channels/`. Research, fact-checking and
script drafting happen in Creator OS (`../ai-creator-os`); see STUDIO.md and WINDOWS.md.

## Rules that always hold
- Uploads are always Private. Never change that, and never publish from here.
- Never make or upload anything for Fatal Flaws (@fatalflawsdocs) from the studio; it's blocked in
  `studio/config.py` on purpose. Creator OS handles Fatal Flaws on its own.
- Every fact in a story needs a source in its `sources` list. Never add an unsourced claim.
- Never commit `secrets/`, `studio.env` or anything in `analytics/`.

## Tests
`.venv\Scripts\python -m pytest -q` on Windows (`python -m pytest -q` elsewhere). The full suite
includes a render per channel.

## Growth tools (vidIQ, TubeAlfred, YouTube Analytics and Social Media skills)
Use them through the project skills, in this order of the work. GROWTH_TOOLS.md has the details and
the one-time setup.

| Stage | Skill | Paid credits |
|---|---|---|
| Pick a topic | `/growth-topic` (Creator OS) | free first; vidIQ only for finalists, after a yes |
| Find the angle | `/growth-angle` (Creator OS) | TubeAlfred, a few credits |
| Hook, structure, Short | `/growth-script` (Creator OS) | none |
| Title, thumbnail, tags | `/growth-package <story id>` | none; vidIQ title score only after a yes |
| After publishing | `/growth-review <channel>` | none (Studio CSV exports) |
| Is everything connected? | `/growth-check` | none |

vidIQ has about 120 credits a month on the free plan. Never call a vidIQ tool without telling the user
the cost and getting their yes; `.claude/settings.json` makes every vidIQ and TubeAlfred call ask
first and blocks vidIQ tools that change videos, comments or posts.
