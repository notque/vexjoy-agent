#!/usr/bin/env python3
"""Benchmark hook start-up: old path (pyrun.sh -> python) vs new path (pyrun.sh -> vexgate).

Runs each Bash hook alone and each settings.json parallel group (PreToolUse Bash, PostToolUse Bash)
the way Claude Code does: every hook in the group started at once, the group done when the last
exits. Wall time is measured around the spawn; CPU is user+sys from wait4 rusage, which covers the
hook and every process it waited for. Each side gets its own throwaway HOME; the new side has the
vexgate binary at ~/.claude/vexjoy/bin/vexgate. Run it under `nice -n 10`.

Usage:
    bench.py --vexgate BIN [--runs 30] [--json OUT]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
HOOKS = REPO / "hooks"
PYRUN = HOOKS / "lib" / "pyrun.sh"

PRE_BASH = [
    "pretool-branch-safety.py",
    "ci-merge-gate.py",
    "pretool-review-before-push-gate.py",
    "pretool-ruff-format-gate.py",
    "pretool-private-name-leak-gate.py",
    "security-review-hook.py",
    "pretool-commit-verification-gate.py",
    "pretool-unified-gate.py",
]
POST_BASH = ["adr-lifecycle-on-merge.py", "posttool-rename-sweep.py", "posttool-bash-injection-scan.py"]
POST_READ_BASH = ["posttool-session-reads.py"]
# Plain: the common call every rule skips. Gated: a command that wakes the hooks' real checks.
COMMANDS = {
    "pre": {"plain": "ls -la", "gated": "git commit -m 'bench'"},
    "post": {"plain": "ls -la", "gated": "git merge main > merge.log"},
}


def event(phase: str, command: str, cwd: Path) -> bytes:
    ev = {
        "session_id": "bench",
        "transcript_path": "/dev/null",
        "cwd": str(cwd),
        "hook_event_name": "PreToolUse" if phase == "pre" else "PostToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command, "description": "bench"},
    }
    if phase == "post":
        ev["tool_response"] = {"stdout": "ok\n", "stderr": "", "interrupted": False, "isImage": False}
    return json.dumps(ev).encode()


def spawn(home: Path, work: Path, hook: str) -> subprocess.Popen:
    env = {"HOME": str(home), "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": os.environ.get("LANG", "C.UTF-8")}
    return subprocess.Popen(
        ["sh", str(PYRUN), str(HOOKS / hook)],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
        cwd=work,
    )


def run_group(home: Path, work: Path, hooks: list[str], payload: bytes) -> tuple[float, float]:
    """Start every hook at once; return (wall ms, cpu ms) for the group."""
    t0 = time.perf_counter()
    procs = [spawn(home, work, h) for h in hooks]
    for p in procs:
        try:
            p.stdin.write(payload)
            p.stdin.close()
        except BrokenPipeError:
            pass
    cpu = 0.0
    pending = {p.pid for p in procs}
    while pending:
        pid, _status, ru = os.wait4(-1, 0)
        if pid in pending:
            pending.discard(pid)
            cpu += ru.ru_utime + ru.ru_stime
    wall = time.perf_counter() - t0
    for p in procs:
        p.returncode = 0  # reaped by wait4 above
    return wall * 1000, cpu * 1000


def stats(xs: list[float]) -> dict[str, float]:
    s = sorted(xs)
    p95 = s[min(len(s) - 1, round(0.95 * (len(s) - 1)))]
    return {"median": round(statistics.median(s), 1), "p95": round(p95, 1)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vexgate", required=True, type=Path)
    ap.add_argument("--runs", type=int, default=30)
    ap.add_argument("--json", type=Path)
    args = ap.parse_args()

    root = Path(tempfile.mkdtemp(prefix="vexgate-bench-"))
    try:
        pin = Path.home() / ".claude" / "vexjoy" / "bin" / "python3"
        sides = {}
        for side in ("old", "new"):
            home, work = root / f"home-{side}", root / f"work-{side}"
            (home / ".claude" / "vexjoy" / "bin").mkdir(parents=True)
            work.mkdir()
            if pin.is_symlink():
                (home / ".claude" / "vexjoy" / "bin" / "python3").symlink_to(os.readlink(pin))
            sides[side] = (home, work)
        shutil.copy2(args.vexgate, sides["new"][0] / ".claude" / "vexjoy" / "bin" / "vexgate")

        cases: list[tuple[str, str, list[str]]] = []
        for h in PRE_BASH:
            cases.append(("pre", h, [h]))
        for h in POST_BASH + POST_READ_BASH:
            cases.append(("post", h, [h]))
        cases.append(("pre", "GROUP PreToolUse Bash (8)", PRE_BASH))
        cases.append(("post", "GROUP PostToolUse Bash (4)", POST_BASH + POST_READ_BASH))

        results = []
        for phase, label, hooks in cases:
            for kind, command in COMMANDS[phase].items():
                row = {"case": label, "command": kind}
                walls: dict[str, list[float]] = {"old": [], "new": []}
                cpus: dict[str, list[float]] = {"old": [], "new": []}
                for home, work in sides.values():
                    run_group(home, work, hooks, event(phase, command, work))  # warm caches
                # Interleave the sides run by run, so machine load hits both alike.
                for _ in range(args.runs):
                    for side, (home, work) in sides.items():
                        w, c = run_group(home, work, hooks, event(phase, command, work))
                        walls[side].append(w)
                        cpus[side].append(c)
                for side in sides:
                    row[side] = {"wall": stats(walls[side]), "cpu": stats(cpus[side])}
                results.append(row)
                o, n = row["old"], row["new"]
                print(
                    f"{label:42} {kind:6} wall {o['wall']['median']:7.1f} -> {n['wall']['median']:7.1f} ms "
                    f"(p95 {o['wall']['p95']:.1f} -> {n['wall']['p95']:.1f})  "
                    f"cpu {o['cpu']['median']:7.1f} -> {n['cpu']['median']:7.1f} ms "
                    f"(p95 {o['cpu']['p95']:.1f} -> {n['cpu']['p95']:.1f})",
                    flush=True,
                )
        if args.json:
            args.json.write_text(json.dumps({"runs": args.runs, "results": results}, indent=2))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
