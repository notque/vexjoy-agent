# Grid shapes

`--grid CxR` means columns x rows.

- Cell sizes: 64, 128, 192, 256, 384, or 512. The script rejects others. The default is 256.
- The canvas can be at most 2048x2048. Backends silently downsample anything larger.
- `--max-frames` ignores `--grid` and packs a square grid of `max_canvas // cell_size` per side. At the default `--max-canvas 1024`: 256 px gives 4x4, 192 gives 5x5, 128 gives 8x8, and 64 gives 16x16. See "Grid density limits" in `frame-detection.md` before you go past 4x4.
- One generation call returns one image, so pack the frames of one action into one grid instead of calling once per frame.

## Direction rows

A grid with 4 or 8 columns also exports one strip per row, named by direction:

| Rows | Order |
|---|---|
| 4 | down, left, right, up |
| 8 | down, down-left, left, up-left, up, up-right, right, down-right |

The script generates and exports every row, including right. To save a row on a symmetric character, leave it out of the grid and flip left at runtime.

## Canvas template

`sprite_canvas.py make-template` draws the grid that goes to the backend as a reference. Always pass it. Without it, the model invents its layout.

| `--pattern` | Use |
|---|---|
| `alternating` (default) | Shows cell edges |
| `checkerboard` | Two magenta tints; both stay within the chroma threshold of 30 |
| `magenta-only` | Use when grid lines leak into the art |

Cell borders are 2 px.
