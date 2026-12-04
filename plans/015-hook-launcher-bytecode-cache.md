# Plan 015: every Python hook loads from cached bytecode, and vexgate's Python fallback skips the second shell

> **Executor instructions**: follow this plan step by step. Run every
> verification command and confirm the expected result before the next step.
> If a STOP condition occurs, stop and report. Do not improvise. Do not run
> any step marked OWNER-GATED. A reviewer dispatched you and maintains
> `plans/README.md`; do not edit it.
>
> **Drift check (run first)**: `git diff --stat 4dd6e55c..HEAD -- hooks/lib/pyrun.sh hooks/gate/ hooks/tests/test_pyrun_vexgate.py`
> If an in-scope file changed, compare the "Current state" excerpts with the
> live code. A mismatch is a STOP condition.

## Status

- **Priority**: P1
- **Effort**: M
- **Risk**: MED (every hook runs through the launcher; a broken launcher must never block or pass every call)
- **Depends on**: none (builds on commit `4dd6e55c`, which added `hooks/gate/`)
- **Category**: perf
- **Kind**: fix
- **Planned at**: commit `4dd6e55c`, 2026-12-04

## Why this matters

Python never caches bytecode for the script it runs as `__main__`, so every
hook call recompiles the whole hook file from source. Hook files are large
(`hooks/pretool-unified-gate.py` is 3,956 lines). Measured on this host (median
of 15, plain `ls -la` PreToolUse Bash payload):

| Hook | `python3 hook.py` | loaded via `SourceFileLoader` (bytecode cached) |
|---|---|---|
| `pretool-unified-gate.py` | 70.4 ms | 53.2 ms |
| `pretool-review-before-push-gate.py` | 61.2 ms | 46.9 ms |
| `posttool-session-reads.py` | 41.7 ms | 40.5 ms |

Output and exit code were identical. `pretool-unified-gate.py` runs on every
Bash, Read, Write and Edit call and is the slowest hook on the Bash critical
path, so this cuts the wait on every Bash call by about 17 ms and every other
hook by its compile time.

Second cost: when `vexgate` (the Go fast path, `hooks/gate/`) cannot prove a
hook is a no-op, it runs `sh pyrun.sh` again with `VEXJOY_GATE_INNER=1`, which
adds a second `sh` start and the Python lookup: +4 to +16 ms on those calls.

## Current state

- `hooks/lib/pyrun.sh`: the launcher every registered hook command runs
  (`sh "$HOME/.claude/hooks/lib/pyrun.sh" "$HOME/.claude/hooks/<hook>.py"`).
  - Lines 17-22: a missing hook file exits 1 (never 2: exit 2 is a PreToolUse
    block). Keep this.
  - Lines 27-39: fast path into `vexgate --pyrun "$0" "$@"` for 11 hook names.
  - Lines 41-72: Python selection (installer pin `~/.claude/vexjoy/bin/python3`
    as symlink or script pin; then `python3.14`..`python3.10`, homebrew,
    `/usr/local/bin/python3`, `python3`, `python`), each ending in
    `exec "$p" "$@"`.
- `hooks/gate/spawn.go`, `spawn_unix.go`, `spawn_linux.go`,
  `spawn_windows.go`, `spawn_nolinux.go`: how vexgate runs Python today
  (re-runs `sh <pyrun> <hook>` with `VEXJOY_GATE_INNER=1`). Read them first.
- `hooks/gate/README.md`: the audit table and design. Read the top section.
- Every hook starts with a version guard marked `# vexjoy-pyguard` (example:
  `hooks/jev-model-route-userprompt.py:20-35`) that re-execs under Python 3.10+
  using `__file__`. A launcher must keep `__file__` equal to the hook path.
- Hooks import shared code from `hooks/lib` by putting their own directory on
  `sys.path` (example: `hooks/jev-model-route-userprompt.py:50-64`), so
  `sys.path[0]` must be the hook's directory, as with `python3 hook.py`.
- `pyrun.sh` is also used for non-hook scripts with arguments. Apply the
  launcher only when `$1` ends in `.py`.

Reference prototype that produced the table above (not repo code):

```python
import sys, os, importlib.machinery, importlib.util
path = sys.argv[1]; sys.argv = sys.argv[1:]; sys.path[0] = os.path.dirname(path)
loader = importlib.machinery.SourceFileLoader('__main__', path)
spec = importlib.util.spec_from_file_location('__main__', path, loader=loader)
mod = importlib.util.module_from_spec(spec); sys.modules['__main__'] = mod
loader.exec_module(mod)
```

Conventions: POSIX `sh` only in `pyrun.sh` (it also runs under Git Bash on
Windows); Python files stdlib-only and importable on Python 3.8 so the hook's
own guard can still re-exec; Go code matches `hooks/gate/spawn*.go` style with
build tags per OS.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Lint | `ruff check . --config pyproject.toml` | exit 0 |
| Format | `ruff format --check . --config pyproject.toml` | exit 0 |
| Types | `mypy hooks/lib scripts/vexinstall scripts/lib` | exit 0 |
| Hook tests | `python3 -m pytest hooks/tests -q -n 4` | all pass |
| Go | `cd hooks/gate && go vet ./... && go test ./...` | exit 0 |
| Cross-compile | `sh hooks/gate/tools/crossbuild.sh` | 6 targets build |
| Parity | `python3 hooks/gate/tools/parity.py --help` then run it as its help says | 0 mismatches |
| Bench | `python3 hooks/gate/tools/bench.py --help` then run it as its help says | numbers to report |

Run benchmarks at `nice -n 10`.

## Scope

**In scope:**
- `hooks/lib/hookrun.py` (create): the launcher.
- `hooks/lib/pyrun.sh`: route `.py` targets through `hookrun.py`.
- `hooks/gate/*.go`: pass-through runs Python directly instead of `sh pyrun.sh`.
- `hooks/gate/README.md`, `hooks/gate/tools/parity.py`, `hooks/gate/tools/bench.py`.
- `hooks/tests/test_pyrun_vexgate.py`, `hooks/tests/test_hookrun.py` (create).

**Out of scope:** every `hooks/*.py` hook body; `.claude/settings.json`; the
installed `~/.claude`; `hooks/gate/rules.go` skip rules and `pins.json`.

## Git workflow

- Work on the branch you are given. One commit at the end. Message style: one
  lowercase past-tense line, e.g. `added a bytecode-cached hook launcher so
  hooks stop recompiling from source on every call`, then a blank line,
  `Verified-By: tests`, then
  `Claude-Session: https://claude.ai/code/session_01Abga1tQ8oGgKQRRdGubGMc`.
- Do not push, open a PR, or merge.

## Steps

### Step 1: write `hooks/lib/hookrun.py`

Usage: `python hookrun.py <hook.py> [args...]`. Behaviour must match
`python <hook.py> [args...]` for the hook: `__name__ == "__main__"`,
`__file__` = hook path as given, `sys.argv` = `[hook, args...]`,
`sys.path[0]` = hook's directory (replacing hookrun's own directory),
`sys.modules["__main__"]` = the hook module, exceptions and `SystemExit`
propagate unchanged, tracebacks show the hook's path. If loading through
`SourceFileLoader` raises before the hook's code starts (for example an
`ImportError` inside `importlib` on an odd Python), fall back to
`runpy.run_path(hook, run_name="__main__")` with the same argv and path.
Bytecode goes to the normal `__pycache__`; an unwritable cache must still run
the hook (Python handles this; test it).

**Verify**: `echo '{"session_id":"t","hook_event_name":"PreToolUse","tool_name":"Bash","tool_input":{"command":"ls"}}' | python3 hooks/lib/hookrun.py hooks/pretool-unified-gate.py; echo rc=$?` → same stdout, stderr and rc as the same input piped to `python3 hooks/pretool-unified-gate.py`.

### Step 2: route `pyrun.sh` through the launcher

After the Python is chosen, when `$1` ends in `.py` and
`hooks/lib/hookrun.py` (resolve it beside `pyrun.sh`, i.e. `${0%/*}/hookrun.py`)
exists and is readable, exec `"$p" "<dir>/hookrun.py" "$@"`; otherwise exec
`"$p" "$@"` as today. A missing or unreadable `hookrun.py` must fall back to
the direct path, never exit 2. Keep lines 17-22 unchanged. `VEXJOY_HOOKRUN=off`
disables the launcher (rollback switch). Keep every existing selection branch.

**Verify**: `python3 -m pytest hooks/tests/test_pyrun_vexgate.py -q` → pass, plus the new cases in Step 4.

### Step 3: vexgate runs Python directly on pass-through

Today vexgate re-runs `sh pyrun.sh` with `VEXJOY_GATE_INNER=1`. Change
`pyrun.sh` to resolve the Python first and hand it to vexgate (for example
`VEXJOY_GATE_PY="$p"` in the environment, or an argument), so vexgate spawns
`<python> <hooks/lib/hookrun.py> <hook.py>` with the buffered stdin, passing
stdout, stderr, and exit code through exactly as now. Python selection logic
stays in `pyrun.sh` only; do not port it to Go. If the handed-over Python is
missing or not executable, vexgate falls back to today's `sh pyrun.sh` path.
Keep the Linux parent-death signal and Windows behaviour from `spawn_*.go`.

**Verify**: `cd hooks/gate && go vet ./... && go test ./...` → exit 0; `sh hooks/gate/tools/crossbuild.sh` → 6 targets build.

### Step 4: tests

`hooks/tests/test_hookrun.py` (model after `hooks/tests/test_pyrun_vexgate.py`):
- `__name__`, `__file__`, `sys.argv`, `sys.path[0]` match a direct run (use a
  tiny temp hook that prints them as JSON).
- `sys.exit(2)` with stderr text propagates rc 2 and the text.
- An uncaught exception gives the same rc (1) and a traceback naming the hook file.
- A read-only `__pycache__` still runs the hook.
- A hook that imports a sibling module from `hooks/lib` the way real hooks do works.
- The `pyguard` re-exec still works (simulate by running a real hook).
- `pyrun.sh` with `hookrun.py` removed (temp copy of `hooks/lib`) runs the hook directly; with `VEXJOY_HOOKRUN=off` likewise.

Extend `hooks/tests/test_pyrun_vexgate.py`: pass-through via handed-over
Python gives identical output; a bogus handed-over path falls back.

**Verify**: `python3 -m pytest hooks/tests/test_hookrun.py hooks/tests/test_pyrun_vexgate.py -q` → all pass.

### Step 5: parity across every registered hook

Run the existing parity tool (`hooks/gate/tools/parity.py`) or extend it so it
compares, for EVERY hook registered in `.claude/settings.json` (all events,
not only the 11 gated ones), direct `python3 <hook>` against `sh pyrun.sh
<hook>` with the launcher, on its synthetic corpus plus payloads for each
event type it lacks (SessionStart, UserPromptSubmit, PreToolUse
Write/Edit/Read/Agent, PostToolUse Write/Edit/Agent, Stop, SubagentStop,
PreCompact). Use an isolated temp HOME as the tool already does. Ignore only
fields that legitimately differ run to run (timestamps, temp paths); list
every such normalisation in the README.

**Verify**: parity reports 0 mismatches across all registered hooks.

### Step 6: benchmark and document

Run `hooks/gate/tools/bench.py` (extend if needed) at `nice -n 10`, 20+ runs,
old (`4dd6e55c` behaviour: `VEXJOY_HOOKRUN=off`) vs new, for these groups:
PreToolUse Bash, PostToolUse Bash, PreToolUse Edit, UserPromptSubmit.
Report wall and CPU median and p95 per group. Add a "Launcher" section to
`hooks/gate/README.md`: what it does, the rollback switch, and the numbers.

**Verify**: the README section exists; numbers are in your report.

### Step 7: full checks and commit

**Verify**: lint, format, mypy, `python3 -m pytest hooks/tests -q -n 4`, and Go
commands all exit 0; `git status --short` lists only in-scope files; then commit.

## Test plan

Covered in Steps 4-5. Expected new tests: at least 7 in `test_hookrun.py`, 2 in
`test_pyrun_vexgate.py`.

## Done criteria

- [ ] `python3 -m pytest hooks/tests -q -n 4` exits 0
- [ ] `ruff check`, `ruff format --check`, `mypy` (commands above) exit 0
- [ ] `go vet`, `go test`, crossbuild exit 0
- [ ] Parity over every registered hook: 0 mismatches
- [ ] Bench shows PreToolUse Bash wall median lower than with `VEXJOY_HOOKRUN=off`
- [ ] `git status --short` clean after the commit; only in-scope files changed

## STOP conditions

- Any hook behaves differently under the launcher and the fix would need a hook body edit.
- The launcher makes any group slower in the benchmark.
- A missing `hookrun.py` would cause exit 2 or block a tool call.
- A step would need touching the installed `~/.claude`, `settings.json`, or a live hook to get past a block.

## Maintenance notes

- New hooks need nothing: `pyrun.sh` routes every `.py` target.
- If a hook ever inspects `__spec__` or `__loader__`, it will see the launcher's
  `SourceFileLoader`; re-run parity after such a change.
