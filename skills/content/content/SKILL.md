---
name: content
description: "Content operations: editorial calendar, WordPress publishing, link and PageSpeed audits, X posting, Reddit moderation."
user-invocable: true
allowed-tools:
  - Read
  - Write
  - Edit
  - Bash
  - Grep
  - Glob
  - WebFetch
routing:
  force_route: false
  not_for: "prose voice and style (use writing), code documentation (use docs-sync-checker), generating video or music with Veo or Lyria (use google-ultra)"
  triggers:
    - "editorial calendar"
    - "content calendar"
    - "content pipeline"
    - "content schedule"
    - "upload to wordpress"
    - "wordpress draft"
    - "pagespeed"
    - "post to X"
    - "tweet this"
    - "post tweet"
    - "moderate Reddit"
    - "modqueue"
    - "audit links"
  category: content
  pairs_with:
    - writing
    - workflow
---

# Content Skill

Load the one reference for the request, then run its scripts.

| Mode | Request | Load |
|---|---|---|
| Calendar | View, add, move, schedule, or archive items in `content-calendar.md` | `references/calendar-format.md` |
| WordPress | Upload a post or media, edit, list, or delete posts | `references/wordpress-upload.md` |
| Link audit | Broken links, orphan pages, missing images on a Hugo site | `references/link-audit.md` |
| PageSpeed | Lighthouse scores, Core Web Vitals, SEO and accessibility audits of a live URL | `references/pagespeed-insights.md` |
| Social-X | Post a tweet or thread, read a timeline, search | `references/x-api.md` |
| Social-Reddit | Moderate the queue, scan for unreported violations | `references/reddit-moderate.md` |

There is no reference for marketing copy, outlines, or headlines. Do that work directly, and use the `writing` skill for voice.

## Rules for every mode

- Publishing, posting, deleting, and moderating are public actions. Show the exact content and wait for approval in this turn, unless the user started Reddit auto mode.
- Never print credential values. Scripts read them from the environment or `~/.env`.
- Show a script's `ERROR:` lines verbatim, and stop.

## Scripts

| Script | Location |
|---|---|
| `wordpress-upload.py`, `wordpress-edit-post.py`, `wordpress-media-upload.py`, `wordpress-scraper.py`, `link_scanner.py`, `pagespeed.py` | `${CLAUDE_SKILL_DIR}/scripts/publish/` |
| `reddit-mod.py`, `reddit-automod-cron.sh` | `${CLAUDE_SKILL_DIR}/scripts/reddit-moderate/` |
| `x-api-poster.py` | `$HOME/.claude/scripts/` |
| `video-transcript.py transcript "<url>"`: text of a video on YouTube or any site yt-dlp knows (`--timestamps`, `--json`) | `$HOME/.claude/scripts/` |
