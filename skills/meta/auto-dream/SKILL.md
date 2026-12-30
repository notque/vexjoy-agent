---
name: auto-dream
description: Background memory consolidation — overnight review, merge, and injection payload for memory files.
user-invocable: true
command: dream
context: fork
allowed-tools:
  - Read
  - Write
  - Edit
  - Glob
  - Grep
  - Bash
routing:
  triggers:
    - dream
    - consolidate memories
    - clean up memories
    - memory maintenance
    - memory consolidation
    - deduplicate memories
  category: meta-tooling
  pairs_with: []
---

Background memory consolidation cycle. Scans memory files, finds stale, duplicate, and conflicting entries, consolidates them, synthesizes cross-session insights, builds an injection-ready payload for the next session start, and writes a dated dream report.

## When to invoke

- User says "run dream", "consolidate memories", "clean up memories", "memory maintenance", "deduplicate memories"
- Cron job at 2 AM nightly via wrapper script: `scripts/auto-dream-cron.sh --execute`
- Manual trigger for testing: `./scripts/auto-dream-cron.sh` (dry-run by default)

## Instructions

When invoked interactively (not via cron), read `skills/meta/auto-dream/dream-prompt.md` and execute its phases directly. The prompt is self-contained -- it describes the full cycle including safety constraints, file paths, and output formats.

For cron invocation: the dream prompt is passed directly to `claude -p` and runs as a standalone headless session with no AGENTS.md, no hooks, no project context. All instructions are embedded in the prompt.

## Phases

Run order: SCAN → ANALYZE → REPORT (planned changes) → CONSOLIDATE → SYNTHESIZE → SELECT → REPORT (actual results). Phase numbers are labels, not the order: REPORT is phase 6 and runs twice.

1. **SCAN** — Read all memory files and the recent git log. Write the scan document to `~/.claude/state/dream-scan-{date}.md`.
2. **ANALYZE** — Identify stale, duplicate, conflicting memories and cross-session patterns. Write analysis to `~/.claude/state/dream-analysis-{date}.md`.
3. **CONSOLIDATE** — Apply consolidation actions (max 5 changes). Archive stale/merged files, update MEMORY.md atomically.
4. **SYNTHESIZE** — Create insight memories from cross-session patterns (max 2 new memories per cycle).
5. **SELECT** — Build the injection-ready payload for session start. Write to `~/.claude/state/dream-injection-{project-hash}.md`.
6. **REPORT** — Write the dream summary to `~/.claude/state/last-dream-{date}.md` and `~/.claude/state/last-dream.md`. The first write, after ANALYZE, lists the planned changes. The second, after SELECT, replaces it with the actual results.

## Safety constraints (always enforced)

- Never delete files — archive to `memory/archive/`, never `rm`
- Write the planned-changes REPORT before executing any CONSOLIDATE filesystem operations, so an interrupted run leaves an audit trail
- Maximum 5 memory changes per cycle — excess items deferred to next cycle
- Flag conflicts for human review, never auto-resolve
- Preserve YAML frontmatter when merging; use `merged_from` field for provenance
- Write only memory files and the state files listed under Phases. Knowledge reaches an agent or skill file through a reviewed human edit, never through this cycle.
- In dry-run mode (the default), CONSOLIDATE and SYNTHESIZE describe proposed changes only — no filesystem writes. The wrapper script sets `DREAM_DRY_RUN_MODE=yes`, substituted into the prompt at runtime.

## Testing

```bash
./scripts/auto-dream-cron.sh              # dry run, the default
cat ~/.claude/state/last-dream.md         # what a live run would change
./scripts/auto-dream-cron.sh --execute    # live run
```

- Read the dry-run report before every `--execute`. New memories can trip all staleness signals at once and get archived.
- The wrapper always sets `DREAM_MEMORY_DIR` to this repo's real memory directory. Setting it in the environment has no
  effect, so `DREAM_MEMORY_DIR=/tmp/copy ... --execute` changes the real files. To test on a copy, fill in `dream-prompt.md`
  with the copy's paths and run that prompt yourself.
- Every run, dry or live, must leave `dream-scan-{date}.md`, `dream-analysis-{date}.md`, `last-dream.md` and
  `dream-injection-{project-hash}.md` in `~/.claude/state/`. A missing file means that phase failed.
- An empty memory directory still exits 0 and looks like a healthy run. Check the "memories scanned" count.
- An unchanged `last-dream.md` can mean the lock was held: look for `SKIP` in `cron-logs/auto-dream/cron.log`.
  The lock is an flock on `~/.claude/state/auto-dream.lock`; it frees itself when the run ends, so do not delete the file.

## Cost estimate

~0.18 USD per nightly run with 50 memory files (~20-30K input tokens at Opus 5.6 list price; the wrapper passes `--model claude-opus-5-6`). ~66 USD/year for automated overnight operation. Budget capped at 3.00 USD/run via wrapper script.

## Cron setup

Use `crontab-manager.py` (not raw `crontab -e`) to install. The wrapper script handles PATH, lockfile, logging, budget cap, and dry-run/execute toggle.

```bash
# Preview the cron entry
python3 ~/.claude/scripts/crontab-manager.py add \
  --tag "auto-dream" \
  --schedule "7 2 * * *" \
  --command "$HOME/vexjoy-agent/scripts/auto-dream-cron.sh --execute >> $HOME/vexjoy-agent/cron-logs/auto-dream/cron.log 2>&1" \
  --dry-run

# Install (after dry-run testing passes)
python3 ~/.claude/scripts/crontab-manager.py add \
  --tag "auto-dream" \
  --schedule "7 2 * * *" \
  --command "$HOME/vexjoy-agent/scripts/auto-dream-cron.sh --execute >> $HOME/vexjoy-agent/cron-logs/auto-dream/cron.log 2>&1"

# Verify
python3 ~/.claude/scripts/crontab-manager.py verify --tag auto-dream
```

## Wrapper script details

`scripts/auto-dream-cron.sh`:
- exits 0 when another run holds the lock
- runs `claude -p` with `--permission-mode auto` (never `--dangerously-skip-permissions`), `--no-session-persistence`, and
  `--max-budget-usd` from `MAX_BUDGET_USD` (default 3.00)
- fills `dream-prompt.md` with `envsubst`. A new `${VAR}` in the prompt must also be added to the wrapper's `envsubst` list
- logs each run to `cron-logs/auto-dream/run-*.log` and deletes logs, scan files and analysis files after 30 days
- returns the exit code of `claude`, not of `tee`
