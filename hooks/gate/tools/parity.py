#!/usr/bin/env python3
"""Parity harness: every hook x input, old path (pyrun.sh, no vexgate) vs new path (pyrun.sh -> vexgate).

Each side gets its own throwaway HOME and working directory, so no state reaches the real ~/.claude.
A stub dir leads PATH: `gh` always fails and `git` refuses network subcommands, so gated inputs that
reach python stay local. For each (hook, input) the harness compares exit code, stdout, and stderr,
and for every input vexgate skips it also checks the old python exited 0 with exactly the rule's
stdout and empty stderr. After the run it compares the two HOME trees and work trees: a python run
the gate skipped that wrote state would leave a file only on the old side.

Usage:
    parity.py --vexgate BIN --corpus FILE [--corpus FILE ...] --out DIR [--workers 4] [--limit N]

Corpus lines are JSON: {"command": str, "cwd": str?, "response": {"stdout": str, "is_error": bool}?}
or {"raw": str, "phase": "pre"|"post"} for a literal stdin payload. Prints counts only; full
mismatch records (which hold the commands) go to DIR/mismatches.jsonl.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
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
POST_BASH = [
    "adr-lifecycle-on-merge.py",
    "posttool-rename-sweep.py",
    "posttool-bash-injection-scan.py",
    "posttool-session-reads.py",
]
EMPTY_POST = '{"hookSpecificOutput": {"hookEventName": "PostToolUse"}}\n'
# Rule stdout on the skip path, by hook (others print nothing).
SKIP_STDOUT = {"adr-lifecycle-on-merge.py": EMPTY_POST, "posttool-bash-injection-scan.py": EMPTY_POST}
# Hooks with no rule run python on both sides; a sample proves passthrough.
PASSTHROUGH_SAMPLE = {"pretool-unified-gate.py": 300}

GH_STUB = "#!/bin/sh\necho 'gh stub: offline parity run' >&2\nexit 1\n"
GIT_STUB = """#!/bin/sh
for a in "$@"; do
    case $a in
        ls-remote|fetch|push|pull|clone|remote) echo "git stub: $a blocked in parity run" >&2; exit 128 ;;
    esac
done
exec {real} "$@"
"""


def build_event(i: int, row: dict, phase: str, work: Path) -> str:
    """The stdin payload Claude Code would send for this corpus row."""
    if "raw" in row:
        return row["raw"]
    cwd = row.get("cwd") or ""
    if not (cwd and os.path.isdir(cwd)):
        cwd = str(work)
    ev = {
        "session_id": f"parity-{i}",
        "transcript_path": "/dev/null",
        "cwd": cwd,
        "permission_mode": "default",
        "hook_event_name": "PreToolUse" if phase == "pre" else "PostToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": row["command"], "description": "parity"},
    }
    if phase == "post":
        resp = row.get("response") or {"stdout": "", "is_error": False}
        ev["tool_response"] = {"stdout": resp.get("stdout", ""), "stderr": "", "interrupted": False, "isImage": False}
    return json.dumps(ev, ensure_ascii=False)


def run_side(home: Path, work: Path, stub: Path, hook: str, payload: str) -> tuple[int, str, str]:
    """Run one hook through pyrun.sh with an isolated HOME and cwd."""
    env = {"HOME": str(home), "PATH": f"{stub}:/usr/local/bin:/usr/bin:/bin", "LANG": os.environ.get("LANG", "C.UTF-8")}
    try:
        p = subprocess.run(
            ["sh", str(PYRUN), str(HOOKS / hook)],
            input=payload.encode("utf-8", "surrogatepass"),
            capture_output=True,
            env=env,
            cwd=work,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        return -999, "", "TIMEOUT"
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def explain(vexgate: Path, hook: str, payload: str) -> str:
    """vexgate's decision for this input: "skip" or "python: <reason>"."""
    env = {"PATH": "/usr/bin:/bin", "LANG": os.environ.get("LANG", "C.UTF-8")}
    p = subprocess.run(
        [str(vexgate), "-explain", str(HOOKS / hook)],
        input=payload.encode("utf-8", "surrogatepass"),
        capture_output=True,
        env=env,
        timeout=30,
    )
    return p.stdout.decode().strip()


def tree(root: Path) -> dict[str, str]:
    """Relative path -> short content hash for every regular file under root."""
    out: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and not p.is_symlink():
            rel = p.relative_to(root).as_posix()
            if rel != ".claude/vexjoy/bin/vexgate":
                out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()[:12]
    return out


def setup(root: Path, vexgate: Path) -> tuple[Path, dict[str, tuple[Path, Path]]]:
    """Create the stub PATH dir and one HOME plus work dir per side."""
    stub = root / "stub"
    stub.mkdir()
    (stub / "gh").write_text(GH_STUB)
    (stub / "git").write_text(GIT_STUB.format(real=shutil.which("git", path="/usr/local/bin:/usr/bin:/bin")))
    for f in stub.iterdir():
        f.chmod(0o755)
    pin = Path.home() / ".claude" / "vexjoy" / "bin" / "python3"
    sides = {}
    for side in ("old", "new"):
        home, work = root / f"home-{side}", root / f"work-{side}"
        (home / ".claude" / "vexjoy" / "bin").mkdir(parents=True)
        work.mkdir()
        if pin.is_symlink():
            # The interpreter the live pin names, so both sides match the real setup.
            (home / ".claude" / "vexjoy" / "bin" / "python3").symlink_to(os.readlink(pin))
        sides[side] = (home, work)
    shutil.copy2(vexgate, sides["new"][0] / ".claude" / "vexjoy" / "bin" / "vexgate")
    return stub, sides


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vexgate", required=True, type=Path)
    ap.add_argument("--corpus", required=True, action="append", type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    rows: list[dict] = []
    for c in args.corpus:
        rows += [json.loads(line) for line in c.read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.limit:
        rows = rows[: args.limit]

    args.out.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="parity-", dir=args.out))
    stub, sides = setup(root, args.vexgate)

    jobs = []
    for i, row in enumerate(rows):
        for phase in [row["phase"]] if "phase" in row else ["pre", "post"]:
            for hook in PRE_BASH if phase == "pre" else POST_BASH:
                cap = PASSTHROUGH_SAMPLE.get(hook)
                if cap is None or i < cap:
                    jobs.append((i, row, phase, hook))

    def one(job):
        i, row, phase, hook = job
        payload = build_event(i, row, phase, sides["old"][1])
        decision = explain(args.vexgate, hook, payload)
        old = run_side(*sides["old"], stub, hook, payload)
        new = run_side(*sides["new"], stub, hook, payload)
        return i, phase, hook, decision, old, new

    stats: dict[str, dict[str, int]] = {}
    with (args.out / "mismatches.jsonl").open("w", encoding="utf-8") as mism, cf.ThreadPoolExecutor(args.workers) as ex:
        for i, phase, hook, decision, old, new in ex.map(one, jobs):
            s = stats.setdefault(hook, {"cases": 0, "skip": 0, "python": 0, "mismatch": 0, "skip_not_noop": 0})
            s["cases"] += 1
            skip = decision == "skip"
            s["skip" if skip else "python"] += 1
            bad = []
            if old != new:
                bad.append("old!=new")
                s["mismatch"] += 1
            if skip and old != (0, SKIP_STDOUT.get(hook, ""), ""):
                bad.append("skip-but-python-not-noop")
                s["skip_not_noop"] += 1
            if bad:
                rec = {"i": i, "phase": phase, "hook": hook, "decision": decision, "why": bad, "old": old, "new": new}
                mism.write(json.dumps(rec) + "\n")

    trees = {side: {"home": tree(h), "work": tree(w)} for side, (h, w) in sides.items()}
    tree_diff = {k: sorted(set(trees["old"][k]) ^ set(trees["new"][k])) for k in ("home", "work")}
    summary = {
        "inputs": len(rows),
        "per_hook": stats,
        "total_cases": sum(s["cases"] for s in stats.values()),
        "total_skip": sum(s["skip"] for s in stats.values()),
        "total_mismatch": sum(s["mismatch"] for s in stats.values()),
        "total_skip_not_noop": sum(s["skip_not_noop"] for s in stats.values()),
        "state_files_only_one_side": {k: len(v) for k, v in tree_diff.items()},
    }
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2))
    (args.out / "tree_diff.json").write_text(json.dumps(tree_diff, indent=2))
    shutil.rmtree(root, ignore_errors=True)
    print(json.dumps(summary, indent=2))
    clean = summary["total_mismatch"] == 0 and summary["total_skip_not_noop"] == 0
    return 0 if clean and not any(summary["state_files_only_one_side"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
