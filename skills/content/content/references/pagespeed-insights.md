# PageSpeed Insights

```bash
python3 ${CLAUDE_SKILL_DIR}/scripts/publish/pagespeed.py --url URL --format markdown --output /tmp/psi-baseline.md
python3 ${CLAUDE_SKILL_DIR}/scripts/publish/pagespeed.py --url URL --strategy mobile --threshold 80
```

- It runs mobile and desktop by default. `--categories performance,seo` limits the audit. `--format` takes `summary`, `json`, or `markdown`.
- Exit 0 means every category meets `--threshold` (default 80). Exit 1 means at least one does not.
- On HTTP 429, the script retries once after 2 seconds. If it still fails, set `PAGESPEED_API_KEY`.

Save a baseline, fix, run again, and report the scores before and after.

## Which fixes to apply

| Audit | Action |
|---|---|
| `meta-description` missing | Apply. Use the post's `summary` field if it has one; else the first 155 characters, cut at a word |
| `robots-txt` syntax error | Apply only a single-line syntax fix; show anything larger |
| `image-alt` missing | Report as a BLOCKER with file and line. Look at the image or ask before you write alt text |
| `document-title`, `heading-order` | Ask first. They change branding and content flow |
| Theme or CSS (`color-contrast`, `html-has-lang`, `render-blocking-resources`) | Ask first. They change every page |
| Hosting (`uses-text-compression`, `server-response-time`, `uses-long-cache-ttl`) | Report only |
| Anything else | Ask first |
