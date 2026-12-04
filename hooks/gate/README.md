# vexgate: compiled fast path for Bash hooks

Every hook command runs `sh "$HOME/.claude/hooks/lib/pyrun.sh" "$HOME/.claude/hooks/<hook>.py"`.
Most of a hook's cost is python start-up (about 26 ms bare, 40 to 80 ms with imports), and most
Bash calls are ones the hook ignores. `vexgate` is a small Go binary that answers those calls
without starting python. Every other call still runs the same python hook, so no check is
removed or rewritten.

## How it runs

1. `pyrun.sh` keeps its missing-hook rule (exit 1) first, then resolves the installer pin
   (`~/.claude/vexjoy/bin/python3`, symlink or script pin) with shell builtins only.
2. When the hook has a rule (a `case` list in `pyrun.sh`, kept equal to `rules.go` by
   `TestPyrunRoutesExactlyTheGatedHooks`) and `~/.claude/vexjoy/bin/vexgate` (or `vexgate.exe`)
   exists and is executable, `pyrun.sh` execs `vexgate --pyrun <pyrun.sh> <hook.py>`. No binary,
   or a hook with no rule, means no change: those hooks never pay for the gate.
3. `vexgate` reads stdin once and looks up the hook's rule below.
4. When the rule proves python is a no-op for this input, `vexgate` prints exactly what python
   prints on that path (nothing, or one fixed JSON line) and exits 0.
5. Otherwise it runs python itself: `pyrun.sh` hands over the resolved pin as `VEXJOY_GATE_PY`,
   and `vexgate` runs `<python> <lib/hookrun.py> <hook.py>` (see "Launcher"), feeds it the same
   stdin bytes, and passes stdout, stderr, and the exit code through. It falls back to
   `sh <pyrun.sh> <hook.py>` with `VEXJOY_GATE_INNER=1` when there is no pin, when the python, the
   hook, or the launcher is not a file `vexgate` can see (a Git Bash `/c/...` path on Windows), or
   when the start fails; `pyrun.sh` then sees the marker, skips the gate, and picks python exactly
   as before. Neither variable reaches the hook.

Settings stay unchanged. Claude Code still runs each hook as its own process and merges results.

## Fail closed

`vexgate` runs python for any of these:

| Condition | Why |
|---|---|
| Hook not in the rule table | No audit |
| Pinned file changed (`pins.json`) | The audited code is not the code python would run |
| Extra hook arguments | Rules assume the registered command |
| `CLAUDE_HOOKS_DEBUG` or the hook's bypass variable set | These print or log on paths the rules skip |
| `VEXJOY_GATE=off` | Kill switch |
| Stdin empty, over 1 MiB, not closed within 2 s, or not valid UTF-8 | Python's read or decode could differ |
| Non-ASCII stdin when python may not decode it as UTF-8 (Windows without `PYTHONUTF8=1`, non-UTF-8 locale, `PYTHONIOENCODING`) | Same bytes, different text |
| JSON parse error, trailing data, `NaN`, nesting over 64, top level not an object | Python's `json` and recursive helpers can differ or raise |
| `tool_name` not `Bash`, `tool_input` not an object, `command` missing or not a string | Rules read only the normal shape |
| `command` holds a byte outside printable ASCII, tab, LF, CR | Python's `\s`, `\b`, `IGNORECASE`, and `str.lower()` are Unicode-aware |

`pins.json` holds the SHA-256 of each gated hook and of every `hooks/lib` module it imports,
transitively, with CRLF folded to LF. Any edit to those files sends the hook back to python until
its row below is re-audited and the pins regenerated:

```sh
cd hooks/gate && go run . -pins ../ > pins.json
```

`TestPinsMatchRepo` (and `hooks/tests/test_vexgate_go.py`) fails while the pins are stale.

## Audit

Each rule tests a necessary condition for the hook to do anything: if the condition is false,
python provably reaches its early exit. All word tests run on the lower-cased command, which is a
superset of both the case-sensitive and the `IGNORECASE` python test. Before its early exit no
gated hook writes a file, runs a subprocess, or prints, except where the table says.

| Hook | Event | Python is a no-op when | Go rule (skip when) | Output on skip | Side effects skipped |
|---|---|---|---|---|---|
| `pretool-branch-safety.py` | Pre Bash | `GIT_COMMIT_RE` (ends in `commit`, `IGNORECASE`) does not match | no `commit` | none | none |
| `ci-merge-gate.py` | Pre Bash | `"gh" not in cmd_lower or "merge" not in cmd_lower` | no `gh` or no `merge` | none | none |
| `pretool-review-before-push-gate.py` | Pre Bash | `_QUICK_RE` (`\bpush\b\|\bgh(\.exe)?\b`, `IGNORECASE`) does not match | no `push` and no `gh` | none | none |
| `pretool-ruff-format-gate.py` | Pre Bash | `_push_cwds()` finds no shlex token equal to `push` | no `push` after removing `'`, `"`, `\` (shlex drops them); no `~` in the command; `cwd` (or `CLAUDE_PROJECT_DIR`) is plain and does not start with `~` | none | none |
| `pretool-private-name-leak-gate.py` | Pre Bash | `_CMD_RE` does not match; each branch holds `commit`, `push`, or `gh` | no `commit`, `push`, or `gh` | none | none |
| `security-review-hook.py` | Pre Bash | `hook_event_name == "PreToolUse"` and `GIT_COMMIT_RE` does not match | `hook_event_name` is `PreToolUse` and no `commit` | none | none |
| `pretool-commit-verification-gate.py` | Pre Bash | `"git" not in command or "commit" not in command` | no `git` or no `commit` | none | none |
| `adr-lifecycle-on-merge.py` | Post Bash | `_command_has_merge()`: `"merge" not in command` | no `merge` | `empty_output("PostToolUse")` line | none |
| `posttool-rename-sweep.py` | Post Bash | `"git mv" not in command` | no `git mv` (exact) | none | none |
| `posttool-bash-injection-scan.py` | Post Bash | no `_WRITE_PATTERNS` match; each needs `>`, `tee`, or `cp` | no `>`, `tee`, or `cp` | `empty_output("PostToolUse")` line | none |
| `posttool-session-reads.py` | Post Bash | `_READ_CMD_RE` (`^\s*(cat\|sed\|head\|tail\|less\|bat)\b`) does not match, so no path is recorded and `.claude/session-reads.txt` is untouched | command, after leading whitespace, does not start with any of the six words | none | none: the hook writes only when it records a path |

The empty-output line is `{"hookSpecificOutput": {"hookEventName": "PostToolUse"}}` plus a
newline (`\r\n` on Windows, as python's text-mode stdout writes it).

### Always python

| Hook | Why |
|---|---|
| `pretool-unified-gate.py` (Bash, Write, Edit, Read) | Six Bash checks (dangerous commands, secrets, sysadmin footguns, public dev servers, `.gitignore`, git submission) span about 200 patterns, several print stderr advisories on allow paths, and no short substring is a proven precondition for all of them. It is the safety core; a rule needs its own audit. |
| `posttool-session-reads.py` on `Read` | Every Read records a path. |
| Every Write, Edit, Agent, and Skill hook | Not audited in this pass. |

### Known differences

| Case | Python | vexgate | Impact |
|---|---|---|---|
| Ruff gate, a `cd` or `git -C` path that is a symlink loop, on python 3.12 or older | `Path.resolve()` raises; `hook_error` prints `HOOK-ERROR` and exits 0 | exits 0 silently | Lost error line only; neither blocks |
| Python older than 3.10 (the `vexjoy-pyguard` block) | Every gated hook exits 2 on every call | Skipped calls pass; calls that reach python still block | Plain calls no longer blocked by a broken install |
| Hook killed on timeout | Python dies with the hook | Linux: python gets SIGTERM via `Pdeathsig`; macOS and Windows: forwarded SIGINT, SIGTERM, SIGHUP, but a SIGKILL of the gate leaves python to finish | A late python run's output goes nowhere |

## Build, check, and switch on

```sh
cd hooks/gate
go vet ./... && go test ./...
sh tools/crossbuild.sh                       # linux, darwin, windows x amd64, arm64
go build -trimpath -o ~/.claude/vexjoy/bin/vexgate .    # switch on (vexgate.exe on Windows)
```

`./install.sh` builds it when `go` is installed (`VEXJOY_NO_VEXGATE=1` skips the build and
removes the binary). Roll back by deleting the binary or by setting `VEXJOY_GATE=off`:

```sh
rm -f ~/.claude/vexjoy/bin/vexgate ~/.claude/vexjoy/bin/vexgate.exe
```

To see a decision without running anything:

```sh
echo '{"tool_name":"Bash","tool_input":{"command":"ls"}}' | vexgate -explain ~/.claude/hooks/ci-merge-gate.py
```

## Launcher

Python never caches bytecode for the script it runs as `__main__`, so `python hook.py` recompiles
the whole hook on every call (`pretool-unified-gate.py` is about 4,000 lines). `pyrun.sh` runs
every `.py` target as `<python> hooks/lib/hookrun.py <hook.py> [args]` instead. `hookrun.py` loads
the hook through `SourceFileLoader`, which reads and writes the normal `__pycache__`, and runs it
with the state a direct run gets: `__name__ == "__main__"`, absolute `__file__`, `__loader__`,
`__spec__ = None`, `sys.argv == [hook, args...]`, `sys.path[0]` = the hook's real directory, and
`sys.modules["__main__"]`. `SystemExit` and exit codes pass through; an uncaught exception prints
the same traceback as a direct run (launcher frames dropped) and exits 1. If the loader fails
before the hook's code starts, the hook runs through `runpy.run_path`. An unwritable `__pycache__`
only skips the cache write.

Rollback: `VEXJOY_HOOKRUN=off` runs every hook directly, as before. A missing or unreadable
`hookrun.py` does the same, so a partial deploy never blocks. `vexgate` honours both on its
pass-through.

Parity, `tools/parity.py --launcher`: every python hook registered in `.claude/settings.json` (52
registrations, 48 hooks, 10 events), direct `<python> <hook>` against `sh pyrun.sh <hook>` with
the same python, on the Bash corpus plus built-in payloads for SessionStart, UserPromptSubmit,
PreToolUse Write/Edit/MultiEdit/NotebookEdit/Read/Agent, PostToolUse Write/Edit/Read/Agent/Skill,
Stop, SubagentStart, SubagentStop, PreCompact, PostCompact, and SessionEnd: 1,497 cases, 0
mismatches in exit code, stdout, stderr, or state. Each case gets a fresh HOME, work dir, and
TMPDIR per side, and its own session id per side, because some hooks keep state under fixed
`/tmp` paths keyed by session id (`/tmp/.claude-backups`, `/tmp/claude-*-<session>.state`,
`/tmp/vexjoy-model-routing-state`); the tool removes those entries after the run.
`VEXJOY_MODEL_ROUTING_STATE_DIR` and `CLAUDE_ROUTING_STATE_DIR` point into the case TMPDIR. The
real `pretool-file-backup.py` runs too, and like any first Edit of a session it prunes
`/tmp/.claude-backups` session dirs older than 7 days. Payloads carry no API keys, so the Jev
hooks never reach the network. The only normalisations, applied to output and state on both sides:

| Replaced | With | Why |
|---|---|---|
| The case's temp root | `<ROOT>` | Each side runs in its own directory |
| The per-side session tag (`parity-<run><side>-`) | `parity-` | Each side has its own session id |
| ISO 8601 timestamps | `<TS>` | Wall-clock time |
| Epoch seconds and milliseconds (`1[6-9]` + 8 or 11 digits) | `<EPOCH>`, `<EPOCH_MS>` | Wall-clock time |
| `duration`, `elapsed`, `latency` JSON numbers | `<N>` | Timing |
| `tmp` + 8 characters | `<TMPNAME>` | `tempfile` names |
| Lower-case hex runs of 16 to 64 characters | `<HEX>` | Random event ids and hashes over them |
| SQLite files | their sorted SQL dump | Page bytes vary run to run |

Bench, `tools/bench.py --launcher` under `nice -n 10`: old is `VEXJOY_HOOKRUN=off`, new is the
launcher. Groups start every hook at once, as Claude Code does; milliseconds, median (p95).

No `vexgate` binary on either side (today's live install), 25 runs:

| Group | Command | Wall old | Wall new | CPU old | CPU new |
|---|---|---|---|---|---|
| PreToolUse Bash (8) | `ls -la` | 76.0 (103.7) | 63.2 (84.2) | 380.9 (426.1) | 331.1 (362.5) |
| PreToolUse Bash (8) | `git commit` | 109.5 (133.8) | 104.0 (125.5) | 432.3 (476.0) | 389.6 (415.8) |
| PostToolUse Bash (4) | `ls -la` | 46.5 (61.3) | 44.6 (61.7) | 158.5 (179.0) | 151.2 (174.2) |
| PostToolUse Bash (4) | `git merge` | 45.6 (48.8) | 45.1 (51.6) | 162.4 (171.6) | 156.2 (168.3) |
| PreToolUse Edit (9) | Edit | 60.3 (76.0) | 48.3 (68.3) | 357.9 (380.3) | 326.7 (350.9) |
| UserPromptSubmit (6) | prompt | 151.3 (169.9) | 140.1 (155.3) | 354.2 (402.7) | 340.7 (365.9) |

With `vexgate`: old is the commit `4dd6e55c` binary (second `sh` on pass-through) with
`VEXJOY_HOOKRUN=off`, new is this binary with the launcher, 60 runs:

| Group | Command | Wall old | Wall new | CPU old | CPU new |
|---|---|---|---|---|---|
| PreToolUse Bash (8) | `ls -la` | 69.7 (81.2) | 49.6 (61.5) | 89.4 (100.5) | 69.1 (76.9) |
| PreToolUse Bash (8) | `git commit` | 114.7 (142.4) | 109.5 (130.7) | 340.9 (358.7) | 296.0 (312.5) |
| PostToolUse Bash (4) | `ls -la` | 5.1 (8.2) | 4.5 (7.8) | 13.7 (15.1) | 13.6 (14.8) |
| PostToolUse Bash (4) | `git merge` | 56.0 (72.2) | 55.8 (81.0) | 104.0 (115.4) | 99.8 (115.3) |
| PreToolUse Edit (9) | Edit | 94.6 (135.4) | 78.2 (119.1) | 377.4 (396.0) | 346.6 (365.8) |
| UserPromptSubmit (6) | prompt | 148.6 (196.4) | 144.0 (167.7) | 344.2 (374.2) | 335.6 (369.1) |

The PostToolUse groups gain least: their hooks are small, so compile time is a small share. A p95
that rises (PostToolUse `git merge`) moved by more than the gap between runs on this host and is
noise; every median is lower.

## Parity and benchmark

`tools/parity.py` runs every hook on every input through the old path (no binary) and the new
path, each with its own throwaway HOME and work dir, a `gh` stub, and a `git` wrapper that refuses
network subcommands. It compares exit code, stdout, and stderr, checks python was silent wherever
the gate skipped, and compares the two state trees afterwards. `testdata/synthetic.jsonl` is the
committed corpus; real transcript commands stay local.

`tools/bench.py` times each hook alone and each parallel group (8 PreToolUse Bash hooks, 4
PostToolUse Bash hooks) on both paths: wall and CPU, median and p95. Run both under `nice -n 10`.
