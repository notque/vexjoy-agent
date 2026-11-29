#!/usr/bin/env python3
"""Cross-platform test state-polluter finder (linear and binary-search bisector).

Runs a test command over a list of test files and snapshots a target file or
directory before and after each run to pinpoint which test file creates or
mutates ``--target``.

Exit codes:
  0  No polluter found
  1  Polluter identified or unresolved pollution
  2  Bad arguments, target already present before start, or command error
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


class PolluterError(Exception):
    """Raised on invalid arguments, dirty starting state, or command execution error."""


@dataclass(frozen=True)
class TargetSnapshot:
    """Deterministic snapshot of a target path (file, dir, or missing)."""

    exists: bool
    kind: str
    mtime_ns: int
    size: int
    digest: str
    entries: tuple[str, ...]


@dataclass
class RunRecord:
    """Record of one test subset invocation."""

    files: list[str]
    polluted: bool
    returncode: int


def snapshot_target(target: Path) -> TargetSnapshot:
    """Capture existence, metadata, content digest, or directory listing for target."""
    if not (target.exists() or target.is_symlink()):
        return TargetSnapshot(exists=False, kind="missing", mtime_ns=0, size=0, digest="", entries=())

    if target.is_symlink() and not target.exists():
        lstat = target.lstat()
        try:
            link_target = os.readlink(target)
        except OSError:
            link_target = ""
        return TargetSnapshot(
            exists=True,
            kind="dangling_symlink",
            mtime_ns=lstat.st_mtime_ns,
            size=lstat.st_size,
            digest=link_target,
            entries=(),
        )

    stat = target.stat()
    if target.is_file():
        hasher = hashlib.sha256()
        with target.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                hasher.update(chunk)
        return TargetSnapshot(
            exists=True,
            kind="file",
            mtime_ns=stat.st_mtime_ns,
            size=stat.st_size,
            digest=hasher.hexdigest(),
            entries=(),
        )

    if target.is_dir():
        rel_entries: list[str] = []
        for child in sorted(target.rglob("*")):
            rel = child.relative_to(target).as_posix()
            try:
                cstat = child.stat()
                kind = "d" if child.is_dir() else "f"
                rel_entries.append(f"{kind}:{rel}:{cstat.st_size}:{cstat.st_mtime_ns}")
            except OSError:
                rel_entries.append(f"?:{rel}")
        return TargetSnapshot(
            exists=True,
            kind="dir",
            mtime_ns=stat.st_mtime_ns,
            size=len(rel_entries),
            digest="",
            entries=tuple(rel_entries),
        )

    return TargetSnapshot(
        exists=True, kind="other", mtime_ns=stat.st_mtime_ns, size=stat.st_size, digest="", entries=()
    )


def _safe_clean_target(target: Path, cwd: Path) -> None:
    """Remove target path safely when --clean-target is enabled."""
    resolved = target.resolve()
    cwd_resolved = cwd.resolve()
    if resolved == cwd_resolved or resolved == resolved.parent:
        raise PolluterError(f"refusing to clean unsafe target path: {resolved}")
    if not (target.exists() or target.is_symlink()):
        return
    try:
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        else:
            target.unlink()
    except OSError as exc:
        raise PolluterError(f"failed to clean target {target}: {exc}") from exc


def _resolve_test_files(cwd: Path, positional: list[str], glob_pattern: str | None) -> list[str]:
    files: list[str] = []
    seen: set[str] = set()

    for raw in positional:
        if not raw or raw.startswith("-"):
            raise PolluterError(f"invalid test file path: {raw!r}")
        if raw not in seen:
            seen.add(raw)
            files.append(raw)

    if glob_pattern:
        if glob_pattern.startswith("-"):
            raise PolluterError(f"invalid glob pattern: {glob_pattern!r}")
        for match in sorted(cwd.glob(glob_pattern)):
            if match.is_file():
                rel = match.relative_to(cwd).as_posix()
                if rel not in seen:
                    seen.add(rel)
                    files.append(rel)

    if not files:
        raise PolluterError("no test files provided (pass positional test files or --glob)")
    return files


def _build_argv(cmd_tokens: list[str], subset: list[str]) -> list[str]:
    if "{files}" in cmd_tokens:
        argv: list[str] = []
        for tok in cmd_tokens:
            if tok == "{files}":
                argv.extend(subset)
            else:
                argv.append(tok)
        return argv
    return [*cmd_tokens, *subset]


def find_polluter(
    *,
    target_arg: str,
    test_files: list[str],
    cmd_template: str = "pytest -q",
    mode: str = "bisect",
    cwd_arg: str = ".",
    clean_target: bool = False,
) -> dict[str, Any]:
    """Run linear or binary-search isolation to identify a state-polluting test file."""
    if not target_arg or target_arg.startswith("-"):
        raise PolluterError(f"invalid --target path: {target_arg!r}")
    if mode not in ("linear", "bisect"):
        raise PolluterError(f"invalid --mode: {mode!r}")

    cwd = Path(cwd_arg).resolve()
    if not cwd.exists() or not cwd.is_dir():
        raise PolluterError(f"--cwd does not exist or is not a directory: {cwd_arg}")

    posix = os.name != "nt"
    try:
        cmd_tokens = shlex.split(cmd_template, posix=posix)
    except ValueError as exc:
        raise PolluterError(f"invalid --cmd template: {exc}") from exc
    if not posix:
        cmd_tokens = [
            tok[1:-1] if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ("'", '"') else tok for tok in cmd_tokens
        ]
    if not cmd_tokens:
        raise PolluterError("--cmd template must not be empty")

    target = Path(target_arg)
    if not target.is_absolute():
        target = cwd / target

    if target.exists() or target.is_symlink():
        raise PolluterError(f"target already exists before start: {target}")

    history: list[RunRecord] = []

    def run_subset(subset: list[str]) -> bool:
        if clean_target and (target.exists() or target.is_symlink()):
            _safe_clean_target(target, cwd)

        before = snapshot_target(target)
        argv = _build_argv(cmd_tokens, subset)
        try:
            proc = subprocess.run(
                argv,
                cwd=str(cwd),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                check=False,
            )
        except OSError as exc:
            raise PolluterError(f"failed to execute command {argv[0]!r}: {exc}") from exc

        after = snapshot_target(target)
        polluted = after != before
        history.append(RunRecord(files=list(subset), polluted=polluted, returncode=proc.returncode))
        return polluted

    polluter: str | None = None
    full_polluted = False

    if mode == "linear":
        for test_file in test_files:
            if run_subset([test_file]):
                polluter = test_file
                break
    else:
        # Bisect mode: verify full list first
        full_polluted = run_subset(test_files)
        if full_polluted:
            candidates = list(test_files)
            confirmed_single = len(candidates) == 1
            while len(candidates) > 1:
                mid = len(candidates) // 2
                left = candidates[:mid]
                right = candidates[mid:]
                if run_subset(left):
                    candidates = left
                    confirmed_single = len(candidates) == 1
                else:
                    candidates = right
                    confirmed_single = False

            if len(candidates) == 1:
                if confirmed_single or run_subset(candidates):
                    polluter = candidates[0]

    if polluter is not None:
        status = "polluted"
    elif full_polluted:
        status = "unresolved"
    else:
        status = "clean"
    return {
        "status": status,
        "mode": mode,
        "target": str(target),
        "cwd": str(cwd),
        "cmd": cmd_template,
        "total_files": len(test_files),
        "runs": len(history),
        "polluter": polluter,
        "history": [asdict(r) for r in history],
    }


def _format_human(result: dict[str, Any]) -> str:
    lines = [
        f"Status: {result['status']}",
        f"Mode:   {result['mode']}",
        f"Target: {result['target']}",
        f"Runs:   {result['runs']} (across {result['total_files']} test file(s))",
    ]
    if result["polluter"] is not None:
        lines.append(f"Polluter: {result['polluter']}")
    elif result["status"] == "unresolved":
        lines.append(
            "Polluter: unresolved (full run polluted target, but single-file isolation did not reproduce; "
            "retry with --clean-target or check for multi-test interaction)"
        )
    else:
        lines.append("Polluter: none")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="find-test-polluter.py",
        description="Isolate which test file creates or mutates a target file or directory.",
    )
    parser.add_argument("--target", required=True, help="File or directory path that should not appear or mutate")
    parser.add_argument(
        "--cmd",
        default="pytest -q",
        help="Test command template split via shlex (default: 'pytest -q')",
    )
    parser.add_argument(
        "--mode",
        choices=("linear", "bisect"),
        default="bisect",
        help="Isolation mode: linear or bisect (default: bisect)",
    )
    parser.add_argument("--cwd", default=".", help="Working directory for test runs (default: .)")
    parser.add_argument("--glob", default=None, help="Glob pattern under --cwd to discover test files")
    parser.add_argument(
        "--clean-target",
        action="store_true",
        help="Remove --target between runs after pollution is detected",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    parser.add_argument("test_files", nargs="*", help="Test files to run")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        cwd = Path(args.cwd).resolve()
        if not cwd.exists() or not cwd.is_dir():
            raise PolluterError(f"--cwd does not exist or is not a directory: {args.cwd}")
        files = _resolve_test_files(cwd, args.test_files, args.glob)
        result = find_polluter(
            target_arg=args.target,
            test_files=files,
            cmd_template=args.cmd,
            mode=args.mode,
            cwd_arg=args.cwd,
            clean_target=args.clean_target,
        )
    except PolluterError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps(result, indent=2))
    else:
        print(_format_human(result))

    return 1 if result["status"] != "clean" else 0


if __name__ == "__main__":
    raise SystemExit(main())
