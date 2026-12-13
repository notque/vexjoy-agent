# Hooks

Hooks are event-driven Python programs that extend Claude Code at lifecycle boundaries. They enforce safety rules, add context, record telemetry, and run maintenance checks. Most remain silent unless they block an action or have useful context to add.

This page explains the hook system. The authoritative inventory is [`.claude/settings.json`](../.claude/settings.json), which records each enabled hook, its event, and any tool matcher. The scripts themselves live in this directory; tests live in [`hooks/tests/`](tests/).

## Lifecycle

```text
session starts -> prompt submitted -> tool selected -> tool runs -> response stops
     |                 |                  |              |
 SessionStart   UserPromptSubmit     PreToolUse      PostToolUse

context compaction: PreCompact -> compact -> PostCompact
subagent lifecycle: SubagentStart -> SubagentStop
session outcomes:   Stop | SessionEnd
```

The installed configuration currently uses these events:

| Event | When it runs | Typical use |
| --- | --- | --- |
| `SessionStart` | A session starts or resumes | Sync files and inject environment or project context |
| `UserPromptSubmit` | Before Claude processes a prompt | Add routing, review, or pipeline context |
| `PreToolUse` | Before a matched tool executes | Enforce safety gates or issue advisory warnings |
| `PostToolUse` | After a matched tool completes | Scan changes, record telemetry, or refresh indexes |
| `PreCompact` | Before context compression | Preserve state that must survive compaction |
| `PostCompact` | After context compression | Restore bounded session context |
| `SubagentStart` | Before a subagent begins | Add parent-session context |
| `SubagentStop` | When a subagent finishes | Check completion state and record outcomes |
| `Stop` | After a normal response cycle ends | Check toolkit drift and resolve pending state |
| `SessionEnd` | When the session ends | Resolve every routing outcome still pending |

`PreToolUse` hooks may block a tool call; advisory hooks allow it to continue. Other events have event-specific response contracts. No toolkit `Stop` or `SubagentStop` hook blocks today. [Gates in Every Repo](../docs/start-here.md#gates-in-every-repo) lists the hooks that do block and what each one blocks. Check the corresponding script and tests before changing exit behavior or output fields.

## Organization

Hook filenames describe their position and purpose:

- `pretool-*` and `posttool-*` run around tool calls.
- `precompact-*` and `postcompact-*` run around context compression.
- `session-*` handle session startup, context, or summaries.
- `routing-*` record and resolve request-routing outcomes.
- `*-gate` hooks enforce a condition; advisory scanners report without blocking. `pretool-dispatch-spec-gate` denies by default and can be downgraded to advisory warn-only with `DISPATCH_SPEC_GATE_MODE=warn`.
- Files in [`lib/`](lib/) provide shared input handling, output formatting, telemetry, and database access.

Some files remain as compatibility stubs after their behavior moved elsewhere. A stub should say so in its module documentation and should not be inferred to be active merely because the file exists. Registration in [`.claude/settings.json`](../.claude/settings.json) determines whether a hook runs.

## Common capabilities

The active hook set includes four broad kinds of behavior:

| Capability | Examples |
| --- | --- |
| Safety and policy | Branch protection, CI merge checks, configuration protection, ADR and implementation gates |
| Context injection | AFK posture, operator profile, task registry, session memory |
| Quality checks | Security scans, prompt-injection scans, frontmatter checks, index synchronization |
| Telemetry and state | Usage tracking, routing outcomes, task registry, session reads |

Use the registration file rather than this table when you need an exhaustive list. Historical implementation notes are retained in [`docs/legacy.md`](docs/legacy.md); they are background, not the current inventory.

## Bypass

Every hook reads an environment variable that turns it off, so a misbehaving hook never needs a `settings.json` edit. Set the variable to `1` in the environment that launches Claude Code, and the hook exits 0 with no output.

```bash
SESSION_CONTEXT_BYPASS=1 claude
```

The default name is the hook filename in upper case, with `-` replaced by `_`, plus `_BYPASS`: `hooks/session-context.py` reads `SESSION_CONTEXT_BYPASS`. Older hooks keep their own names, such as `BRANCH_SAFETY_BYPASS`, `PLAN_GATE_BYPASS`, `VEXJOY_DRIFT_GUARD_DISABLE`, and `VEXJOY_SECURITY_REVIEW_SKIP`. Find the exact name with `grep -n "_BYPASS\|_DISABLE\|_SKIP" hooks/<hook>.py`. Set `CLAUDE_HOOKS_DEBUG=1` to print a line to stderr when a bypass fires.

### Inline bypass (no restart)

A hook that gates Bash commands also accepts its bypass as a prefix on the gated command itself, so an agent the owner told to bypass does not need a restart:

```bash
VEXJOY_SECURITY_REVIEW_SKIP=1 git commit -m "..."
```

The prefix counts only as a leading assignment of a shell segment, and only for that segment: `X=1 git commit -m a && git commit -m b` is not bypassed, because the second commit has no prefix. The name inside a quoted string, an `echo` or an `export` does not count. Hooks check both sources through `bypass_source()` in [`lib/bypass.py`](lib/bypass.py). Only the owner authorizes a bypass (`/home/feedgen/AGENTS.md`, "Hook Contract").

A new hook must follow the same pattern: a module constant `_BYPASS_ENV = "<HOOK_NAME>_BYPASS"`, checked with `os.environ.get(_BYPASS_ENV) == "1"` at the top of `main()`. [`tests/test_every_hook_has_bypass.py`](tests/test_every_hook_has_bypass.py) fails when any `hooks/*.py` lacks one.

## Development

All hooks receive an event payload as JSON on standard input. Output and exit behavior depend on the event: use the helpers in [`lib/hook_utils.py`](lib/hook_utils.py) and safe input handling in [`lib/stdin_timeout.py`](lib/stdin_timeout.py) instead of creating a new protocol. Hooks on frequent events should target less than 50 ms unless their documented operation necessarily performs external work.

For a new hook:

1. Use the `hook-development-pipeline` (`SPEC -> IMPLEMENT -> TEST -> REGISTER -> DOCUMENT`).
2. Add focused tests under [`hooks/tests/`](tests/).
3. Add a bypass env var (see Bypass).
4. Register the hook under the correct event and matcher in [`.claude/settings.json`](../.claude/settings.json).
5. Run the hook tests and health checks.
6. Benchmark hooks that run on prompts or tool calls.

Useful checks:

```bash
pytest -q hooks/tests
python3 scripts/validate-hook-health.py
python3 scripts/benchmark-hooks.py
```

Treat the tests and the registered command as the contract. In particular, preserve whether a hook is blocking or advisory, keep fail-open behavior where specified, and avoid adding output to hooks that are intentionally silent.
