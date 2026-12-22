# Hook development

Load this to write or debug a Python hook. Registration, event keys, and timeouts: `references/toolkit-governance/hook-standardization.md`. Telemetry tables and API: `references/hook-development/telemetry-database.md`. For a full build, run `skills/process/workflow/references/hook-development-pipeline.md`.

## Rules

- **Fail open.** Exit 2 blocks the tool call, and Python can exit 2 on its own. An advisory hook exits 0 on every path, including import errors: import non-stdlib modules inside `main()` or in their own `try`.

  ```python
  if __name__ == "__main__":
      try:
          main()
      except Exception as e:
          debug_log(f"Fatal error: {e}")
      finally:
          sys.exit(0)
  ```

- **Gates deny with JSON**, not an exit code. See `_block` in `hooks/pretool-unified-gate.py`. A gate must decide what a crash does, and say so in its docstring.
- **Stay under 50 ms.** Hooks run on every matching tool call. Check the event and tool first, return early, and load nothing you do not need.
- **Write state atomically:** write to a temp file, then rename. For SQLite, set `PRAGMA busy_timeout` on every connection a hook opens and keep WAL mode.
- **Speak only when there is a signal.** Use `context_output(event, text).print_and_exit()` or `empty_output(event).print_and_exit()` from `hooks/lib/hook_utils.py`.
- **Record, never edit.** A hook may write telemetry. It must not change a skill or reference file, or git state.
- **Redact.** Write debug logs through `append_hook_debug_log` in `hook_utils.py`, and only when `CLAUDE_HOOKS_DEBUG` is set. Never open a fixed `/tmp` path yourself.
- **Keep agent-specific text out of `UserPromptSubmit`.** That event fires before `/do` picks a worker or skill.

## Build order

1. Write `hooks/<name>.py` and stamp the version guard: `python3 scripts/hook-pyguard.py --apply --file hooks/<name>.py`.
2. Run it on empty and malformed input. It must exit 0: `python3 hooks/<name>.py < /dev/null`.
3. Time it on a real event. Show the number.
4. Add tests in `hooks/tests/`.
5. Deploy to `~/.claude/hooks/`, then register in the repo's `.claude/settings.json`. `scripts/register-hook.py add` keeps that order; `register-hook.py validate` finds missing files and bad timeouts.
6. Run `python3 scripts/smoke-test-hooks.py`.

`pyrun.sh` skips a registered hook whose file is missing. A bare `python3 missing.py` command exits 2 and blocks every tool call, so never register one.

## Classifying free text as an outcome

Decide which false result is cheap. A missed acceptance stays neutral and costs little; a false acceptance corrupts the route-health rate. Guard the costly side with all of these, and test both directions with golden fixtures:

1. The marker must lead the prompt.
2. A negation near the marker makes it neutral.
3. A prompt that opens with a task verb is a new request: neutral.
4. "if", "when", or "should" makes it neutral.
5. A long clause after the marker makes it neutral.

Working example: `hooks/routing-outcome-finalizer.py`.

## Ask first

Get the user's confirmation before a telemetry schema change or a hook that would write to a component file.
