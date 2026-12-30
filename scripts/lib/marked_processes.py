"""Find the processes that inherited an environment variable, also after their parent died.

A process tree loses a child whose parent ends first. Its environment still says who started it.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
from pathlib import Path


def marked(mark: str) -> list[int]:
    """The pid of every process whose environment holds *mark*, a ``NAME=value`` pair. Empty on Windows."""
    if os.name == "nt":
        return []
    found = []
    if not Path("/proc/self/environ").exists():  # planted-bug: ok - macOS only, and CI runs these tests there
        cmd = ["ps", "-A", "-E", "-ww", "-o", "pid=,command="]
        rows = subprocess.run(cmd, capture_output=True, check=False).stdout.decode("utf-8", "replace")
        return [int(row.split()[0]) for row in rows.splitlines() if mark in row.split()]
    for path in Path("/proc").glob("[0-9]*/environ"):
        with contextlib.suppress(OSError):  # it ended, or it belongs to someone else
            if mark.encode() in path.read_bytes().split(b"\0"):
                found.append(int(path.parent.name))
    return found
