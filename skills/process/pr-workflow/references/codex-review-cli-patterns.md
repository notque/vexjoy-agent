# Codex CLI Patterns

`codex exec` commands, flags, and errors for code review. Under Claude Code this
is an explicit second-opinion tool, never the automatic default.

## Commands

| Use case | Command or flag |
|----------|-----------------|
| Branch against main | `codex exec review --base main` |
| One commit | `codex exec review --commit <SHA>` |
| Uncommitted changes | `codex exec review --uncommitted` |
| Custom focus | `codex exec "YOUR PROMPT"` (no `review` subcommand) |
| High-risk review (the default here) | `-m gpt-6-astra -c 'model_reasoning_effort="high"'` |
| Exceptional escalation, only when asked | `-m gpt-6-astra -c 'model_reasoning_effort="max"'` |
| Capture output | `-o "$TMPFILE"` |
| Do not save the session | `--ephemeral` |

```bash
TMPFILE=$(mktemp /tmp/codex-review.XXXXXXXX)
if ! codex exec review --base main -m gpt-6-astra \
     -c 'model_reasoning_effort="high"' --ephemeral -o "$TMPFILE" || [ ! -s "$TMPFILE" ]; then
  echo "codex failed or returned nothing"
fi
```

For a custom focus, tell Codex which command to run instead of pasting its output:

```bash
codex exec -s read-only -m gpt-6-astra -c 'model_reasoning_effort="high"' -o "$TMPFILE" \
  "$(cat <<'PROMPT'
Run: git diff main...HEAD
Review the change for error handling and security.
PROMPT
)"
```

## Mutually exclusive

- `--base`, `--commit`, and `--uncommitted` with a custom prompt. For both, drop
  `review` and put the `git diff` command in the prompt.
- `-s read-only` with `--dangerously-bypass-approvals-and-sandbox`. The first
  configures the sandbox; the second turns it off. Prefer `-s read-only`.

## Errors

| Message | Cause | Fix |
|---------|-------|-----|
| `loopback: Failed RTM_NEWADDR: Operation not permitted` | The bwrap sandbox fails in a VM or container | Use a Claude reviewer and say so in the report. Turning the sandbox off needs explicit approval |
| `invalid suffix` from `mktemp` | macOS needs the template to end in Xs | Drop the file extension |
| `cannot use --base with PROMPT` | See above | Drop `review` or the prompt |
| Empty output file | Timeout, model error, or oversized prompt | Read stderr; do not retry automatically |
| `429 Too Many Requests` | Rate limit | Report it; do not loop |
| `model not found` | The account lacks the review model | Use a Claude reviewer and say so in the report |
