# Bounded runs

Use `scripts/run-bounded.py` for a command that may outlast a tool call's foreground budget: a full test suite, a build, a sim, or a dev server smoke check. It works the same in Claude Code, Codex, and Antigravity, because it needs only a shell and Python.

## When to use it

| Command shape | Use |
|---|---|
| Finishes in seconds | Run it directly. |
| Might finish in seconds, might take minutes | `run-bounded.py` with the default 5 s foreground window. |
| Known long run that you poll between other work | `run-bounded.py --fg-timeout-ms 0`, then `wait`. |
| Runtime has its own background tool (Claude Code `run_in_background`) | Either works; `run-bounded.py` adds a recorded exit code and a log path any later process can read. |

## Run

```bash
python3 "$SDIR/run-bounded.py" --fg-timeout-ms 5000 --name tests -- nice -n 10 python3 -m pytest scripts/tests -n 4
```

The command after `--` runs from an argv list, with no shell. Wrap it as `bash -c '...'` when it needs pipes or redirection.

- **Finished inside the window:** the output streams (stdout and stderr merged), and the runner exits with the command's exit code, or 128+N for signal N.
- **Still running at the window's end:** the runner prints `status=running`, `run_id`, `pid`, `log_path`, `exit_code_path`, and ready-made `poll`, `wait`, `tail`, and `stop` commands. It then exits **75**, so a detach never reads as success.

## Poll and finish

```bash
python3 "$SDIR/run-bounded.py" status RUN_ID           # running | finished | lost
python3 "$SDIR/run-bounded.py" wait RUN_ID --timeout-ms 30000 --follow
python3 "$SDIR/run-bounded.py" stop RUN_ID            # SIGTERM to the process group, then SIGKILL after --grace-ms
```

| Exit | Meaning |
|---|---|
| Command's code | Finished (`run`, `wait`). |
| 75 | Still running. Poll again. |
| 70 | Lost: the supervisor died without recording an exit code. Read the log. |
| 2 | Usage error or unknown run. |

`wait` caps `--timeout-ms` at 600000. Poll in steps rather than one long wait, so each tool call stays inside its budget.

## Hygiene

- Runs live under `$VEXJOY_RUN_BOUNDED_DIR`, or `<tmp>/vexjoy-run-bounded-<uid>/`. Directories are 0700 and logs are 0600.
- Every run you start is yours to finish: `wait` for it or `stop` it before you report.
- `events.jsonl` in the run directory records start, child start, detach, finish (exit code and duration), stop, and spawn failures. It stores the command's basename and argument count, never its arguments.
- Keep test runs at `nice -n 10` with 4 or fewer workers.
