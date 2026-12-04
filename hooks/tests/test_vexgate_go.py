"""vexgate (hooks/gate): Go vet and tests, plus a synthetic parity run against the python hooks.

Skipped when no go toolchain is installed. TestPinsMatchRepo fails when a gated hook or a hooks/lib
module it imports changed: redo that hook's audit in hooks/gate/README.md, then regenerate the pins
with `cd hooks/gate && go run . -pins ../ > pins.json`. Until then the binary runs python for it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

GATE = Path(__file__).resolve().parents[1] / "gate"
GO = shutil.which("go") or next((g for g in ("/usr/local/go/bin/go",) if os.access(g, os.X_OK)), None)

pytestmark = [pytest.mark.slow, pytest.mark.skipif(GO is None, reason="go toolchain not installed")]


def _go(*args: str, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run([GO, *args], cwd=GATE, capture_output=True, text=True, timeout=timeout)


def test_go_vet_and_tests_pass() -> None:
    vet = _go("vet", "./...")
    assert vet.returncode == 0, vet.stdout + vet.stderr
    test = _go("test", "-count=1", "./...")
    assert test.returncode == 0, test.stdout + test.stderr


@pytest.mark.integration
def test_synthetic_parity_has_no_mismatch(tmp_path: Path) -> None:
    binary = tmp_path / "vexgate"
    build = _go("build", "-o", str(binary), ".")
    assert build.returncode == 0, build.stderr
    out = tmp_path / "out"
    proc = subprocess.run(
        [
            sys.executable,
            str(GATE / "tools" / "parity.py"),
            "--vexgate",
            str(binary),
            "--corpus",
            str(GATE / "testdata" / "synthetic.jsonl"),
            "--out",
            str(out),
        ],
        capture_output=True,
        text=True,
        timeout=900,
    )
    summary = json.loads((out / "summary.json").read_text())
    assert summary["total_mismatch"] == 0, proc.stdout
    assert summary["total_skip_not_noop"] == 0, proc.stdout
    assert summary["total_skip"] > 0, "the gate skipped nothing; rules or pins are broken"
    assert proc.returncode == 0, proc.stdout + proc.stderr
