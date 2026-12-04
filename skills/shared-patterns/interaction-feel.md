# Interaction feel

Eight rules for how software feels to use, from game feel and interaction
design. Apply every rule that fits whenever you build or review a UI, game
screen, form, flow, or any surface a person touches. Skip a rule only when it
plainly doesn't fit the surface, and say which and why in the report.

| # | Rule | Do | Example |
|---|---|---|---|
| 1 | **Coyote time** | Design for how people actually behave, not how the rules say they should. Leave a short grace window after the "deadline" and accept the input a person obviously meant | Undo or recall right after sending an email; a jump that still works a few frames after leaving the ledge |
| 2 | **Hitstop** | At the exact instant something happens, hold for a beat (a pause, a haptic, a sound) so the action is felt | The vibration when a payment succeeds; a short freeze on a big hit |
| 3 | **Impact frame** | Mark the key moment with one frame that looks completely different from the rest | The white flash when taking a screenshot; a red bar only for truly urgent states |
| 4 | **Perceived latency** | People judge speed with their eyes, not a stopwatch. Show visible progress (skeletons, partial content, step names) instead of a blank spinner; at equal wait times, visible progress feels fast and a spinner feels slow | A skeleton list that fills in beats a two-second spinner |
| 5 | **Optimistic UI** | When the outcome is safely predictable, show success at once and quietly roll back with a clear notice if the server disagrees. Never fake success for payments, deletes, or anything irreversible | A like heart lights up on tap; a chat message appears as sent immediately |
| 6 | **Graceful degradation** | When one part fails, drop only that part, with a fallback in its place; the rest of the screen keeps working | The video still plays when recommendations fail to load |
| 7 | **Progressive disclosure** | Show the two or so things most people need first; reveal advanced options only when asked | A simple form with an "Advanced" toggle |
| 8 | **Information scent** | Label things with the words people use for their goal, not your internal categories; they click the label that looks closest to what they want | "Returns and refunds", not "Solutions" |

## Verify before you report

For each changed screen or flow, name which rules apply and how the build
meets them: where the grace window is (1), what marks success (2, 3), what
shows during waits over ~300 ms (4), which actions are optimistic and how they
roll back (5), what happens when each data source fails (6), what is hidden by
default (7), and whether labels use the user's words (8).

Related: `make-the-movie.md` (micro-details around key moments),
`console-game-ui.md` (game screens), `ui-design-judgment.md` (visual craft).
