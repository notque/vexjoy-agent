# Frame detection

## Which slicer runs

| Grid | Slicer |
|---|---|
| Dense: 16 or more cells, both sides 4 or more | Strict pitch through `slice_grid_cells`. Content-aware requests are downgraded unless you pass `--effects-asset` |
| Sparse | Connected components. `--content-aware-extraction` is optional |

Use `--effects-asset` only for effects that cross cell edges, such as fire breath, trails, and auras. On a dense character grid, content-aware routing drops cells because a limb moves the component's centroid into the next cell.

## Grid density limits

| Grid | Result |
|---|---|
| 4x4 | Reliable. This is the default for characters |
| 8x8 | Borderline. Use 128 px cells and expect retries |
| 16x16 | Do not use. A 16x16 prompt returned one small character |

The pipeline warns above 64 cells. `--confirm-dense-grid` silences the warning. For more frames, use `--per-row` or several 4x4 sheets.

## Cell pitch is derived from raw_size

Backends rarely return the size you asked for. A raw 8x8 sheet at 1254 px has a pitch of 156.75 px, not 128 or 256.

- Compute pitch as `raw_width / cols` and `raw_height / rows`, as floats. Resize each cell after slicing.
- Never resize the whole sheet first. It blurs cell edges and moves limbs into other cells.
- Send new consumers through `slice_grid_cells(sheet, cols, rows, cell_size)`.
- Test: `python3 skills/game/game-dev/scripts/test_slice_grid_cells.py`

Codex drifts figures by 5 to 15% of a cell even with the template.

## Connected components

| Symptom | Fix |
|---|---|
| Fewer components than cells: figures touch and merge | Raise `--chroma-threshold` to 50, or use larger cells |
| More components than cells: sparks or a detached weapon | Lower the threshold to 15, or set `--min-pixels 500` |
| Frames in the wrong order | `sprite_process.py extract-frames --cell-aware` maps by centroid |
| One component spans the sheet and most cells come out blank | The background was not removed or the figures are linked. Use strict pitch |

Content-aware slicing grows a cell by at most 30% of the pitch (`--max-expansion-pct`) and assigns shared pixels by component centroid.
The extractor writes `frame_metadata.json` beside the frames.
