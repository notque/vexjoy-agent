# Image to video

Combine one still image and one audio file into an MP4 (H.264, CRF 23, yuv420p, AAC 192k).

```bash
python3 ~/.claude/skills/video-editing/scripts/image_to_video.py \
  --image /abs/cover.png --audio /abs/song.mp3 --output /abs/song.mp4 \
  --resolution 1080p --visualization static
```

| Flag | Values |
|---|---|
| `--resolution` | `1080p` (default, 1920x1080), `720p`, `square` (1080x1080), `vertical` (1080x1920) |
| `--visualization` | `static` (default), `waveform`, `spectrum`, `cqt` (piano-roll bars), `bars` |
| `--process-workspace` | Batch mode: pairs files with the same base name in the skill's `workspace/input/`, writes to `workspace/output/`, and moves finished inputs to `workspace/completed/` |

Images: PNG, JPG, JPEG, GIF, WEBP, BMP. Audio: MP3, WAV, M4A, OGG, FLAC.

Exit codes: 0 success, 1 no FFmpeg, 2 encode failed, 3 missing arguments.

- If a visualizer fails with a filter error, the FFmpeg build is minimal. Install the full build or use `static`.
- Exit 0 does not prove the file is good. Run `ffprobe` and check that the video length is within 1 second of the audio length.
