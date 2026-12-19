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

### Three sources, no restart

Every blocking hook reads its bypass through `bypass_source()` in [`lib/bypass.py`](lib/bypass.py), so each one accepts the same three sources:

| Source | Example | Scope | Hooks |
|---|---|---|---|
| Session env | `BRANCH_SAFETY_BYPASS=1 claude` | Every call in the session; needs a restart to change | All |
| Inline prefix | `BRANCH_SAFETY_BYPASS=1 git commit -m x` | Only the shell segment it prefixes | Hooks that gate Bash |
| Session grant | `python3 scripts/hook-bypass.py grant PLAN_GATE_BYPASS` | This session, 10 minutes by default, 60 at most | All |

The inline prefix counts only as a leading assignment of a shell segment, and only for that segment: `X=1 git commit -m a && git commit -m b` is not bypassed, because the second commit has no prefix. The name inside a quoted string, an `echo`, or an `export` does not count.

Hooks that gate Edit, Write, Agent, or Stop see no Bash command, so the grant is their no-restart path. Run it from the agent's Bash tool:

```bash
python3 scripts/hook-bypass.py grant PLAN_GATE_BYPASS --minutes 10
python3 scripts/hook-bypass.py list
python3 scripts/hook-bypass.py revoke PLAN_GATE_BYPASS
```

A grant is a file at `~/.claude/state/hook-bypass/<session id>/<NAME>.json` (mode 600) holding an expiry. It covers only the session that made it: the script reads `CLAUDE_CODE_SESSION_ID`, and a hook honors the grant only when the event's `session_id` matches. It is not single-use, because a hook checks before it knows whether it would block. Every grant and revoke is appended to `audit.log` in the same directory. Every deny message names the override for its hook.

Only the user may authorize a bypass: an agent uses one only when the user says so for the current task, and reports which one it used (AGENTS.md, "Hook Contract").

Non-blocking hooks (context injectors, recorders) stay env-only. The seven `pretool-unified-gate.py` guards (`DANGEROUS_GUARD_BYPASS`, `SENSITIVE_FILE_GUARD_BYPASS`, `PUBLIC_SERVER_GUARD_BYPASS`, `SYSADMIN_GUARD_BYPASS`, `GUARD_INTEGRITY_BYPASS`, `CLAUDE_LINK_GATE_BYPASS`, `CREATION_GATE_BYPASS`) also stay env-only on purpose, so no agent can switch them off mid-session. A prefix on the command does not turn them off. Do not convert them without an explicit user request.

`pretool-unified-gate.py` judges these two groups by each command a shell line runs, so the same words in a heredoc body, a commit message, or an `echo` or `grep` argument pass:

| Group | Denied | Allowed |
|---|---|---|
| Credential reads | `cat`, `head`, `tail`, `less`, `more`, `grep`, `rg`, `sed`, `awk`, `source`, `.`, the source of `cp`, `< file`, and inline python or node code that opens `.env`, `.env.*`, private SSH keys, `~/.aws`, `~/.gnupg`, `*.pem`, `*.key`, or a token file | `.env.example`, `.env.sample`, `.env.template`, `.env.dist`, `*.pub`, `known_hosts`, `ssh -i` and `scp -i`, metadata commands such as `ls`, `stat`, `test -f`, and `wc -c`, and a program that opens its own credential file |
| Irreversible operations | `git stash drop` and `clear`, `gh repo delete`, `npm`, `pnpm`, and `yarn publish`, `systemctl stop`, `disable`, and `mask`, `crontab -r`, `DROP TABLE` or `DELETE FROM` without `WHERE` through `sqlite3`, `psql`, or `mysql`, `ssh -R`, and `rm -rf` of a repository root or a tracked top-level directory | `npm publish --dry-run`, `systemctl restart`, `rm -rf` of build output such as `node_modules` or `dist`, and anything under `/tmp` or `$TMPDIR` |

The Read tool only warns on a credential file. A `.guard-whitelist` entry that equals the whole command allows an irreversible operation; it does not allow a credential read.

A new hook must follow the same pattern: a module constant `_BYPASS_ENV = "<HOOK_NAME>_BYPASS"`, checked with `os.environ.get(_BYPASS_ENV) == "1"` at the top of `main()`. A new blocking hook also calls `bypass_source(_BYPASS_ENV, ..., session_id=event.get("session_id"))` after it parses the event and appends `bypass_hint()` to its deny reason. [`tests/test_every_hook_has_bypass.py`](tests/test_every_hook_has_bypass.py) fails when any `hooks/*.py` lacks a bypass, or when a listed blocking hook skips `bypass_source()`.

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
