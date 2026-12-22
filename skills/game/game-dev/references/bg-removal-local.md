# Local background removal

All removal runs locally. Never send images to a hosted remover. This must print nothing:

```bash
grep -rnE 'remove\.bg|REMOVEBG|clipdrop' skills/game/game-dev/scripts/
```

## Choose a mode

| `--bg-mode` | Use |
|---|---|
| `chroma` (default) | Magenta `#FF00FF` background |
| `gray-tolerance` | The backend painted gray (`#3a3a3a`) instead of magenta, which Gemini often does |
| `rembg` | Photos or busy backgrounds. Needs `pip install rembg onnxruntime` and downloads a model of about 200 MB |
| `auto` | Chroma, then rembg when under 30% of the image stays opaque. It never tries gray |

A 16-frame sheet takes about 1.4 s with chroma and 24 s with rembg on CPU.

## How chroma works

1. Pass 1 clears pixels within 30 of magenta (sum of channel differences, `--chroma-threshold`).
2. Pass 2 floods in from the edges at threshold 90 (`--pass2-threshold`). `--despill-strength 0.5` protects saturated character pixels. Above a pass-2 threshold of 60, the flood eats the character without it.
3. Fire preservation keeps orange and yellow effect pixels. Without it, flames lost 25 to 35% of their pixels.
4. Interior spill turns pink-tinted skin and cloth neutral. It skips pixels where blue is clearly above red, so purple costumes survive. Magenta and hot-pink costumes lose highlights; ask for another costume color.
5. Alpha dilation (`--alpha-dilate 1`) removes the last 1 px halo.

```bash
python3 skills/game/game-dev/scripts/sprite_process.py remove-bg raw.png --output clean.png \
  --bg-mode chroma --chroma-threshold 30 --pass2-threshold 90 --despill-strength 0.5 --alpha-dilate 1
```

Tune in this order: pass-2 threshold, despill strength, then dilation. Painted styles with soft edges work better at a pass-2 threshold of 60. An opaque corner afterward means the wrong background color or threshold, so sample the raw corner first.

## Gray tolerance

`--gray-bg 58 58 58 --gray-tolerance 30 --watermark-margin 40`. The tolerance is per channel, because compression makes generated gray uneven. The watermark margin clears bright pixels in the corners before masking.
It also clears gray clothing close to `#3a3a3a`. Use chroma for such characters.

## GIF format bleed at silhouette edges

GIF alpha is 1-bit and its palette is adaptive, so half-transparent edge pixels snap to pink or white. The pipeline composites frames on neutral `(40, 40, 40)` before it quantizes. Do not use a tinted matte such as `(24, 26, 33)`: it leaves a blue rim. Use WebP where the target supports it.
