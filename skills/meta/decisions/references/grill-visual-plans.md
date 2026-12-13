# Grill a visual goal with images

When the plan or artifact has a visual goal ("looks like the reference", "reads clearly on mobile", "feels like a real broadcast"), put pictures in the state. A description of the output lets the decisions model (Gemini Decisions or Jev) judge the description, not the output. Shared API, limits, token cost, and routing: [images.md](images.md). Image judgments are for steering and review. They are never the only gate.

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

```python
from jev_images import JevImage
import jev_transport

state = {"candidate": JevImage("cand.png"), "reference": JevImage("ref.png"),
         "reference_rating": "user: reference is 9 of 10", "measured": {"arm_px": 18}}
questions = {
    "like_reference": {"type": "score", "instructions": "How close is `candidate` to `reference`?", "criteria": LADDER},
    "readable": {"type": "noul", "instructions": "Can every label in `candidate` be read at this size?"},
    "worse": {"type": "noul", "instructions": "Does `candidate` show anything broken, clipped, or missing that `reference` has?"},
}
answers = jev_transport.evaluate(state, questions, timeout=90)["answers"]
```

- One trait per question, with a separate "anything worse" Noul.
- A Noul in 0.4-0.6 means the question or the picture is wrong. Crop to the area in doubt and ask again.
- Send the candidate and reference sharp: at least 1,080 px on the long side (JPEG of about 512 KB to 2 MB is the sweet spot, per a TypeSafe engineer), and mobile captures at `deviceScaleFactor` 2 or more. Two images at 1280 x 800 cost about 5,400 tokens; accept that rather than shrinking. Stay within the per-request budget in `jev-production-lessons.md`.
- Put structured context beside the pictures (measured numbers, the user's intent); a picture alone is the weakest state.
