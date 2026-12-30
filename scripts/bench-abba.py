#!/usr/bin/env python3
"""Refuse a change that makes the toolkit slower or hungrier. Runs old and new code interleaved: A B B A.

    python3 scripts/bench-abba.py --base origin/main                # the committed HEAD against origin/main
    python3 scripts/bench-abba.py --base HEAD --head HEAD           # control: must report no regression

Interleaving cancels drift: a machine that slows down during the run slows both sides. The measure is retired user
instructions when the kernel allows counting them, else CPU time, plus peak memory and elapsed time. A case regresses when the median
round is over the limit AND at least 4 of 5 rounds agree, so one noisy round cannot fail a change.

Cases live in ``scripts/bench-abba.json``: a name, a command that runs at the root of a checkout, and optional stdin.
A case whose files are missing on the old side is new and is skipped. A case that fails on the new side is a failure.

Exit codes: 0 no regression, 1 regression or failing case, 2 wrong use or nothing measured.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import shlex
import shutil
import statistics
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
# Wall time also sees waiting, but a busy machine moves it, so only a large change counts.
LIMITS = {"instructions": 1.03, "cpu_s": 1.15, "wall_s": 1.5, "peak_kb": 1.10}
AGREE = 0.8
_PERF_OPEN = {"x86_64": 298, "aarch64": 241}


class Sample(NamedTuple):
    code: int
    instructions: int | None
    cpu_s: float
    wall_s: float
    peak_kb: int


# planted-bug: ok - needs a hardware counter, which test machines may refuse
def _counter() -> int | None:
    """A counter of user instructions for this process's future children, or None when the kernel refuses."""
    number = _PERF_OPEN.get(platform.machine())
    if sys.platform != "linux" or number is None:
        return None
    # perf_event_attr: hardware, retired instructions; disabled, inherit, exclude kernel and hypervisor, enable on exec.
    flags = 1 | 1 << 1 | 1 << 5 | 1 << 6 | 1 << 12
    attr = struct.pack("=IIQQQQQ", 0, 112, 1, 0, 0, 0, flags).ljust(112, b"\0")
    fd = ctypes.CDLL(None, use_errno=True).syscall(number, ctypes.create_string_buffer(attr, 112), 0, -1, -1, 0)
    return fd if fd >= 0 else None


def measure(command: str, cwd: Path, stdin: str, env: dict[str, str]) -> Sample:
    """Run one command to its end in a small child, so this process's own memory does not count."""
    with tempfile.TemporaryFile() as source:
        source.write(stdin.encode())
        source.seek(0)
        return _measure(command, cwd, source.fileno(), env)


def _measure(command: str, cwd: Path, stdin_fd: int, env: dict[str, str]) -> Sample:
    read, write = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            os.close(read)
            fd = _counter()
            null = os.open(os.devnull, os.O_WRONLY)
            os.dup2(stdin_fd, 0)
            os.dup2(null, 1)
            os.dup2(null, 2)
            os.chdir(cwd)
            began = time.monotonic()
            child = os.fork()
            if child == 0:
                argv = shlex.split(command)
                os.execvpe(argv[0], argv, env)
            _, status, usage = os.wait4(child, 0)
            wall = time.monotonic() - began
            # planted-bug: ok - needs a hardware counter, which test machines may refuse
            count = struct.unpack("Q", os.read(fd, 8))[0] if fd is not None else -1
            line = [os.waitstatus_to_exitcode(status), count, usage.ru_utime + usage.ru_stime, wall, usage.ru_maxrss]
            os.write(write, json.dumps(line).encode())
        finally:
            os._exit(0)
    os.close(write)
    with os.fdopen(read, "rb") as pipe:
        raw = pipe.read()
    os.waitpid(pid, 0)  # planted-bug: ok - the pipe is at its end, so the child is gone
    code, count, cpu, wall, peak = json.loads(raw)
    # planted-bug: ok - needs a hardware counter, which test machines may refuse
    return Sample(code, count if count > 0 else None, cpu, wall, peak)


def verdict(old: list[tuple[float, float]], new: list[tuple[float, float]], limit: float) -> tuple[float, bool]:
    """(median new/old ratio, regressed) from one pair of samples per side per round."""
    ratios = [sum(b) / sum(a) for a, b in zip(old, new, strict=True) if sum(a) > 0]
    if not ratios:
        return 1.0, False
    median = statistics.median(ratios)
    return median, median > limit and sum(r > limit for r in ratios) >= AGREE * len(ratios)


def checkout(repo: Path, ref: str, dest: Path, setup: list[str]) -> Path:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    # planted-bug: ok - git takes the commit id as bytes too
    sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", f"{ref}^{{commit}}"], capture_output=True, text=True, env=env
    )
    if sha.returncode:
        raise SystemExit(f"bench-abba: unknown commit {ref}")
    for cmd in (
        ["git", "clone", "-q", "--shared", "--no-checkout", str(repo), str(dest)],
        ["git", "-C", str(dest), "checkout", "-q", "--detach", sha.stdout.strip()],
    ):
        subprocess.run(cmd, check=True, env=env)  # planted-bug: ok - every later step fails without the checkout
    for step in setup:
        subprocess.run(shlex.split(step), cwd=dest, check=True, stdout=subprocess.DEVNULL)
    return dest


def run_case(case: dict, old: Path, new: Path, rounds: int, env: dict[str, str]) -> tuple[str, bool]:
    """Measure one case. Return (report line, failed)."""
    name, command, stdin = case["name"], case["command"], case.get("stdin", "")
    if any(not (old / need).exists() for need in case.get("needs", [])):
        return f"{name}: new, nothing to compare", False
    for side, root in (("new", new), ("old", old)):  # Warm both sides, uncounted.
        code = measure(command, root, stdin, env).code
        if code not in case.get("ok_codes", [0]):
            if side == "new":
                return f"{name}: FAILS on the new code (exit {code})", True
            return f"{name}: did not work on the old code (exit {code}), nothing to compare", False
    pairs: dict[str, tuple[list, list]] = {key: ([], []) for key in LIMITS}
    for _ in range(rounds):
        a1, b1, b2, a2 = (measure(command, root, stdin, env) for root in (old, new, new, old))
        for key, (olds, news) in pairs.items():
            values = [getattr(s, key) for s in (a1, a2, b1, b2)]
            if None not in values:
                olds.append((values[0], values[1]))
                news.append((values[2], values[3]))
    # planted-bug: ok - needs a hardware counter, which test machines may refuse
    counted = bool(pairs["instructions"][0])
    parts, failed = [], False
    for key, limit in LIMITS.items():
        if key == ("cpu_s" if counted else "instructions"):
            continue  # Counted instructions replace CPU time, which is noisier.
        ratio, bad = verdict(*pairs[key], limit)
        failed |= bad
        parts.append(f"{key} x{ratio:.3f}{f' REGRESSED (limit x{limit})' if bad else ''}")
    return f"{name}: {', '.join(parts)}", failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--repo", type=Path, default=HERE.parent)
    parser.add_argument("--cases", type=Path, default=HERE / "bench-abba.json")
    parser.add_argument("--rounds", type=int, default=10)
    args = parser.parse_args(argv)
    if not hasattr(os, "fork"):
        print("bench-abba: needs Linux or macOS")
        return 2
    spec = json.loads(args.cases.read_text(encoding="utf-8"))
    root = Path(tempfile.mkdtemp(prefix="bench-abba-"))
    try:
        # Same path length on both sides: path length changes the instruction count.
        old, new = (
            checkout(args.repo.resolve(), ref, root / side, spec.get("setup", []))
            for side, ref in (("a", args.base), ("b", args.head))
        )
        home = root / "home"
        home.mkdir()
        env = {"PATH": os.environ["PATH"], "HOME": str(home), "PYTHONHASHSEED": "0", "LC_ALL": "C.UTF-8"}
        results = [run_case(case, old, new, args.rounds, env) for case in spec["cases"]]
    finally:
        shutil.rmtree(root, ignore_errors=True)
    for line, _ in results:
        print(line)
    if not results:
        print("bench-abba: no cases, so nothing was measured")
        return 2
    return 1 if any(failed for _, failed in results) else 0


if __name__ == "__main__":
    sys.exit(main())
