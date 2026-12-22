# Media prompts: Veo, Lyria, speech

Flags are for `scripts/gemini.py`.

## Veo (video)

- One shot per call. Review it before you batch the rest.
- Motion reference work (mannequin masters): plain studio, locked camera, full body in frame, one continuous action, no cuts.
- Veo generates sound. Describe it or say "no music".
- `--image` sets the first frame; `--last-frame` with `--image` interpolates.
- Avoid real people, brands, and logos: they trip the safety filter and leave no samples.

## Lyria (music)

- Game loops: use `--clip` (30 s model) and ask for "seamless loop, no fade".
- Lyria returns text parts too (lyrics or structure); `gemini.py` saves them next to the audio as `.txt`.

## Speech (TTS)

- One line per call for barks.
- `--style` carries the delivery; `--voice` picks the voice. Keep one voice per character and record it in the asset manifest.
- Output is WAV, 24 kHz mono.

## Labels

Record model id, prompt, and date for every generated file, and mark it AI-generated in the asset manifest.
