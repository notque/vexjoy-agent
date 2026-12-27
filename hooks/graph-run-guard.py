#!/usr/bin/env python3
# hook-version: 1.0.0
"""
Graph run guard: a session does not forget the graph run it opened.

One file, two registrations. Advisory only: it never blocks.

- Stop: when a run this session opened under `.graph/` is still running, or ended
  blocked, re-wake once with its state file and the next step. One wake per run and
  status, so the next stop goes through.
- SessionStart after a compaction: add the open run and its refused approaches to
  the context, because the summary may have dropped them.

Silent when there is no `.graph/`, and for runs that another session opened.

Kill switch: GRAPH_RUN_GUARD_BYPASS=1.
"""

import sys  # vexjoy-pyguard

if sys.version_info < (3, 10):  # vexjoy-pyguard advisory
    import os

    if not os.environ.get("VEXJOY_PYGUARD_REEXEC"):
        os.environ["VEXJOY_PYGUARD_REEXEC"] = "1"
        for _d in [*os.environ.get("PATH", "").split(os.pathsep), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"]:
            for _v in ("14", "13", "12", "11", "10"):
                _p = os.path.join(_d, "python3." + _v)
                if _d and "/shims" not in _d and os.access(_p, os.X_OK):
                    os.execv(_p, [_p, *sys.argv])
    sys.stderr.write(
        "[vexjoy] hook %s needs Python 3.10+, got %s (%s); run ./install.sh in vexjoy-agent from a terminal"
        " outside Claude Code (gated tool calls stay blocked until then)\n"
        % (__file__.rsplit("/", 1)[-1], sys.version.split()[0], sys.executable)
    )
    sys.exit(0)

import json
import os
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))
from stdin_timeout import read_stdin

_BYPASS_ENV = "GRAPH_RUN_GUARD_BYPASS"
_MAX_RUNS = 50


def _state_dirs(cwd: str) -> list[Path]:
    """Every `.graph/` at or above the session directory and the project directory."""
    found: list[Path] = []
    for start in (cwd, os.environ.get("CLAUDE_PROJECT_DIR") or ""):
        if not start:
            continue
        path = Path(start)
        found += [p / ".graph" for p in (path, *path.parents) if (p / ".graph").is_dir()]
    return list(dict.fromkeys(found))


def open_runs(event: dict) -> list[tuple[Path, dict]]:
    """Runs this session opened that did not finish, newest first."""
    session = event.get("session_id")
    if not isinstance(session, str) or not session:
        return []
    runs = []
    for directory in _state_dirs(str(event.get("cwd") or "")):
        for path in sorted(directory.glob("*/state.json"), reverse=True)[:_MAX_RUNS]:
            try:
                state = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(state, dict) or state.get("session_id") != session:
                continue
            if state.get("status") in ("running", "blocked"):
                runs.append((path, state))
    return runs


def _describe(path: Path, state: dict) -> str:
    nodes = state.get("nodes") or {}
    steps = ", ".join(f"{nid}={n.get('status')}" for nid, n in nodes.items() if n.get("kind") != "builder")
    lines = [f"- `{path}`: {state['status']} ({steps})"]
    strategy = state.get("strategy") or {}
    if strategy.get("required"):
        lines.append(
            "  strategic review required: inspect the outcome and direct baseline; use `review-strategy` before retrying"
        )
    lines += [f"  refused, do not repeat: {r.get('approach')}: {r.get('why')}" for r in state.get("rejected") or []]
    return "\n".join(lines)


def _first_time(path: Path, status: str) -> bool:
    """Claim the one wake for this run and status. If it cannot be recorded, stay silent."""
    try:
        (path.parent / f"woken-{status}").touch(exist_ok=False)
    except OSError:
        return False
    return True


def handle_stop(event: dict) -> None:
    if event.get("stop_hook_active"):
        return
    runs = [(path, state) for path, state in open_runs(event) if _first_time(path, state["status"])]
    if not runs:
        return
    from hook_utils import async_rewake

    message = (
        "[graph-run-guard] This session opened a graph run that is not done:\n"
        + "\n".join(_describe(path, state) for path, state in runs)
        + "\nRunning: finish it with `graph-loop.py advance` and `run-check` (`graph-loop.py status <state.json>` "
        "shows the next step). Strategic review pending: use `review-strategy` or close, not another retry. "
        "Otherwise blocked: tell the user which check never passed; do not call the work done. "
        "Dropped or no longer needed: `graph-loop.py close <state.json> --reason WHY`. If you wait for a worker "
        "or for the user, keep waiting.\n"
    )
    async_rewake(message, "A graph run this session opened is not done")


def handle_session_start(event: dict) -> None:
    if event.get("source") != "compact":
        return
    runs = open_runs(event)
    if not runs:
        return
    from hook_utils import context_output

    context_output(
        "SessionStart",
        "[graph-run-guard] Open graph runs from before the compaction. Read the state file, not memory:\n"
        + "\n".join(_describe(path, state) for path, state in runs),
    ).print_and_exit()


def main() -> None:
    if os.environ.get(_BYPASS_ENV) == "1":
        sys.exit(0)
    try:
        event = json.loads(read_stdin(timeout=2))
    except (json.JSONDecodeError, ValueError):
        sys.exit(0)
    if not isinstance(event, dict):
        sys.exit(0)
    try:
        if event.get("hook_event_name") == "Stop":
            handle_stop(event)
        elif event.get("hook_event_name") == "SessionStart":
            handle_session_start(event)
    except SystemExit:
        raise
    except Exception as exc:
        from hook_utils import hook_error

        hook_error("graph-run-guard", exc)
    sys.exit(0)


if __name__ == "__main__":
    main()
