# Nano Banana scripts

These call the same Gemini image API as `generate_image.py` and add reference images, aspect ratios, JSON manifests and post-processing. They need `google-genai` and `pillow`.

## nano-banana-generate.py

| Subcommand | Required | Optional |
|---|---|---|
| `generate` | `--prompt --output` | `--reference --save-original` |
| `with-reference` | `--prompt --reference --output` | `--save-original` |
| `batch` | `--manifest --output-dir` | `--originals-dir --skip-existing --variants` (1) `--delay` (2.0) |

All three take `--model` and `--aspect-ratio`.

- Models: `flash` (default) is `gemini-2.5-flash-image`; `pro` is `gemini-3-pro-image-preview`. Pass the alias, not the full string.
- Ratios: `1:1 2:3 3:2 3:4 4:3 4:5 5:4 9:16 16:9 21:9`.
- Only one reference image per call.

```bash
python3 skills/content/image-gen/scripts/nano-banana-generate.py batch \
  --manifest enemies.json --output-dir out/ --originals-dir originals/ \
  --model pro --aspect-ratio 1:1 --skip-existing
```

Manifest. `id` becomes the filename, so it cannot contain a path. With `--variants` above 1, files get `_v1`, `_v2`:

```json
[
  {"id": "goblin", "prompt": "Full body goblin warrior"},
  {"id": "skeleton", "prompt": "Full body skeleton archer", "reference": "path/to/ref.png"}
]
```

## nano-banana-process.py

Every subcommand takes `input output` as positional arguments.

| Subcommand | Flags (default) |
|---|---|
| `crop` | `--width --height` (required), `--bias` (0.5) |
| `remove-bg` | `--bg-color` (`3a3a3a`, no `#`), `--tolerance` (30) |
| `remove-watermarks` | `--margin` (40), `--threshold` (180) |
| `convert` | `--format png\|jpeg\|webp` (png), `--quality` (90) |
| `pipeline` | All of the above, plus `--remove-bg --remove-watermarks`. Order: watermarks, background, crop, format. A directory as input runs a batch. |

Use `--bias 0.35` for characters. The default centers the crop and cuts off heads.

```bash
python3 skills/content/image-gen/scripts/nano-banana-process.py pipeline \
  --remove-watermarks --remove-bg --width 256 --height 256 --bias 0.35 raw.png sprite.png
```
