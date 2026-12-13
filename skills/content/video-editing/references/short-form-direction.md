# Short films that demonstrate a change

Use the existing video pipeline. Choose a single question that someone seeing
the piece for the first time should be able to answer. Put the answer on
screen long enough to recognize it. Let audio reinforce the picture.

## Choose the evidence

| Purpose | Start with | Direct the change | Validate |
|---|---|---|---|
| Product benefit | A real task and one verified capability | Follow a persistent item through the action to its useful destination. Keep it in roughly the same screen position across the cut. Use a single cue for continuity. | With speech and captions off, can a viewer identify what became easier? Check names, units and dates across shots. |
| Software demonstration | A runnable example, controlled input and baseline capture | Show the smallest relevant edit. Replay both runs with a common clock, framing, origin and scale. Pause where the outputs differ most. | Re-run outside the edit. Check corresponding intermediate values and endpoints against actual output. Keep the executable example with the project. |
| Physical product | An authorized asset and one distinguishing material detail | Establish texture with a moving reflection. Widen into a readable outline with a stable lens. Use contact shadow and edge contrast to show weight. Let the frame settle. | Inspect highlight clipping, edge shimmer, sliding contact and continuity. If a mechanism moves, align its sound with the visible stop. |
| Experiment | Recorded inputs, method and results | Explain one update slowly, then advance through saved states. Hold ranges constant. Use shape and text as well as color to distinguish groups. | Replay from the saved state. Recompute the headline result and confirm evaluation data stayed outside fitting and parameter selection. |

For simulated inputs, identify the example as synthetic and save the seed.
Label concept mockups visibly. Preserve the difference between a working
feature and a proposed one. Obtain real output for claims of execution.
Check captures for notifications, account details, paths, keys and private
tabs before sharing. Keep source media local unless sharing is authorized.

## Build a reproducible edit

Use the brief's platform and duration. For a short social example, a useful
starting point is 12 seconds, 1080 by 1350, H.264 at 24 fps. That gives 288
frames. One possible cut uses frames 0–47 for context, 48–143 for the action,
144–239 for the proof and 240–287 for a readable hold. Adapt these boundaries
to the evidence. Use the product name only when supplied and keep it clear
of the proof. Preserve real elapsed time when speed is the claim.

Keep asset locations, content, labels, aspect ratio, timing, camera settings
and output settings in one editable configuration. Derive frame boundaries
from a single timebase. Capture actual software at repeatable time steps and
draw data graphics from recorded values. Use the project's available tools.
A simple cut can use FFmpeg directly. Keep complex motion in editable
composition or scene source.

## Inspect the delivered encode

With FFmpeg and FFprobe on PATH, generate a small, silent review copy, a contact sheet including endpoints
and a still of the proof. From the skill directory run the following with
the actual evidence time in seconds and a fresh output directory.

```sh
python3 scripts/review_cut.py film.mp4 review --proof 8
```

Watch at normal speed at phone width. Explain the result in one sentence
using only what is visible. Check the sheet for attention jumps, inspect
fast transitions frame by frame and listen again with sound. Refine the
largest distraction and repeat the same check. Verify encoded dimensions,
frame count, duration and audio against the requested target. A generated
sheet alone cannot establish clarity or accuracy.

Deliver the requested master, editable source and configuration, a proof
still and a reproducible render invocation when relevant. Include a run
command for software or experiments. State any unavailable tools, missing
inputs and checks that remain open.
