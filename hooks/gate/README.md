# vexgate: compiled fast path for Bash hooks

Every hook command runs `sh "$HOME/.claude/hooks/lib/pyrun.sh" "$HOME/.claude/hooks/<hook>.py"`.
Most of a hook's cost is python start-up (about 26 ms bare, 40 to 80 ms with imports), and most
Bash calls are ones the hook ignores. `vexgate` is a small Go binary that answers those calls
without starting python. Every other call still runs the same python hook, so no check is
removed or rewritten.

## How it runs

1. `pyrun.sh` keeps its missing-hook rule (exit 1) first.
2. When the hook has a rule (a `case` list in `pyrun.sh`, kept equal to `rules.go` by
   `TestPyrunRoutesExactlyTheGatedHooks`) and `~/.claude/vexjoy/bin/vexgate` (or `vexgate.exe`)
   exists and is executable, `pyrun.sh` execs `vexgate --pyrun <pyrun.sh> <hook.py>`. No binary,
   or a hook with no rule, means no change: those hooks never pay for the gate.
3. `vexgate` reads stdin once and looks up the hook's rule below.
4. When the rule proves python is a no-op for this input, `vexgate` prints exactly what python
   prints on that path (nothing, or one fixed JSON line) and exits 0.
5. Otherwise it runs `sh <pyrun.sh> <hook.py>` with `VEXJOY_GATE_INNER=1`, feeds it the same
   stdin bytes, and passes stdout, stderr, and the exit code through. `pyrun.sh` sees the marker,
   skips the gate, unsets the marker, and picks python exactly as before.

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

## Parity and benchmark

`tools/parity.py` runs every hook on every input through the old path (no binary) and the new
path, each with its own throwaway HOME and work dir, a `gh` stub, and a `git` wrapper that refuses
network subcommands. It compares exit code, stdout, and stderr, checks python was silent wherever
the gate skipped, and compares the two state trees afterwards. `testdata/synthetic.jsonl` is the
committed corpus; real transcript commands stay local.

`tools/bench.py` times each hook alone and each parallel group (8 PreToolUse Bash hooks, 4
PostToolUse Bash hooks) on both paths: wall and CPU, median and p95. Run both under `nice -n 10`.
