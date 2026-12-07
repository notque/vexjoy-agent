"""Unit tests for scripts/find-test-polluter.py."""

from __future__ import annotations

import json
import os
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
        # The synthetic suites need no pytest plugins; skipping plugin autoload
        # (xdist, randomly, ...) cuts each inner pytest run's startup by about a third.
        env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
    )


def test_linear_mode_finds_polluter(tmp_path: Path) -> None:
    files = _make_suite(tmp_path, count=4, polluter_index=2)
    cmd = f'"{sys.executable}" -m pytest -q -o addopts='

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
    cmd = f'"{sys.executable}" -m pytest -q -o addopts='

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
    cmd = f'"{sys.executable}" -m pytest -q -o addopts='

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
    cmd = f'"{sys.executable}" -m pytest -q -o addopts='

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
    cmd = f'"{sys.executable}" -m pytest -q -o addopts='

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


def test_bisect_unresolved_multi_test_interaction_exits_1(tmp_path: Path) -> None:
    (tmp_path / "test_step_00.py").write_text(
        "import os\ndef test_stage():\n    os.environ['VEX_POLLUTE_STAGE'] = '1'\n",
        encoding="utf-8",
    )
    (tmp_path / "test_step_01.py").write_text(
        "import os\nfrom pathlib import Path\n"
        "def test_trigger():\n"
        "    if os.environ.get('VEX_POLLUTE_STAGE') == '1':\n"
        "        Path('leaked.tmp').write_text('combo\\n', encoding='utf-8')\n",
        encoding="utf-8",
    )
    cmd = f'"{sys.executable}" -m pytest -q -o addopts='

    proc_json = _run_cli(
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
        "test_step_00.py",
        "test_step_01.py",
    )
    assert proc_json.returncode == 1, proc_json.stderr
    data = json.loads(proc_json.stdout)
    assert data["status"] == "unresolved"
    assert data["polluter"] is None

    (tmp_path / "leaked.tmp").unlink(missing_ok=True)
    proc_human = _run_cli(
        "--target",
        "leaked.tmp",
        "--cmd",
        cmd,
        "--mode",
        "bisect",
        "--cwd",
        str(tmp_path),
        "--clean-target",
        "test_step_00.py",
        "test_step_01.py",
    )
    assert proc_human.returncode == 1, proc_human.stderr
    assert "unresolved" in proc_human.stdout
    assert "--clean-target" in proc_human.stdout


def test_dangling_symlink_detected_as_pollution(tmp_path: Path) -> None:
    (tmp_path / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    (tmp_path / "test_link.py").write_text(
        "import os\ndef test_leak_link():\n    os.symlink('nonexistent_target', 'leaked.link')\n",
        encoding="utf-8",
    )
    cmd = f'"{sys.executable}" -m pytest -q -o addopts='

    proc = _run_cli(
        "--target",
        "leaked.link",
        "--cmd",
        cmd,
        "--mode",
        "bisect",
        "--cwd",
        str(tmp_path),
        "--clean-target",
        "--json",
        "test_ok.py",
        "test_link.py",
    )
    assert proc.returncode == 1, proc.stderr
    data = json.loads(proc.stdout)
    assert data["status"] == "polluted"
    assert data["polluter"] == "test_link.py"
