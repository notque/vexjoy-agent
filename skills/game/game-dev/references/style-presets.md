# Style presets

`--style` takes one of these names. The prompt text for each lives in `STYLE_PRESETS` in `scripts/sprite_prompt.py`, which is the source of truth.

`gameboy-4color`, `nes-8bit`, `snes-16bit-jrpg`, `genesis-16bit`, `arcade-cps2`, `gba-16bit-portable`, `psx-low-poly`, `modern-hi-bit`, `slay-the-spire-painted`

For anything else, pass `--style custom --style-string "<fragment>"`. The string goes into the `ART_STYLE` slot unchanged.

## Add a preset

1. Add the entry to `STYLE_PRESETS`.
2. Keep it to one to three sentences. Longer fragments make the model lose the other slots.
3. Name eras and hardware, or describe palette, dithering, outline weight, and perspective. Backends filter or alter franchise names, so output changes between runs.
4. Test on Codex and Nano Banana. A fragment that works on one can look flat on the other.
