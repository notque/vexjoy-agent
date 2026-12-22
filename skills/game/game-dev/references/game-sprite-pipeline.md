# Sprite pipeline

For a 3D model sliced into rotating 2.5D layers, use [sprite stacking](sprite-stacking.md) instead. Paths below are relative to `skills/game/game-dev/`.

| Mode | Output | Command |
|---|---|---|
| Portrait | One full-body PNG | `scripts/portrait_pipeline.py` |
| Portrait-loop | 2x2 idle, 4 frames at 200 ms, one call | `scripts/portrait_pipeline.py --mode portrait-loop` |
| Spritesheet | One grid, one call | `scripts/sprite_pipeline.py --grid CxR` |
| Per-row | One call per animation row | `scripts/sprite_pipeline.py --per-row --preset <name>` |

```bash
python3 scripts/portrait_pipeline.py --display-name "Iron Lotus" --description "<desc>" \
  --style slay-the-spire-painted --seed 42 --output-dir out/iron-lotus
python3 scripts/sprite_pipeline.py --prompt "knight attack" --action attack --grid 4x4 --cell-size 256 \
  --style snes-16bit-jrpg --output-dir out/knight
python3 scripts/sprite_pipeline.py --per-row --preset fighter --description "<desc>" \
  --name fighter --qa-artifacts --output-dir out/fighter
```

Always set `--output-dir`. Without it, the output goes to a temp directory that is deleted at exit.
`--variants` above 1 only logs a warning; the pipeline makes one. The seed travels in the prompt, so output is not reproducible.

Phases: reference, canvas template, generation, slicing, background removal, anchoring, assembly, and verification. Load one file for the part you are working on:

| Topic | File |
|---|---|
| Backend choice and failures | `backend-chain.md` |
| Style | `style-presets.md` |
| Prompt text and loop intensity | `prompt-rules.md` |
| Grid, cell size, direction rows | `grid-shapes.md` |
| Slicing | `frame-detection.md` |
| Background and fringe | `bg-removal-local.md` |
| Hop, drift, and scale | `anchor-alignment.md` |
| Files written | `output-formats.md` |
| Errors and gate failures | `error-catalog.md` |
| One worker per row | `subagent-delegation.md` |

## Per-row mode

Use it for a full action set. One call for a whole sheet mixes rows and drifts identity.
The first call makes a canonical base character, and every row takes it as a reference, so approve the base before you spend calls on rows. Retry one bad row, not the sheet.

| Preset | Frames | Rows |
|---|---|---|
| `fighter` | 57 | idle 6, dash-right 8, dash-left 8, taunt 4, jump 5, hit-stun 8, charge 6, rush 6, special 6 |
| `rpg-character` | 34 | idle 4, walk-down 4, walk-up 4, walk-left 4, walk-right 4, attack 4, cast 4, hurt 2, death 4 |
| `platformer` | 31 | idle 4, run 8, jump 3, fall 2, attack 4, hurt 2, climb 4, crouch 2, slide 2 |
| `pet` | 57 | idle 6, running-right 8, running-left 8, waving 4, jumping 5, failed 8, waiting 6, running 6, review 6 |

`custom` is accepted but not implemented.

- `--timing-json FILE` overrides frame times: `{"<state>": [ms, ...]}`.
- `--deterministic-idle` builds a breathing loop from the base with Pillow and no API call. Run it alone with `scripts/deterministic_idle.py --input base.png --output-dir out/`.
- `--qa-artifacts` writes a contact sheet, preview GIFs, and `review.json`.

Track rows across workers:

```bash
python3 scripts/row_job_status.py init --preset fighter --output-dir WORK
python3 scripts/row_job_status.py list-pending --work-dir WORK
python3 scripts/row_job_status.py mark --work-dir WORK --row 3 --status done --output-path strip.png
```

## Frames from video

Run these by hand; the pipeline does not call them.

```bash
python3 scripts/video_extract_frames.py extract --input clip.mp4 --fps 10 --output-dir frames
python3 scripts/video_select_frames.py select --input-dir frames --count 8 --output-dir picked
python3 scripts/video_process_frames.py process --input-dir picked --output strip.png --preview-gif preview.gif
```

The beat labels from `select` (anticipation, contact, follow-through, recovery) only cycle by position. To pick real beats, pass `--method manual --indices`.

## Verifier gates

Gates run last by default. Look at the sheet too: a pass does not prove that the animation reads.

| Mode | Gates |
|---|---|
| Portrait | `verify_no_magenta` |
| Portrait-loop | `verify_no_magenta`, `verify_frames_have_content`, `verify_frames_distinct`, `verify_anchor_consistency` |
| Spritesheet | Those four, plus `verify_grid_alignment` and `verify_padding`, and `verify_pixel_preservation` and `verify_raw_vs_final_cell_parity` when the raw sheet exists |

- Exit 0 is a pass, 1 a pipeline error, 2 a failed gate, and 3 a spritesheet run with `--no-verify`. A portrait run with `--no-verify` exits 0.
- Stdout carries the verdict JSON: `passed`, `verifier_verdict`, `gates_run`, `failures[]`, `backends_available`, `elapsed_seconds`. Logs go to stderr.
- Take status from `verifier_verdict`. Never write a pass by hand: `write_manifest_record` rejects a `PASS` that has failures.

## Smoke tests

Neither calls a backend. The portrait run exits 0. The spritesheet run exits 2 with `verify_padding` as its only failure, because the fixture figure is small in its cell. Any other failure is a regression.

```bash
python3 scripts/portrait_pipeline.py --prompt "veteran wrestler, leather jacket" \
  --style slay-the-spire-painted --dry-run
python3 scripts/sprite_pipeline.py --prompt "walk cycle, 4 frames" \
  --grid 4x1 --cell-size 256 --dry-run --allow-frame-duplication
```

The second needs `--allow-frame-duplication` because the fixture figures are nearly identical.
