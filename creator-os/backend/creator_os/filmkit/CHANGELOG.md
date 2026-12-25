# Changelog

## 1.1.0 (25 December 2026)

- Sound: an original music or ambience bed (drone, tension, pulse or room), generated locally from formulas, or a licensed file. It ducks under the voice. Imported clips now keep their own sound under the narration instead of losing it, with per-scene mute and level.
- Captions: timed from the take itself. Each caption appears when the voice starts and changes at a pause, never over silence. qa.json says how captions were timed and lists fast, flashing, overlapping and overrunning captions with their times.
- Photos: slow camera moves on stills (push, pull, pan, tilt) with smooth sub-pixel motion, and sequences of up to six images that dissolve into each other.
- Skills: all nine rewritten with steps, outputs, checks and stop rules. shorts-series now leads with the rule that every Short opens with what happened and stands alone.
- Tests: 18 (8 new) covering the bed, kept and muted clip sound, caption timing against a test signal, moving stills, photo sequences and caption checks.
- The examples use a bed: drone for the film, pulse for the Shorts.

## 1.0.0

First release.
