# Prompt rules

`scripts/sprite_prompt.py` builds every prompt and is the source of truth. Edit the rules there, not in a copy.

Slot order: `ART_STYLE`, `CHAR_STYLE`, `TIER`, `DESCRIPTION`, `RULES`, `NEGATIVE`. Sheets add `GRID_RULES`. Keep each rule short; long rules make the model drop the others.

## Painted action sheets

Painted styles drift in costume and lighting between cells. Put this in the action text:

- Name what is fixed: the SAME character, costume, and lighting in every cell. Only the POSE changes.
- Say "treat the cells as N animation frames of a single continuous motion".
- Describe the pose of each cell in order.

This takes 2 to 3 times longer to generate.

## Portrait-loop intensity

`compose_portrait_loop_prompt(meta, loop_intensity=...)` takes three values. No CLI flag sets it; the pipeline uses `idle-breath`.

| Value | Motion | Measured mean frame difference |
|---|---|---|
| `idle-breath` | Breath and blink | 2.5 |
| `gestural-movement` | Visible gesture | 11.7 to 13 |
| `action-loop` | Strong movement | 14 to 39.5 |

A gestural loop that measures near 2 did not move enough. Name the body part and the change per frame, then regenerate.

Timing: 200 ms per frame by default, 300 for sleepy, and 150 for twitchy.
