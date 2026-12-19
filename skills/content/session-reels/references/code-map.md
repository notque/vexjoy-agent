# Session reels code map

How the script is built, and what is left to add.

## Code map

`scripts/session_reels.py`: `redact()` and `is_sensitive_file()` →
`parse_session()` (beats: prompt, say, edit, command, test, commit, image,
web) → `chapters()` → `make_reel()` → `render_html()`. Runtimes plug in
through `SOURCES`; each source has `files(root)`, `peek_cwd(path)`, and
`parse(path)`. Tests: `scripts/tests/test_session_reels.py`.

## Follow-ups

- Sources for Codex, Gemini CLI, and Antigravity transcripts, with a
  `--source` flag and notes files prefixed by source.
- MP4 export of a single reel, with a review of every word and screen first.
