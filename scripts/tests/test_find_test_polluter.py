"""Unit tests for scripts/find-test-polluter.py."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "find-test-polluter.py"


def _make_suite(tmp_path: Path, count: int, polluter_index: int | None, target_name: str = "leaked.tmp") -> list[str]:
    """Create a synthetic pytest suite where one optional test creates target_name."""
    names: list[str] = []
    for i in range(count):
        name = f"test_case_{i:02d}.py"
        if polluter_index is not None and i == polluter_index:
            body = (
                "from pathlib import Path\n"
                f"def test_pollute_{i}():\n"
                f"    Path({target_name!r}).write_text('dirty\\n', encoding='utf-8')\n"
                "    assert True\n"
            )
        else:
            body = f"def test_clean_{i}():\n    assert {i} == {i}\n"
        (tmp_path / name).write_text(body, encoding="utf-8")
        names.append(name)
    return names


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_linear_mode_finds_polluter(tmp_path: Path) -> None:
    files = _make_suite(tmp_path, count=4, polluter_index=2)
    cmd = f"{sys.executable} -m pytest -q -o addopts="

    proc = _run_cli(
        "--target",
        "leaked.tmp",
        "--cmd",
        cmd,
        "--mode",
        "linear",
        "--cwd",
        str(tmp_path),
        "--json",
        *files,
    )
    assert proc.returncode == 1, proc.stderr
    data = json.loads(proc.stdout)
    assert data["status"] == "polluted"
    assert data["polluter"] == "test_case_02.py"
    assert data["runs"] == 3


def test_bisect_mode_finds_polluter_in_8_file_suite_in_log_n_runs(tmp_path: Path) -> None:
    files = _make_suite(tmp_path, count=8, polluter_index=5)
    cmd = f"{sys.executable} -m pytest -q -o addopts="

    proc = _run_cli(
        "--target",
        "leaked.tmp",
        "--cmd",
        cmd,
        "--mode",
        "bisect",
        "--cwd",
        str(tmp_path),
        "--clean-target",
        "--json",
        *files,
    )
    assert proc.returncode == 1, proc.stderr
    data = json.loads(proc.stdout)
    assert data["status"] == "polluted"
    assert data["polluter"] == "test_case_05.py"
    # Full run (1) + 3 binary splits (<= 4 or 5 with confirm), strictly fewer than 8 linear runs
    assert data["runs"] <= 5


def test_clean_suite_exits_0(tmp_path: Path) -> None:
    files = _make_suite(tmp_path, count=4, polluter_index=None)
    cmd = f"{sys.executable} -m pytest -q -o addopts="

    proc = _run_cli(
        "--target",
        "leaked.tmp",
        "--cmd",
        cmd,
        "--mode",
        "bisect",
        "--cwd",
        str(tmp_path),
        "--json",
        *files,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["status"] == "clean"
    assert data["polluter"] is None
    assert data["runs"] == 1


def test_preexisting_target_exits_2_without_deleting(tmp_path: Path) -> None:
    files = _make_suite(tmp_path, count=2, polluter_index=None)
    preexisting = tmp_path / "leaked.tmp"
    preexisting.write_text("already here\n", encoding="utf-8")
    cmd = f"{sys.executable} -m pytest -q -o addopts="

    proc = _run_cli(
        "--target",
        "leaked.tmp",
        "--cmd",
        cmd,
        "--cwd",
        str(tmp_path),
        *files,
    )
    assert proc.returncode == 2
    assert "already exists" in proc.stderr
    assert preexisting.exists()


def test_glob_discovery_and_json_schema(tmp_path: Path) -> None:
    _make_suite(tmp_path, count=4, polluter_index=1)
    cmd = f"{sys.executable} -m pytest -q -o addopts="

    proc = _run_cli(
        "--target",
        "leaked.tmp",
        "--cmd",
        cmd,
        "--cwd",
        str(tmp_path),
        "--glob",
        "test_case_*.py",
        "--clean-target",
        "--json",
    )
    assert proc.returncode == 1, proc.stderr
    data = json.loads(proc.stdout)
    assert set(data.keys()) == {"status", "mode", "target", "cwd", "cmd", "total_files", "runs", "polluter", "history"}
    assert data["total_files"] == 4
    assert data["polluter"] == "test_case_01.py"
