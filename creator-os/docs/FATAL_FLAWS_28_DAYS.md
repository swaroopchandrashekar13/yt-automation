# Fatal Flaws • Four weeks to earn repeat viewers

**Decision on 22 December 2026** · Run the first 28 days organically. Keep the channel name and English narration. Test a recognizable recurring game called **Spot the Flaw**. A viewer gets a drawing, makes a prediction, and sees the failure unfold. Every Short resolves its own question. The invitation to subscribe promises another puzzle they can solve.

[Open the seven-day scorecard](fatal-flaws-scorecard.html) · [Studio Content](https://studio.youtube.com/channel/UCdamncuWUXoPdnPfo6QncqQ/analytics/hub_content) · [Channel](https://www.youtube.com/@fatalflawsdocs)

## The evidence behind the decision

| Measurement | Observation | What to do |
|---|---|---|
| Live API snapshot on Dec 22 | 6 subscribers, 10,104 channel views. 51 public Shorts and 26 public episodes. The median Short has 21 lifetime views. The five biggest account for 5,556 of 10,060 summed Short views, about 55%. | Track the median at equal age as well as totals. Upload ages differ and channel and video counters refresh separately. |
| Studio, Nov 23–Dec 20 | 9.7K Shorts views, 3.5K engaged, 46 likes, +2 net subscribers, 97.2% of traffic from the Shorts feed. 35.8% stayed, 64.2% swiped. | Roughly 0.57 net subscribers per 1,000 engaged views. Get the viewer solving something in frame one. |
| Previous Studio window, Nov 22–Dec 19 | 6.6K Shorts views, 3K engaged, 47.2% stayed, +1 net subscriber. | These windows share 27 days. The latest burst added reach but the aggregate stay rate fell 11.4 percentage points. Neither window covers Oroville. |
| Studio, Nov 23–Dec 20 | Episodes had 95 views, about 1,500 thumbnail impressions, 0.6% CTR, 1m 07s average view duration. Studio attributes 49.5% of episode views to the Shorts feed. | Fix the opening and packaging. That traffic share is neither a link click rate nor proof of lift. The small counts, reporting differences and any owner checks make causal claims unsafe. |
| Video-level Analytics API through Dec 19 | Vajont and Malpasset’s outlet got 2,796 views combined and zero attributed subscriber gains. Challenger’s [decision](https://youtube.com/shorts/6d61h6wtmvA) got 1,002 views, 67.5% average viewed and one gain. [Teton](https://youtube.com/shorts/a5dZgxyWh8U) got one gain and one loss. | Decisions merit a test. Two subscription events cannot establish a winning format. Per-video attributed gains exclude some channel-level subscriptions. |
| Same API, geographic rows for the Shorts catalog | India had 2,194 views and 51.8% average viewed. The US had 1,273 and 64.2%. | Keep the English track, large labels and readable captions. Track both markets separately before spending on localization. Topic mix also matters. |

The owner-only source is the [Studio dashboard](https://studio.youtube.com/channel/UCdamncuWUXoPdnPfo6QncqQ/analytics/hub_content). A local API snapshot is in `backend/data/research/fatal_flaws_review_20261222.json`. The [content metrics guide](https://support.google.com/youtube/answer/12220281?hl=en) explains views and engaged views. Use Studio’s stay rate directly. Do not reconstruct it by dividing the two view counts.

## What broke in the release

Seven videos went public in 5m 58s on Dec 21. Oroville Parts 1, 2 and 3 appeared at 21:07:14, 21:07:26 and 21:07:31 IST. The [episode](https://youtu.be/kywZXr2SIhU) appeared at 21:08:10. The first two endings promise another part tomorrow. Part 1 asks when the cracks first appeared. Part 2 switches to a 2005 warning about a different spillway. Part 3 says the full story is linked. Studio showed no Related video for any of the five new Shorts.

I saved and checked the fields on Dec 22 for Oroville [1](https://youtube.com/shorts/x6cJxkBFrQ8), [2](https://youtube.com/shorts/KFS2qA1ekck), [3](https://youtube.com/shorts/36lPUMpaaZM) and both Banqiao Shorts [about the breach](https://youtube.com/shorts/WNYb1Z59am0) and [about the warning](https://youtube.com/shorts/YGQo7iKErsg) pointing to their respective documentaries, including [Banqiao](https://youtu.be/aWnkuQhoyCE). At the pre-edit snapshot the Oroville Shorts had 104, 44 and 86 views, the episode one. Recheck on Dec 29 and Jan 5. No per-viewer sequence or conversion rate can be inferred from these counts.

**Release procedure for this test**

1. The current publisher in `backend/creator_os/agents/distribution.py` passes one publication time to all selected videos. The generated release plan is advisory. Stage a batch privately and schedule each item separately in Studio after approval. Keep a primary editor responsible for checking every scheduled time. YouTube [warns about bulk notifications](https://support.google.com/youtube/answer/7389684?hl=en). There is no evidence a feed penalty caused these results.
2. Release a new episode on Monday before its Shorts. If the episode is late, slide its Shorts with it. Set and save the [Related video](https://support.google.com/youtube/answer/14075157?hl=en) while each Short is staged, once the episode is public. Confirm the exact saved title and then the player link under the handle once live. A comment URL cannot replace it.
3. Before rendering, override the existing numbered title and “tomorrow” ending in the production brief and review the final audio and captions. The current engineer’s cut enforces those in `episode.py`. Until the format is updated, use standalone Short plans with hand-written endings. No automatic schedule or template change is active from this review.
4. For the next pipeline revision, store separate dates and target episode IDs, flag collisions across runs, and show link verification as an outstanding Studio task until checked. Test a missed release, a re-run, a wrong target, and a script promising a different next question. Never silently change owner-selected visibility or dates.
5. Feature a **Start here** playlist on the channel home page with Oroville, Vajont and Hyatt. Use the last 15 seconds of each full episode for one relevant next story. Keep one playlist for the recurring Shorts format. On Fridays use a community image poll showing the two choices for Sunday. Answer real questions and turn one recurring misconception into next week’s diagram.

## The production brief

**Viewer promise** — “Can you spot what fails before it happens?” The episode is the investigation. A Short gives a complete small discovery. [YouTube’s audience guidance](https://support.google.com/youtube/answer/13615784?hl=en) supports recurring formats on subjects viewers already enjoy.

- **First second** — Show the cracked slab, hanging walkway or suspect joint at phone size. Two plausible choices, one short line of text. No logo animation, date card, episode number or spoken recap.
- **Seconds 1–6** — Let the viewer pick. Reveal the answer with movement on the same drawing. Avoid swapping to a full-screen text slide while a mechanism is being explained.
- **Seconds 6–19** — Trace the pressure or force through the structure. Keep a consistent color for the force, another for the weak point. Use one verified record or observation. Distinguish an illustrative reconstruction from an actual photograph.
- **Final 3–5 seconds** — Hold the solved diagram on screen. Use exactly one ending from the calendar. Keep paired Shorts around 22–28 seconds. Match narration, music, caption style and total length. Every viewer should understand it muted.
- **Episode opening** — Show the contradiction in the first five seconds. By second 15 compare the two explanations, by second 30 demonstrate one. Aim for 6–9 minutes only when the evidence supports it. Review the first 30 seconds with a new viewer before rendering the rest.

### Record this first • Why Oroville Cracked So Early

> When did Oroville’s spillway start cracking? Almost as soon as it was built. Look at the diagonal lines. They follow drains under the floor. Above each drain, the concrete was thinner. Cracks gave water a way underneath, where pressure could lift a slab. Subscribe for the next hidden flaw.

Show a split view of the slab surface and drain cross-section. Let the drain lines line up with the crack pattern. End on the lifted slab. This answers the loose end from Part 1. Use the [forensic report coverage](https://www.capradio.org/articles/2018/01/05/oroville-spillway-final-report-50-years-of-inadequate-action/) and [ASDSO case study](https://damfailures.org/case-study/oroville-dam-california-2017). Verify the detailed drawing against the report before recording.

## Four-week calendar

Proposed dates in IST, all at 20:30 to hold time constant. No slot is booked. **A** closes with “Subscribe for the next hidden flaw.” **B** ends with a topic-specific discovery of similar length and no ask. **C** is a separate decision story. Show the actual outcome, then point to a specific scene in the linked episode. Keep the link on all three. Use the title question as the opening idea, with the event name in the title or visible immediately in the picture.

| Week and episode | Tuesday | Thursday | Sunday |
|---|---|---|---|
| Dec 28 • [Oroville, existing](https://youtu.be/kywZXr2SIhU) | Dec 29 · A · When did Oroville start cracking? Reveal the drain pattern. | Dec 31 · B · Why bury a wall downhill? Animate erosion moving back toward the crest and meeting the cutoff wall. | Jan 3 · C · Which spillway could they control? Compare both routes in one overhead view. Point to the operator decision. |
| Jan 4 • [Hyatt, existing](https://youtu.be/8eYZsgEY8zk) | Jan 5 · B · Which walkway carried both floors? Color the load paths. | Jan 7 · A · Same walkways, different rods. Which connection takes twice the load? Swap one detail. | Jan 10 · C · Would restoring the original rod alone have made it safe? Show the original connection’s inadequate capacity too. [NBS investigation](https://nvlpubs.nist.gov/nistpubs/Legacy/IR/nbsir82-2465A.pdf) |
| Jan 11 • New • [St. Francis Dam](https://damfailures.org/case-study/st-francis-dam-california-1928) | Jan 12 · B · Where did the water go under this dam? Trace seepage through the foundation. | Jan 14 · A · Can you spot the old landslide? Reveal the east side of the valley. | Jan 17 · C · Would you inspect the wall or the hillside first? Use a documented reconstruction and name the uncertainty about the sequence. |
| Jan 18 • New • [I-35W bridge](https://www.ntsb.gov/investigations/Pages/HWY07MH024.aspx) | Jan 19 · A · Which steel plate joined these beams? Zoom into U10 and show the inadequate capacity. | Jan 21 · B · Why did the weight of the bridge change? Stack the added permanent loads. | Jan 24 · C · Where would you put the construction material? Show concentrated loads alongside traffic, prior changes and the design error. |

Prepare sources and rights checks for both new topics in week one. The calendar is an editorial proposal, not a finding about any historical decision. Avoid implying individual blame beyond the investigation. On Jan 25 review channel totals, then on Jan 31 or later finish the last seven-day comparison after reporting catches up.

## Long-form tests to run first

Use the original as control. Run one alternative per eligible full video with [Studio’s test tool](https://support.google.com/youtube/answer/16391400?hl=en). Let Studio judge watch time. Low traffic may leave tests inconclusive. Record impressions and CTR by Browse, Suggested and Search, plus first-30-second retention where available. Leave the Shorts out of this title test.

| Existing film | Alternate title | Thumbnail concept |
|---|---|---|
| [Vajont](https://youtu.be/uS53TSRMxJw) | How Did Vajont Flood If the Dam Held? | An intact arch and water overtopping it. **DAM STILL STANDING**. [Case study](https://damfailures.org/case-study/vajont-dam-italy-1963) |
| [Oroville](https://youtu.be/kywZXr2SIhU) | Why Did Oroville Send More Water Down a Broken Spillway? | Replace the current hillside image with the existing broken slab option **WATER UNDER THE FLOOR**. One large hole, gate visible. |
| [Hyatt](https://youtu.be/8eYZsgEY8zk) | Why Did One Hyatt Walkway Have to Hold Two? | Two bright walkways hanging from one highlighted connection. **DOUBLE LOAD**. |

If raw CTR rises while watch time per impression falls, check whether the opening delivers the thumbnail promise. Do not declare a winner from a handful of clicks.

## Free first, paid only against a measured problem

These are proposed spend limits in INR, not market quotes. The plans are alternatives. No purchases, ads or billing changes are authorized by this plan.

| Option | What the money buys | Rule for continuing |
|---|---|---|
| **₹0 incremental • recommended** | Current renderer and Kokoro voice, original diagrams, manual Studio scheduling and links, Studio analytics and title tests where available. Weekly polls. Invite a civil engineer to critique one drawing with permission before sharing. | Complete four weeks. Spend more editing time on the first six seconds and less on repeated nondescript title cards. |
| **Up to ₹1,500 once • design** | If thumbnails still attract under 1% of at least 1,000 comparable organic impressions, request one custom concept with reusable source files and usage rights. Test on the most exposed episode against the existing art. | Keep only if Studio favors watch time. An inconclusive result provides no case for a recurring design bill. |
| **Voice trial • optional alternative** | First compare owner narration with Kokoro privately on the same 25-second clip. Ask five target viewers to explain what failed and rate clarity. If voice is consistently a problem, [ElevenLabs Starter](https://elevenlabs.io/pricing) listed a regular US$6 monthly price with a commercial license when checked. Verify local price, tax and credits before purchase. | Try one month only if at least three people flag narration. Keep if comprehension and matched video retention improve. Skip paid keyword or SEO subscriptions for now. |
| **Up to ₹2,000 total • later audience test** | After two separate Shorts each reach 500 engaged views, 50% stayed, 70% average viewed and at least one subscriber gain, test one proven clip for 10 days. Use [Promote Audience Growth](https://support.google.com/youtube/answer/12199105?hl=en) if follow-on reporting is available, or [Google Ads Demand Gen](https://support.google.com/google-ads/answer/12301500?hl=en) with a linked channel and follow-on views as the goal. Pick one route and one English-speaking market based on organic depth. | Choose an experimental ceiling of ₹50 per follow-on view. After attribution settles, ₹2,000 requires at least 40 follow-on views. With no measurable follow-ons or too little data, stop. No automatic top-up. |

Follow-on views can include another play of the same video. They do not prove return on a later day or a different episode watched. Keep organic and ad-attributed results separate. [YouTube explains](https://support.google.com/youtube/answer/12199105?hl=en) that ad campaign subscribers and ad watch hours do not qualify toward Partner Program thresholds, and promotions do not lift organic recommendations directly. Avoid paid subscriber packages, engagement exchanges and guaranteed-view sellers.

## How we decide

**28-day channel targets, Dec 28–Jan 24** • Aim for 12K organic Shorts views, 5K engaged views, at least 5 net Shorts subscribers, and 150 episode views. At a starting count of six, a channel goal of 12 requires six net additions. Record the actual opening count on Dec 28. These are stretch goals and screening rules, not forecasts or platform benchmarks.

**Release review** • At 24 hours check publication, correct link and obvious playback issues. At 72 hours flag high swipe or a sharp early retention drop. Compare results after each upload’s first seven public days, using the same age and traffic source. Use the same reporting timezone. Keep zeros, leave unavailable fields blank, and backfill after Analytics catches up.

- If stayed-to-watch remains below 40% across three Shorts with meaningful exposure, replace the first frame and opening, then run a fresh set. At 50% stayed but under 60% average viewed, shorten the explanation and remove the recap. Aim for 70% average viewed on these 22–28 second tests.
- Compare A and B by **1,000 × total attributed subscriber gains ÷ total engaged views**. Use net channel subscriber change separately. Compare pooled rates and pair-by-pair direction. Do not average per-Short rates. C is exploratory and excluded from A/B. Different topics and audience samples make this directional.
- Require four complete pairs, at least 1,000 engaged views per arm and six combined gains before choosing. Favor A only if it wins at least three pairs, has the higher pooled rate and gives up no more than five percentage points of median viewing depth. Otherwise keep testing, with no claim of statistical significance.
- If high retention brings few subscriptions, test a more specific repeat promise on the next cycle. If the episode gets clicks and loses viewers early, rework the first 30 seconds. If exposure is thin, report uncertainty. Never delete underperforming tests just to improve the average.
- Compare Shorts-feed views of each parent for seven days before and after linking. Log any simultaneous title changes. Recheck returning viewers and viewers across formats in Studio after 28 days. Report suppressed metrics as unavailable. A view of a Short and a view of a parent are separate observations.
