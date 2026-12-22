# reddit-mod.py commands

The script calls Reddit through PRAW and never calls a model. It reads `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`, `REDDIT_USERNAME`, and `REDDIT_PASSWORD` from the environment or `~/.env`. Set the subreddit with `--subreddit` or `REDDIT_SUBREDDIT`.

Set `R=skills/content/content/scripts/reddit-moderate/reddit-mod.py` first.

## Queue and Report Commands

```bash
# Fetch modqueue (items awaiting review)
python3 $R queue --limit 20

# Fetch reported items
python3 $R reports --limit 20

# Fetch unmoderated submissions
python3 $R unmoderated --limit 20

# Auto mode (for /loop): JSON output, recent items only
python3 $R queue --auto --since-minutes 15

# Pipe queue through classify for LLM-ready prompts
python3 $R queue --json --limit 25 | python3 $R classify

# Auto mode with classify
python3 $R queue --auto --since-minutes 15 --json | python3 $R classify
```

## Mod Action Commands

```bash
# Approve an item
python3 $R approve --id t3_abc123

# Remove an item with reason
python3 $R remove --id t3_abc123 --reason "Rule 3: No spam"

# Remove as spam
python3 $R remove --id t3_abc123 --reason "Spam" --spam

# Lock a thread
python3 $R lock --id t3_abc123

# Ban a user: only after a human decides. --duration takes days or "permanent"
python3 $R ban --username someuser --reason "Repeated spam" --duration 7
```

## Information Commands

```bash
# Check user history
python3 $R user-history --username someuser --limit 10

# Fetch subreddit rules (for classification context)
python3 $R rules

# Fetch modmail
python3 $R modmail --limit 10

# View subreddit info (sidebar rules, subscribers, etc.)
python3 $R subreddit-info

# Generate mod log analysis
python3 $R mod-log-summary --limit 500
```

## Setup and Scan Commands

```bash
# Create scripts/reddit-data/{subreddit}/: rules.md, mod-log-summary.md,
# repeat-offenders.json, moderator-notes.md, config.json (keeps your notes and config on a rerun)
python3 $R setup

# Scan recent posts for unreported violations (heuristic flags only)
python3 $R scan --limit 50 --since-hours 24

# Scan with classification prompts (JSON for LLM evaluation)
python3 $R scan --json --classify --limit 50 --since-hours 24
```

The `--classify` flag on scan builds classification prompts internally (same `build_classification_prompt()` as the classify subcommand). Without `--json`, scan shows a summary with a note to use `--json` for full prompts.

## Exit Codes

| Code | Meaning |
|------|---------|
| 0 | Success |
| 1 | Runtime error (network, API, invalid ID) |
| 2 | Configuration error (missing credentials, missing praw) |
