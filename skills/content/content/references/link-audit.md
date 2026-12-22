# Link audit (Hugo)

```bash
python3 ${CLAUDE_SKILL_DIR}/scripts/publish/link_scanner.py ~/your-blog/content/
```

Pass the Hugo `content/` directory, not the project root: the scanner looks for `static/` and `assets/` next to it. Flags: `--json`, `--verbose` (show valid links too), `--min-inbound N` (default 2), `--check-external`, `--timeout SECONDS` (default 10).

| Finding | Meaning |
|---|---|
| Orphan | No inbound internal links |
| Under-linked | Fewer inbound links than `--min-inbound` |
| Link sink | Has inbound links but no outbound ones |
| Hub | Five or more outbound links |

Limits of the scanner:

- It never reports a page bundle (`slug/index.md`) as an orphan, under-linked, or a sink, because it treats every `index.md` as navigation. On a site built from bundles, check inbound counts yourself.
- An internal link resolves to `slug.md`, `slug/index.md`, or `slug/_index.md`. An image resolves in `static/` or `assets/`. A custom permalink or an image inside a bundle can show as broken when it is not. Check before you report it.
- `--check-external` skips sites known to block bots and marks them "blocked (expected)". They are not verified.

Report critical issues first (orphans, broken internal links, missing images), then warnings, then hubs. Give the file, the line, and a fix for each. Do not edit content until the user approves.
