# One change the viewer can see

For each mechanism write three sentences. What is normal? What changed? What should the viewer see if that explanation is true? Then storyboard one prediction, one moving test and one comparison. Test it muted on a phone. Use a single warm color for the moving element and a cool color for the reference. Make labels name objects in ordinary language. Add the technical term after the event. Show a real source before or after the analogy.

## AI-directed, local motion

Ask the host model to translate a beat into diagram objects. Use an original example for each new topic. The stage is 1000 by 480, with (0,0) in the upper left. Positions are object centers except arrows, which start at the position. Size is [width,height] for boxes/circles, [maximum width,font size] for labels and [dx,dy] for arrows. Available colors are water, focus, alert, metal and paper. Keys are [normalized time, x, y], in increasing order from 0 to 1. A single position holds. Set ease true for a smooth start and stop. Use linear motion for a constant rate. Check that all object edges stay inside the stage. No code strings are evaluated.

Here is a new scene explaining why a narrowing pipe is easy to misunderstand. In this illustrative, steady incompressible flow the same volume passes each cross-section per second. This is not a pressure prediction. The marker speeds up inside the narrow passage. For an actual lesson add the evidence URL and a second illustrative marker, then check their spacing against the ratio of cross-sectional areas. Avoid implying a particular diameter ratio using only a flat drawing.

```json
{
  "kind":"diagram",
  "label":"Watch the same drop",
  "line":"Follow the yellow dot. It speeds up in the narrow section.",
  "audio":"takes/pipe.wav",
  "source":"flow",
  "items":[
    {"shape":"box","color":"metal","size":[500,190],"keys":[[0,265,240]]},
    {"shape":"box","color":"metal","size":[470,95],"keys":[[0,750,240]]},
    {"shape":"circle","color":"focus","size":[45,45],"keys":[[0,45,240],[0.67,515,240],[1,965,240]]},
    {"shape":"label","color":"paper","size":[280,42],"text":"Wide","keys":[[0,260,85]]},
    {"shape":"label","color":"paper","size":[280,42],"text":"Narrow","keys":[[0,740,85]]}
  ]
}
```

## Generative inserts with an authorized host

The renderer has no network client. If a host video tool is available, request a local clip only after confirming permissions and cost. Otherwise use the diagram workflow. Make a 4–8 second proof before commissioning more footage. Keep a shot log with provider, provenance, prompt, file, verified reference, review outcome and cost. Use a distinct vertical composition.

Prompt pattern

> A clearly illustrative tabletop demonstration of [mechanism]. At the start [specific arrangement]. Only [part] moves, because [cause]. At the end [observable result]. Locked camera at [view], constant scale, soft side light, uncluttered background, one moving part in amber. No lettering, badges, faces, fake documents or invented historical footage. Keep the entire mechanism visible and leave room for subtitles. Output [aspect ratio], at least [seconds] including the final hold.

Inspect the first, contact and last frames. Reject clips with disappearing parts, changing dimensions, reversed direction or visible artifacts. Never rely on generated footage as proof. Use type clip and provenance AI reconstruction. A rendered diagram, footage of a real experiment and a simulation each support different claims.
