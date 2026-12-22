# Game review question bank

## How to run it
- One request per screen: screenshot(s) ≥1080 px in state + minimal calibrated DOM facts + a one-line legend. Image tokens are billed once per request, so pack the focused subset for that screen into one call. Ask only questions with a clear answer on this screen; observable defect and clarity checks beat broad taste prompts.
- One judgment per question. Noul = yes/no; Score = ladder with observable signals; Choice = pick from options you write; Compare = A vs B in state.
- Every Choice: ask in reversed order too on a sample; report margins (2-option bar 1.5, else 2.0).
- Anything code can measure (links, counts, sizes, timings, overlaps) is a code check, not a Jev question.
- State the requester's intent in the state, never swapped for an easier proxy, plus the players' expectations.
- Before reporting any question's result across screens, ask it on one known positive and one known negative screen (`references/images.md`, "Validate every question"). A question that reads low everywhere may be blind. Validated on Gemini: "top of screen shows a chart before prose" (0.80 to 0.84 against 0.04 to 0.15). Failed: colour meaning (red and green used for rise and fall only) and "every rank names its population": make both code checks.
- Before/after pairs (section B) go through `scripts/visual_compare.py`: four-way asks plus the identical-image floor (`references/hill-climbing.md`, "Keep rule"). Spacing-only changes read at the floor; decide those from measurements.
- Ask Score ladders one screen per request: a screen scored beside a broken one dropped 0.2 to 0.8.

## What to ask

| Unit | State | Cover |
|---|---|---|
| Screen | screenshot, DOM facts, term list | purpose and next step clear, main action prominent, number context, information overload (Score 0-3), way back, stakes and progress shown, one Noul per defect kind (cut off, overlap, blank panel, error text, broken image, debug text) |
| Screen vs house style | 2 house-style screens in state | buttons, colours, type, spacing, icons, same thing named differently |
| Key action | before/after pair | result obvious, good or bad outcome readable, feedback strength (none, state change, highlight, celebration), best juice addition (Choice with "none needed") |
| Flow | numbered images, clicks, time, retries | unnecessary step, step to cut (Choice), pacing, clear payoff |
| Session | coverage table, timings, per-screen scores | biggest reason to quit in the first 10 minutes, weakest section, variety, difficulty curve |

Fun ladder that works: 0 stakes not shown, 1 stakes shown, 2 consequences of choices shown, 3 anticipation and payoff.
Pair accessibility Nouls with measured contrast, text px, and tap size.

## E. Code checks (not Jev)
- Every link/button clicked: status, console errors, dead/no-op clicks, route rendered.
- Coverage: sections reached vs full route list, clicks from home.
- Term list: nav labels, headings, buttons across screens; near-duplicates.
- Measured: tap sizes, contrast ratios, overlaps (bounding boxes), load times, layout shift.
- Dead ends: screens with no way forward/back.

## Report
Per screen: all scores in one table row. Then: release blockers, top fun ideas, top juice ideas, consistency list, broken links, coverage gaps. Each finding: screenshot path + the decisive number + margin.
