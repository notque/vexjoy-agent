# generate_image.py

## Models

The scripts accept only these strings.

| Model | Speed | Use |
|---|---|---|
| `gemini-2.5-flash-image` | 2-5 s | Drafts, batches |
| `gemini-3-pro-image-preview` (default) | about 30 s | Final assets, characters, text in the image |

## Flags

| Flag | Default | Notes |
|---|---|---|
| `--prompt`, `--output` | none | Required unless you use `--batch` |
| `--model` | `gemini-3-pro-image-preview` | |
| `--batch`, `--output-dir` | none | Text file with one prompt per line; `#` starts a comment |
| `--remove-watermark` | off | Clears bright corner pixels |
| `--transparent-bg` | off | Makes the background color transparent |
| `--bg-color` | `#3a3a3a` | |
| `--bg-tolerance` | 30 | 0-255 |
| `--retries` | 3 | Rate limits retry automatically |
| `--delay` | 3.0 | Seconds between batch requests |

Exit codes: 0 success, 1 missing key, 2 generation failed, 3 invalid arguments.

```bash
python3 skills/content/image-gen/scripts/generate_image.py \
  --prompt "Full body warrior, solid dark gray background (#3a3a3a), no text, no ground shadow" \
  --output /abs/warrior.png --remove-watermark --transparent-bg
```

For a cutout, ask for a `solid dark gray background (#3a3a3a)` and `no ground shadows`. Shadows survive background removal.

`No image in response` usually means the safety filter fired. Reword the prompt.
