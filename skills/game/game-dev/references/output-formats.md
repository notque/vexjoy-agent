# Output formats

## Spritesheet

Final files go to `<output-dir>/out/`:

| File | Notes |
|---|---|
| `{name}_sheet.png` | Lossless sheet |
| `{name}.webp` | Preferred animation; 8-bit alpha |
| `{name}.gif` | Fallback; frames sit on a dark gray matte because GIF alpha is 1-bit |
| `{name}.json` | Phaser atlas with per-frame `anchor.y`, `frameDurations`, and `animationTimings` |
| `{name}_timing.json` | Per-state timing |
| `{name}_frames/` | One PNG per frame |
| `{name}_{direction}.png` | Row strips for 4- or 8-column grids; `--no-strips` turns them off. Per-row presets with 8 columns also get direction names, which are wrong there: use `--no-strips` |

The raw sheet, canvas, and metadata stay in the work directory. `--qa-artifacts` writes to `<output-dir>/qa/`.
Each atlas `anchor.y` is that frame's lowest opaque pixel, as a fraction of the cell. In Phaser, set the origin once from a standing frame: `setOrigin(0.5, anchorY)`. Setting it per frame undoes the mass-centroid alignment, and an origin of 1 makes the sprite float.

Lossy WebP shifts some edge pixels toward pink through chroma subsampling even when the PNG is clean. The verifier allows for this, so judge magenta fringe on the PNG.

## Portrait

`{name}.png` plus a metadata file in the output directory. `{name}` is the snake_case display name unless you pass `--name`.

## `verify-asset` layout

`sprite_process.py verify-asset` checks a published asset folder, not pipeline output. It reads `final-sheet.png` (or `final.png` for a portrait), `animation.gif`, `final.webp`, `raw.png`, and `meta.json`. Only the sheet or portrait is required; the others are checked when present. Rename pipeline files before you use it. Set `SPRITE_DEMO_ROOT` to pass asset names instead of paths.
