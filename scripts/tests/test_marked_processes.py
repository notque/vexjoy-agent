"""marked_processes.py finds what inherited a mark, and nothing else."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib import marked_processes
from lib.marked_processes import marked

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX only")


def test_only_the_exact_mark_is_found_also_after_the_parent_died() -> None:
    sleeper = ["sleep", "60"]
    start = f"import subprocess; print(subprocess.Popen({sleeper!r}, stdout=-3, stderr=-3).pid)"
    env = {**os.environ, "MARK_TEST": "abc"}
    orphan = int(subprocess.run([sys.executable, "-c", start], env=env, capture_output=True, text=True).stdout)
    other = subprocess.Popen(sleeper, env={**os.environ, "MARK_TEST": "abcd"})
    try:
        deadline = time.monotonic() + 10
        while not marked("MARK_TEST=abcd") and time.monotonic() < deadline:
            time.sleep(0.05)
        assert marked("MARK_TEST=abc") == [orphan]
        assert marked("MARK_TEST=abcd") == [other.pid]
        assert marked("MARK_TEST=nobody") == []
    finally:
        os.kill(orphan, 9)
        other.kill()
        other.wait()


def test_windows_has_no_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(marked_processes, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(marked_processes, "Path", None)
    assert marked("A=b") == []
