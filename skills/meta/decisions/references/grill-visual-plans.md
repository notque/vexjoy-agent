# Grill a visual goal with images

When the plan or artifact has a visual goal ("looks like the reference", "reads clearly on mobile", "feels like a real broadcast"), put pictures in the state. Shared API, limits, token cost, and routing: [images.md](images.md). Image judgments are never the only gate.

## Require these in the state

| Item | Form |
|---|---|
| Rendered candidate | `JevImage` of the real output at the size a user sees |
| Reference | `JevImage` of the target, with the user's rating in text beside it |
| Measured numbers | Text: widths, ratios, timings |
| User's intent | Stated plainly, not swapped for an easier proxy |

If the artifact has no rendered candidate or no reference, that is the first finding. Report it as a gap and stop asking visual questions until both exist.

## Screenshots: `grill-decisions.py --image`; custom batteries: `jev_transport`

`scripts/grill-decisions.py --image/--images-dir` judges screenshots with a question battery (see `grill.md`, Images and screenshots). For a candidate-versus-reference battery with custom state, write the questions yourself and call `jev_transport.evaluate` (it follows the decisions provider: Gemini first, Jev second). Keep the images in `state` so the request bills them once.

Load images with `JevImage(path)` from `jev_images`.

- One trait per question, with a separate "anything worse" Noul.
- A Noul in 0.4-0.6 means the question or the picture is wrong. Crop to the area in doubt and ask again.
- Capture sizes: [design-images.md](design-images.md). Two images at 1280 x 800 cost about 5,400 tokens; accept that rather than shrinking.
