# Short films that demonstrate a change

Pick one question the viewer must be able to answer, and put the answer on screen.

- For software demos, show real output. Replay the before and after runs with the same clock, framing and scale, and re-run the example outside the edit.
- Label simulated inputs and concept mockups on screen. Save the seed. When speed is the claim, keep real elapsed time.
- Before sharing, check captures for notifications, account details, paths, keys and private tabs.
- Keep asset paths, text, timing and output settings in one editable configuration.
- Default for a short social piece with no brief: 12 seconds, 1080x1350, H.264, 24 fps.

## Inspect the delivered encode

`scripts/review_cut.py` writes a silent 360-pixel-wide copy, a contact sheet that includes the first and last frames, a still of the proof moment, and `metadata.json`. It needs FFmpeg and FFprobe. The output directory must not exist yet. `--proof` is the time of the evidence in seconds. From the skill directory:

```sh
python3 scripts/review_cut.py film.mp4 review --proof 8
```

Watch the silent copy at phone width. If you cannot state the result in one sentence from the picture alone, fix the edit. Then check the dimensions, frame count, duration and audio against the request.

Deliver the master, the editable source and configuration, a proof still and the render command.
