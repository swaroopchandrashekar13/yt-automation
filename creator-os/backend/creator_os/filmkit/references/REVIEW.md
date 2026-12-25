# Release review

Use scripts/studio.py audit on an existing master. It decodes both streams, reads dimensions, measures loudness and true peak, and flags long holds and black intervals. An invalid or missing stream stops the check. A successful decode does not grant approval. Review warnings, even if the command exits successfully. A hold may be a deliberate pause.

Report PASS, FIX, NOT CHECKED or NOT APPLICABLE separately for each item. Include timecode, severity, observation and proposed action. Use the following checklist.

1. Scope — inventory the film, each Short, actual masters, thumbnails, descriptions, licenses and captions. Check revisions and playback. Do not transfer a preview verdict to a separate master.
2. Evidence — verify the headline, every material number, the central conclusion and the strongest alternative explanation. Verify dates, time zones, translations, units and whether the illustration is to scale. Call out single-source facts. Distinguish actions available then from hindsight.
3. Voice and sound — listen to the entire master if possible. The bed must sit under the voice, never over it; clip sound must carry nothing unlicensed. Note unreviewed sections. Check first and final syllables, names, pronunciation, phrasing, level jumps and intelligibility on a small speaker. Around −14 LUFS and a true peak near or below −1 dBTP are mixing references, not platform guarantees.
4. Picture — inspect each transition, reveal, diagram extreme and final frame. Read all numbers and labels at phone size. Check animation direction, realistic causality, color-independent cues and correct credit labels. Look for UI collisions on Shorts. Play muted, then listen without looking.
5. Subtitles — qa.json lists fast, flashing, overlapping and overrunning captions with times, and says whether timing followed the voice. Still verify timing against spoken words. Check short trailing cues, captions over faces or important diagrams, bad line breaks, units and accents. Averages can hide individual problems. Burned captions and separate SRTs can duplicate each other in playback.
6. Packaging — compare titles with genuinely different 160-pixel covers. A misleading claim blocks release. Check links exist and chapters match exported times. Avoid an unresolved cliffhanger. The Short should answer its own question. Confirm availability of any promised next episode before release.
7. Permissions — verify music, footage, archival photos, voice, models, generated media and attribution. Identify current disclosure and audience settings for the owner. Mark uncertain rights for review. Never treat an automated check as a copyright or monetization determination.

## Scoring rubric

Optional internal score out of 100. Award points for evidence and accuracy (25), audience comprehension (20), visual causality (15), voice and accessibility (15), hook and payoff (10), packaging consistency (10), and handoff (5). Explain deductions. If an area is unreviewed, state the assessed denominator. Never imply a score predicts views. Unresolved factual errors, unknown rights, broken files or misleading visuals override any numerical score. Report a separate owner decision for publication.

## Feedback loop

Use timeline.json for time offsets. Compare similar formats, lengths and observation windows. Check how the first visual performed, where viewers left and whether a rewatch reflects interest or confusion. Keep one variable per experiment. Changes need enough evidence to distinguish noise from a pattern. Save lessons with case, date and sample size. Never turn one successful structure into a mandatory channel template.
