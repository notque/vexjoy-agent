---
name: video-editing
description: "Edit existing footage with FFmpeg and Remotion: cut and assemble clips, make videos from images and audio, pull transcripts or subtitles, and direct product films, software demos and visual experiments."
user-invocable: false
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
  - Task
  - Skill
routing:
  category: video-creation
  not_for: "generating new video, music, or speech from a prompt (use google-ultra), still images (use image-gen)"
  triggers:
    - edit video
    - cut footage
    - make vlog
    - screen recording
    - video workflow
    - ffmpeg
    - remotion
    - demo video
    - product launch film
    - reproducible developer demo
    - material reveal film
    - visualize an experiment
    - make a clip
    - assemble clips
    - video editing
    - image to video
    - audio visualization
    - static video
    - mp4 from image
    - music video
    - podcast video
    - video from image
    - combine image audio
    - album art video
    - cover art video
    - video transcript
    - youtube transcript
    - extract transcript
    - download subtitles
    - what does this video say
  pairs_with:
    - frontend
    - research
---

# Video editing

FFmpeg handles cuts, joins and encodes. Use Remotion only when the piece needs programmatic titles, captions or overlays.

| Task | Use |
|---|---|
| Product film, runnable demo, object reveal, experiment | `references/short-form-direction.md` |
| Still image plus audio to MP4, audio visualizer, batch of pairs | `references/image-to-video.md` |
| Video transcript or subtitles | "Transcript" below |
| Review an encode before delivery | `scripts/review_cut.py` (see `references/short-form-direction.md`) |
| Missing music, b-roll or speech | `google-ultra` skill; paid, so follow its stop rule |

## House rules

- Source footage is read-only. Write every cut to a new file.
- Keep the cut list in one file, `cuts.txt`, with one `START,END,LABEL` line per segment. Generate the FFmpeg commands from it. Build the concat list in `cuts.txt` order: a shell glob sorts by name and breaks the order.
- Leave color grading, caption style and the final audio mix to the user. Say what remains.
- Hold a beat on impacts, and give the key moment one distinct frame.

## Transcript

Prefer uploader subtitles. Fall back to auto-generated ones when the first command writes no file.

```bash
yt-dlp --skip-download --write-subs --sub-langs en --sub-format vtt -o '<work-dir>/%(id)s' '<URL>'
yt-dlp --skip-download --write-auto-subs --sub-langs en --sub-format vtt -o '<work-dir>/%(id)s' '<URL>'
python3 ${CLAUDE_SKILL_DIR}/scripts/vtt_to_paragraph.py <work-dir>/<id>.en.vtt
```

Script options: `--timestamps` adds `[mm:ss]` markers, `--keep-brackets` keeps cue tags such as `[Music]`, `-o FILE` writes to a file. For another language, list the choices with `yt-dlp --list-subs '<URL>'`.
