---
name: growth-review
description: Review how a channel's published videos did from YouTube Studio exports with the youtube-analytics-skills plugin, and suggest what to make next. Use a week or more after publishing, or when views drop.
argument-hint: "<channel slug> [video or question]"
---

# Review published videos

Arguments: `$ARGUMENTS`.

Data comes from YouTube Studio exports the user downloads (Analytics > Advanced mode > Export,
CSV). Ask them to save them in `analytics/exports/<channel slug>/` (git-ignored). Don't use vidIQ
channel analytics unless the user asks, and say first that it uses credits.

Pick the skill that fits the question:
- overall growth or decline: `youtube-analytics-skills:youtube-channel-scorecard`;
- few impressions or low click-through: `youtube-analytics-skills:youtube-reach-diagnosis`;
- where viewers leave: `youtube-analytics-skills:youtube-audience-retention`;
- which topics to repeat: `youtube-analytics-skills:youtube-content-cohorts`;
- Shorts: `youtube-analytics-skills:youtube-shorts-performance`;
- search vs browse vs suggested: `youtube-analytics-skills:youtube-traffic-source-analysis`;
- a running title or thumbnail test: `youtube-analytics-skills:youtube-packaging-experiments`.

Output: the answer in 2 or 3 lines, then at most 3 next steps, such as a topic to add to
`channels/<slug>.yaml`, a packaging test, or an opening to change in the next script. Edit a channel
file only when the user asks. Save the review to `analytics/reviews/<date>-<channel>.md` (git-ignored).
