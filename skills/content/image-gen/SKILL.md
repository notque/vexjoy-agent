---
name: image-gen
description: "Generate still images with AI (Gemini and Nano Banana backends): single, series, or batch, with prompts saved to disk."
user-invocable: false
routing:
  category: image-generation
  triggers:
    - generate image
    - create image
    - image generation
    - AI image
    - gemini image
    - make image
    - draw
    - illustrate
    - sprite generation
    - card art
    - batch generation
    - series of images
    - character art
    - AI pixel art
    - image post-processing
    - make a picture
    - create art
    - generate a picture
    - make art
    - generate artwork
    - create artwork
  not_for: "HTML visualization or charts (use frontend), deterministic non-AI palette/matrix pixel art and game sprites (use game-dev), or video and music generation (use google-ultra)"
  pairs_with:
    - programming
    - game-dev
---

# image-gen

Generate still images with Gemini image models: single images, consistent series, and batches. Scripts live in `skills/content/image-gen/scripts/`.

## 1. Check for a key

```bash
python3 skills/content/image-gen/scripts/detect-backend.py
```

`gemini` means a key is set. `ask` means none is set: ask the user to set `GEMINI_API_KEY` (or `GOOGLE_API_KEY`). Both scripts below use the same key.

## 2. Save the prompts

Write every prompt to disk before the first API call: `prompts/YYYY-MM-DD-{slug}.md`, or `prompts/{series}-NN.md` for a series. Record the model and aspect ratio with the prompt.

## 3. Pick the script

| Task | Script | Subcommand or flag |
|---|---|---|
| Single image | `generate_image.py` | `--prompt` |
| Batch from a text file | `generate_image.py` | `--batch` |
| Single image with an aspect ratio | `nano-banana-generate.py` | `generate` |
| Match a reference image | `nano-banana-generate.py` | `with-reference` |
| Batch from a JSON manifest | `nano-banana-generate.py` | `batch` |
| Crop, remove background, convert | `nano-banana-process.py` | `crop`, `remove-bg`, `remove-watermarks`, `convert`, `pipeline` |

Read `references/backends/gemini.md` for `generate_image.py`, and `references/backends/nano-banana.md` for the other two. Use the flash model for drafts and batches, and pro for final assets, characters and text in the image.

Generate at the target aspect ratio. A 1:1 image cropped to 16:9 loses 44% of its pixels.

## 4. Generate

Use absolute output paths.

**Series (anchor chain).** Separate generations drift. Generate image 1 with no reference, then pass each finished image as `--reference` for the next one. Pass `--save-original` on series and paid batches: reprocessing a saved original is free, but regenerating costs quota and can break the chain.

## 5. Check

Open each image. Check the subject, watermarks, framing, and dark borders or padding. Regenerate with a changed prompt when a check fails, and say so. Report the absolute path, dimensions and model.
