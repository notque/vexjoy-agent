# Hook registration

## Register in the repo file only

| File | Role |
|---|---|
| `.claude/settings.json` (repo) | Source of truth, in git |
| `~/.claude/settings.json` | Runtime copy. `hooks/sync-to-user-claude.py` merges the repo file into it at each SessionStart, so edits here are lost |

```json
{
  "hooks": {
    "PostToolUse": [
      {
        "matcher": "Write|Edit",
        "hooks": [
          {
            "type": "command",
            "command": "sh \"$HOME/.claude/hooks/lib/pyrun.sh\" \"$HOME/.claude/hooks/my-hook.py\"",
            "description": "One line: what the hook does",
            "timeout": 5
          }
        ]
      }
    ]
  }
}
```

- Use the `pyrun.sh` form exactly. It runs the installer-linked Python 3.10+ and skips a missing hook file instead of blocking (`docs/installer-layout.md`, Hook interpreter).
- **`timeout` is in seconds.** `3000` is 50 minutes. Use 5 for advisory hooks, 10 for gates, and more only for `SessionStart` work. A gate killed by its timeout cannot deny the call, so give gates headroom. The timeout is a kill limit, not a speed target.
- Set `"once": true` on `SessionStart` hooks that must run once per session.
- Each event maps to a list of matcher groups, and each group holds a `hooks` list. Agent frontmatter uses the same shape. A bare `- type: command` directly under an event is dropped with `Hook matcher "hooks" must be an array of hook entries`. Under `PreToolUse` or `PermissionRequest` that mistake makes Claude Code apply nothing from the agent file.

## Input

The event arrives as JSON on stdin. Tool events carry `tool_name`, `tool_input`, and `tool_response`. A hook that reads `tool`, `tool_result`, or `output` gets empty values and never fires.

stdin and stdout are always pipes, so `isatty()` is always false. Detect the session type from `SSH_CONNECTION`, `SSH_TTY`, or `TMUX`.

## Output

| Goal | Output |
|---|---|
| Add context | `context_output(event, text)`: JSON `hookSpecificOutput.additionalContext` |
| Show the user a message verbatim | `user_message_output(event, msg)` |
| Nothing to report | `empty_output(event)` |
| Block a tool call | exit 0 with `hookSpecificOutput.permissionDecision: "deny"` and `permissionDecisionReason` |

Plain stdout reaches the model only for `SessionStart` and `UserPromptSubmit`. For tool events it shows in the transcript only.

`pipeline-phase-gate.py` still blocks with exit 2. New gates use the JSON deny.

## Known traps

- `gh pr checks --json` has no `conclusion` field. Use `bucket` (`pass`, `fail`, `pending`, `skipping`, `cancel`).
- Keep one hook per class of check. Two scanners for the same problem report it twice.
- Advisory text that looks like an error can be recorded as one by the error hooks. Emit structured JSON.
- `Stop` fires after every turn, not at the end of the session. Use `SessionEnd` for that.

## Check

```bash
python3 scripts/register-hook.py list
python3 scripts/register-hook.py validate   # missing files, missing or millisecond timeouts
python3 scripts/smoke-test-hooks.py
```
