# The engineer's cut (Fatal Flaws, from 28 Dec 2026)

Growth strategy v2 ("Four channels: subscriber growth strategy v2") moves Fatal Flaws from 4-6 minute videos with two
standalone Shorts to two 12-20 minute episodes a week, each cut into a three-part cliffhanger Shorts series that ends by
handing viewers to the full episode. This is the default for this app's own channel. Studio runs from yt-automation (Hard
Light, The Unseen Years, Fortune and Folly) are not changed.

Switch back for one run with `"episode_format": "classic"` in `POST /api/runs`, or for every run with
`CREATOR_OS_EPISODE_FORMAT=classic`. The format is fixed on a run when it is created, so a settings change never changes a
run that is already under way.

## The episode

1,800 to 3,000 words of narration (12-20 minutes at 150 words a minute), in six parts:

1. **The decisive moment.** The number or decision that made the outcome inevitable, in the first 30 seconds.
2. **The mechanism.** The numbers worked through: a ratio, a margin, a speed, a comparison.
3. **The warnings.** Who saw it coming, what they said, how they were overruled; the last hours.
4. **What would you have done?** The viewer in the decision-maker's place, asked in so many words.
5. **What changed.** The rule, standard or practice that exists because of it.
6. **Sources.** Added by the app from the verified source list, said once and listed on screen.

The quality gate sends a script back (once) if it is short of 1,800 words or over 3,300, the parts are missing or out of
order, there is no figure in the first 75 words, the mechanism has no numbers, or the viewer is asked nothing. Live research
asks for at least 40 facts. Video QA fails a rendered episode under 10 minutes.

## The Shorts series

Three parts (two for a thin story), each 25-35 seconds, posted on three days in a row:

| Part | What it tells | Opens with | Ends with |
|---|---|---|---|
| 1 | What failed and how | A visible action and one answer | A new question, then "Part 2 tomorrow." |
| 2 | A warning or decision | Who noticed what, then a recap | A new question, then "Part 3 tomorrow." |
| 3 | The last hours | The final change and its effect, then a recap | A new question, then "The full story is linked below." |

Titles read "Vajont Dam, Part 2/3: Who Saw the Mountain Moving?". Every part carries the series hashtag (Warned for Years:
Dams is #WarnedForYears; the other series' hashtags in `episode.SERIES` are suggestions) and the order of the series as the
comment to pin. A part that can't be made stops the run, because a missing part breaks the chain.

## Publishing by hand: the release plan

Uploads stay Private until the YouTube API audit, and YouTube has no API for a Short's Related video, so each run writes
`release_plan.md` (and `release_plan` in the episode's metadata) with the days and the steps, on the next Tuesday or Friday
at 8:30 PM IST (`CREATOR_OS_EPISODE_DAYS`, `_TIME`, `_TIMEZONE`):

- Day 1: publish the episode and Part 1; set Part 1's Related video to the episode; pin the comments.
- On days 2 and 3, publish one more Short per day and link it directly to the episode.
- For every Short, open its Studio URL in `related_videos.json`, select the matching episode and verify the link under the handle.

Related video links are set in YouTube Studio on a desktop, need advanced features on the channel, and the target must be
public or unlisted.

## Not built yet

- Your own recorded narration in place of the AI voice (strategy v2 asks for a human voice before the YPP application).
- The teaser Short for the next episode.
- Per-episode diagram specs (for example a load calculation drawn as a diagram).
- Scheduling on the fixed days: the scheduler is off by default and its long-form job runs Monday and Thursday.

## The first episode: Vajont

`seed/knowledge/vajont-dam.json` holds 43 facts from Genevois and Ghirotti (2005), Italy's Civil Protection Department,
ASDSO's case study and Wikipedia, and the three-part series. Before it goes out, check every number against the Italian
parliamentary inquiry and the trial records, as the strategy asks. Make it with
`POST /api/runs {"topic_slug": "vajont-dam"}`.
