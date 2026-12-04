#!/usr/bin/env python3
"""Benchmark hook start-up, old path against new path.

Default mode: pyrun.sh -> python (no binary) against pyrun.sh -> vexgate. Runs each Bash hook alone
and each settings.json parallel group (PreToolUse Bash, PostToolUse Bash).

--launcher mode: the bytecode launcher (hooks/lib/hookrun.py). Old is VEXJOY_HOOKRUN=off, new is
the default, for the groups PreToolUse Bash, PostToolUse Bash, PreToolUse Edit, and
UserPromptSubmit. --old-vexgate and --vexgate put a binary in the old and new HOME, so a run can
compare the commit-4dd6e55c gate (second sh on pass-through) with the new one (python handed over).

Groups run the way Claude Code runs them: every hook in the group started at once, the group done
when the last exits. Wall time is measured around the spawn; CPU is user+sys from wait4 rusage,
which covers the hook and every process it waited for. Each side gets its own throwaway HOME and
TMPDIR; the pin at ~/.claude/vexjoy/bin/python3 follows the live one. Run it under `nice -n 10`.

Usage:
    bench.py --vexgate BIN [--runs 30] [--json OUT]
    bench.py --launcher [--vexgate BIN] [--old-vexgate BIN] [--runs 30] [--json OUT]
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
# The settings.json PreToolUse hooks whose matcher takes Edit, and the UserPromptSubmit hooks.
PRE_EDIT = [
    "suggest-compact.py",
    "pretool-unified-gate.py",
    "pretool-worktree-edit-guard.py",
    "pretool-config-protection.py",
    "pretool-synthesis-gate.py",
    "pretool-plan-gate.py",
    "pretool-prompt-injection-scanner.py",
    "pipeline-phase-gate.py",
    "pretool-file-backup.py",
]
USER_PROMPT = [
    "pending-advisory-injector-userprompt.py",
    "review-false-positive-capture.py",
    "prompt-capture.py",
    "routing-outcome-finalizer.py",
    "jev-route-injector-userprompt.py",
    "jev-model-route-userprompt.py",
]
# Plain: the common call every rule skips. Gated: a command that wakes the hooks' real checks.
COMMANDS = {
    "pre": {"plain": "ls -la", "gated": "git commit -m 'bench'"},
    "post": {"plain": "ls -la", "gated": "git merge main > merge.log"},
}
# Hooks keep some state under fixed /tmp paths keyed by session id; the sweep removes this run's.
_FIXED_TMP_DIRS = ("/tmp", "/tmp/.claude-backups", "/tmp/vexjoy-model-routing-state", "/tmp/vexjoy-routing-state")
SESSION = f"bench-{os.urandom(4).hex()}"


def event(phase: str, command: str, cwd: Path) -> bytes:
    ev = {
        "session_id": SESSION,
        "transcript_path": "/dev/null",
        "cwd": str(cwd),
        "hook_event_name": "PreToolUse" if phase == "pre" else "PostToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command, "description": "bench"},
    }
    if phase == "post":
        ev["tool_response"] = {"stdout": "ok\n", "stderr": "", "interrupted": False, "isImage": False}
    return json.dumps(ev).encode()


def edit_event(cwd: Path) -> bytes:
    ev = {
        "session_id": SESSION,
        "transcript_path": "/dev/null",
        "cwd": str(cwd),
        "hook_event_name": "PreToolUse",
        "tool_name": "Edit",
        "tool_input": {"file_path": str(cwd / "notes.md"), "old_string": "one", "new_string": "two"},
    }
    return json.dumps(ev).encode()


def prompt_event(cwd: Path) -> bytes:
    ev = {
        "session_id": SESSION,
        "transcript_path": "/dev/null",
        "cwd": str(cwd),
        "hook_event_name": "UserPromptSubmit",
        "prompt": "rename the helper in hooks/lib and update its callers",
    }
    return json.dumps(ev).encode()


def spawn(side: dict, hook: str) -> subprocess.Popen:
    home, work, tmp = side["home"], side["work"], side["tmp"]
    env = {
        "HOME": str(home),
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "TMPDIR": str(tmp),
        "VEXJOY_MODEL_ROUTING_STATE_DIR": str(tmp / "model-routing"),
        "CLAUDE_ROUTING_STATE_DIR": str(tmp / "routing"),
        **side["env"],
    }
    return subprocess.Popen(
        ["sh", str(PYRUN), str(HOOKS / hook)],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
        cwd=work,
    )


def run_group(side: dict, hooks: list[str], payload: bytes) -> tuple[float, float]:
    """Start every hook at once; return (wall ms, cpu ms) for the group."""
    t0 = time.perf_counter()
    procs = [spawn(side, h) for h in hooks]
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


def make_side(root: Path, name: str, gate: Path | None, env: dict[str, str]) -> dict:
    home, work, tmp = root / f"home-{name}", root / f"work-{name}", root / f"tmp-{name}"
    (home / ".claude" / "vexjoy" / "bin").mkdir(parents=True)
    work.mkdir()
    tmp.mkdir()
    (work / "notes.md").write_text("one\n")
    pin = Path.home() / ".claude" / "vexjoy" / "bin" / "python3"
    if pin.is_symlink():
        (home / ".claude" / "vexjoy" / "bin" / "python3").symlink_to(os.readlink(pin))
    if gate:
        shutil.copy2(gate, home / ".claude" / "vexjoy" / "bin" / "vexgate")
    return {"home": home, "work": work, "tmp": tmp, "env": env}


def sweep_fixed_tmp() -> None:
    for d in _FIXED_TMP_DIRS:
        try:
            entries = list(Path(d).iterdir())
        except OSError:
            continue
        for e in entries:
            if SESSION in e.name:
                if e.is_dir() and not e.is_symlink():
                    shutil.rmtree(e, ignore_errors=True)
                else:
                    e.unlink(missing_ok=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vexgate", type=Path, help="binary for the new side (required without --launcher)")
    ap.add_argument("--launcher", action="store_true", help="old VEXJOY_HOOKRUN=off vs new launcher")
    ap.add_argument("--old-vexgate", type=Path, help="--launcher: binary for the old side")
    ap.add_argument("--runs", type=int, default=30)
    ap.add_argument("--json", type=Path)
    args = ap.parse_args()
    if not args.launcher and not args.vexgate:
        ap.error("--vexgate is required without --launcher")

    root = Path(tempfile.mkdtemp(prefix="vexgate-bench-"))
    try:
        if args.launcher:
            sides = {
                "old": make_side(root, "old", args.old_vexgate, {"VEXJOY_HOOKRUN": "off"}),
                "new": make_side(root, "new", args.vexgate, {}),
            }
        else:
            sides = {"old": make_side(root, "old", None, {}), "new": make_side(root, "new", args.vexgate, {})}

        # (label, hooks, {kind: payload maker})
        cases: list[tuple[str, list[str], dict]] = []
        bash = {ph: {k: (lambda w, ph=ph, c=c: event(ph, c, w)) for k, c in COMMANDS[ph].items()} for ph in COMMANDS}
        if args.launcher:
            cases.append(("GROUP PreToolUse Bash (8)", PRE_BASH, bash["pre"]))
            cases.append(("GROUP PostToolUse Bash (4)", POST_BASH + POST_READ_BASH, bash["post"]))
            cases.append((f"GROUP PreToolUse Edit ({len(PRE_EDIT)})", PRE_EDIT, {"edit": edit_event}))
            cases.append((f"GROUP UserPromptSubmit ({len(USER_PROMPT)})", USER_PROMPT, {"prompt": prompt_event}))
        else:
            for h in PRE_BASH:
                cases.append((h, [h], bash["pre"]))
            for h in POST_BASH + POST_READ_BASH:
                cases.append((h, [h], bash["post"]))
            cases.append(("GROUP PreToolUse Bash (8)", PRE_BASH, bash["pre"]))
            cases.append(("GROUP PostToolUse Bash (4)", POST_BASH + POST_READ_BASH, bash["post"]))

        results = []
        for label, hooks, kinds in cases:
            for kind, make in kinds.items():
                row = {"case": label, "command": kind}
                walls: dict[str, list[float]] = {"old": [], "new": []}
                cpus: dict[str, list[float]] = {"old": [], "new": []}
                for side in sides.values():
                    run_group(side, hooks, make(side["work"]))  # warm caches (and the bytecode cache)
                # Interleave the sides run by run, so machine load hits both alike.
                for _ in range(args.runs):
                    for name, side in sides.items():
                        w, c = run_group(side, hooks, make(side["work"]))
                        walls[name].append(w)
                        cpus[name].append(c)
                for name in sides:
                    row[name] = {"wall": stats(walls[name]), "cpu": stats(cpus[name])}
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
            mode = "launcher" if args.launcher else "vexgate"
            args.json.write_text(json.dumps({"mode": mode, "runs": args.runs, "results": results}, indent=2))
    finally:
        shutil.rmtree(root, ignore_errors=True)
        sweep_fixed_tmp()
    return 0


if __name__ == "__main__":
    sys.exit(main())
