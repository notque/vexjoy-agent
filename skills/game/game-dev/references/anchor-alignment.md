# Anchor alignment

`--anchor-mode` decides which point stays fixed between frames.

| Mode | Fixed point | Use |
|---|---|---|
| `mass-centroid` (sheet default) | Center of opaque mass, Y | Any action sheet |
| `ground-line` | One shared floor line | Fixed-camera loops with both feet planted. `portrait-loop` always uses this |
| `per-frame-bottom` (alias `bottom`) | Each frame's lowest pixel | Legacy; it drifts |
| `center` | Cell center | Fully airborne sequences |
| `auto` | `bottom` when height/width is over 1.2, else `center` | Legacy |

**Why mass-centroid is the default.** On a kick or lunge, the lowest pixel is sometimes a fist or a raised foot, so bottom anchors make the body hop. Measured at 256 px over a 16-frame attack: centroid drift of 15.84 px standard deviation with `ground-line`, under 2 px with `mass-centroid`. Per-frame bottom on a 128 px cell drifted 22.5 px with a 74 px range.

## Shared scale

Every frame is resized to one height: the 95th-percentile frame height (`--scale-percentile`), capped at `cell_h - 16`.

- Dense grids and per-row strips slice to full cells of equal height, so proportions hold.
- The connected-components path (sparse grids) gives frames cropped to the figure. Each one is scaled to the same height, so a crouch comes out as tall as a standing pose. For poses of different heights, use a dense grid or `--per-row`.

`ground-line` places the floor at `cell_h - 8`. `detect_ground_line` takes the median bottom of frames that end in the lower 30% of the cell, or the 75th percentile when none do.

After anchoring, a second despill pass removes pink pixels that LANCZOS scaling brings back. On one sheet it cut wide-magenta pixels from 232 to about 25. Keep it after the resize.

## Gate

`verify_anchor_consistency` fails when centroid Y has a standard deviation over 8 px (4 px for portrait-loop) or one frame is more than twice that limit from the rest.

- Every frame drifts: check that the mode is `mass-centroid`, then check the slice pitch.
- One frame jumps: the slicer took a limb from the next cell. See `frame-detection.md`.
- A jump looks flattened: `mass-centroid` removes vertical travel. Add the arc in the game, not the sheet.

The values used are in `anchor_metadata.json`.
