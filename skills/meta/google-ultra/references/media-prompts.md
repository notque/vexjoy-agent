# Media prompts: Veo, Lyria, speech

## Veo (video)

Write one shot per call. Order: subject and action, setting, camera, light,
audio.

- Camera: name the move ("slow dolly in", "locked-off wide", "handheld
  follow") and the lens feel ("85 mm portrait", "wide angle").
- Motion reference work (mannequin masters): plain studio, locked camera,
  full body in frame, one continuous action, no cuts.
- Audio: Veo generates sound; describe it ("crowd murmur, distant bell") or
  say "no music".
- `--image` sets the first frame; `--last-frame` with `--image` interpolates.
- Avoid real people, brands, and logos: they trip the safety filter and leave
  no samples.
- Make one shot, review it, then batch the rest.

## Lyria (music)

- State genre, tempo (BPM), key or mood, instruments, and structure
  ("intro 8 bars, loop A, stinger").
- Game loops: use `--clip` (30 s model) and ask for "seamless loop, no fade".
- Lyria returns text parts too (lyrics or structure); `gemini.py` saves them
  next to the audio as `.txt`.
- Ask for instrumentals unless lyrics are wanted.

## Speech (TTS)

- One line per call for barks; keep lines short.
- `--style` carries the delivery ("gruff, out of breath", "whispered, urgent").
- Pick a voice with `--voice`; keep one voice per character across a project
  and record it in the asset manifest.
- Output is WAV (24 kHz mono from raw PCM); convert or normalize with
  `video-editing` or the audio tools the project uses.

## Labels

Record model id, prompt, and date for every generated file, and mark it
AI-generated in the asset manifest.
