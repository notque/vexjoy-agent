# Sprite error catalog

## Anti-pattern: Codex Regeneration as a Post-Processing Fix

The raw sheet is ground truth. When the final sheet has blank cells, clipped limbs, or fringe, open the raw first. If the raw looks right, regenerating wastes minutes and hides the bug.

Do instead: check post-processing in this order.

1. Slice pitch (`frame-detection.md`)
2. Centroid mapping to the wrong cell
3. The despill chain eating the character
4. Anchor mode
5. LANCZOS fringe

Test the slicer alone:

```python
import sys; sys.path.insert(0, "skills/game/game-dev/scripts")
from PIL import Image
from sprite_slicing import slice_grid_cells
for i, c in enumerate(slice_grid_cells(Image.open("raw.png").convert("RGBA"), COLS, ROWS, CELL)):
    c.save(f"cell_{i:02d}.png")
```

Regenerate only when the raw has a blank or broken cell. Up to 2 retries usually clear it. In per-row mode, retry the one row.

## Exit codes

| Code | Meaning | Action |
|---|---|---|
| 2 | A verifier gate failed | Read `failures[]` in the JSON on stdout |
| 3 | No backend, or `--no-verify` on a spritesheet | See `backend-chain.md`, or remove the flag |
| 5 | Empty output, or component count does not match the grid | Raw is empty: retry. Count mismatch: see the table in `frame-detection.md` |
| 6 | Portrait failed the size check | See below |
| 124 | Backend timed out | Retry once, then use fewer cells |
| 127 | The Nano Banana script is missing | Install the `image-gen` skill |

"No image in response" from Nano Banana is a safety filter. Remove real names, franchise names, and gore from the prompt.

## Gate failures

| Gate | Fails when | Fix |
|---|---|---|
| `verify_no_magenta` | Strict pixels (R>200, B>200, G<100) or wide pixels (R>130, B>120, G<80) pass the limit | Tune removal (`bg-removal-local.md`). Do not raise the limit |
| `verify_grid_alignment` | Art touches the 2 px cell edge in more than `max(1, 5%)` of cells | Fewer cells or a smaller figure. Use `--effects-asset` only for effects |
| `verify_anchor_consistency` | Centroid drifts | `anchor-alignment.md` |
| `verify_frames_have_content` | A cell is under 2% opaque | Check the raw cell, then the slicer |
| `verify_padding` | A cell has over 15% empty space on any side | A standing figure in a square cell trips this at the sides, and no flag relaxes it. Regenerate when the figure is small overall |
| `verify_frames_distinct` | Over 70% of cells are near-duplicates | Walk cycles measure 70 to 95%. Look at the sheet, then pass `--allow-frame-duplication` |
| `verify_pixel_preservation` | Over 25% of cells keep less than 40% of their raw pixels | Despill or pass 2 is eating the character |
| `verify_raw_vs_final_cell_parity` | A cell has art in the raw but not in the final sheet | Slicer or mapping bug; do not regenerate |

Do not loosen a gate to get a pass. A 50% grid tolerance once passed a sheet with clipped arms in every cell.

## Portrait size check

Width 350 to 850, height 900 to 1100, and height 1.5 to 2.5 times the width. A failure usually means a cropped body, a second figure, or a weapon that widens the box. Regenerate with "full body, head to feet, one character". Use `--force-dimensions` only for a deliberate exception, such as a giant.
