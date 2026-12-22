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
| High-risk review (the default here) | `-m gpt-5.6-sol -c 'model_reasoning_effort="xhigh"'` |
| Exceptional escalation, only when asked | `-m gpt-5.6-sol -c 'model_reasoning_effort="max"'` |
| Capture output | `-o "$TMPFILE"` |
| Do not save the session | `--ephemeral` |
| Container or VM where the sandbox cannot start | `--dangerously-bypass-approvals-and-sandbox` |

```bash
TMPFILE=$(mktemp /tmp/codex-review.XXXXXXXX)
if ! codex exec review --base main -m gpt-5.6-sol \
     -c 'model_reasoning_effort="xhigh"' --ephemeral -o "$TMPFILE" || [ ! -s "$TMPFILE" ]; then
  echo "codex failed or returned nothing"
fi
```

For a custom focus, tell Codex which command to run instead of pasting its output:

```bash
codex exec -s read-only -m gpt-5.6-sol -c 'model_reasoning_effort="xhigh"' -o "$TMPFILE" \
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
| `loopback: Failed RTM_NEWADDR: Operation not permitted` | The bwrap sandbox fails in a VM or container | Use the bypass flag there |
| `invalid suffix` from `mktemp` | macOS needs the template to end in Xs | Drop the file extension |
| `cannot use --base with PROMPT` | See above | Drop `review` or the prompt |
| Empty output file | Timeout, model error, or oversized prompt | Read stderr; do not retry automatically |
| `429 Too Many Requests` | Rate limit | Report it; do not loop |
| `model not found: gpt-5.6-sol` | The account lacks the review model | Use a Claude reviewer and say so in the report |
