"""pyrun.sh hands a hook to ~/.claude/vexjoy/bin/vexgate when that binary exists (hooks/gate/README.md).

A stand-in shell script plays the binary, so these tests need no Go toolchain.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

PYRUN = Path(__file__).resolve().parents[1] / "lib" / "pyrun.sh"
HOOK_SRC = "import os, sys\nprint('python', os.environ.get('VEXJOY_GATE_INNER', '-'), sys.stdin.read())\n"


def _run(home: Path, hook: Path, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin"), **(extra_env or {})}
    return subprocess.run(
        ["/bin/sh", str(PYRUN), str(hook)], input="{}", capture_output=True, text=True, env=env, timeout=30
    )


def _fake_gate(home: Path) -> Path:
    gate = home / ".claude" / "vexjoy" / "bin" / "vexgate"
    gate.parent.mkdir(parents=True)
    gate.write_text("#!/bin/sh\nprintf 'gate %s|' \"$*\"\ncat\nexit 7\n")
    gate.chmod(0o755)
    return gate


def _hook(tmp_path: Path, name: str = "ci-merge-gate.py") -> Path:
    """A stand-in hook named like a gated one (pyrun.sh routes by file name)."""
    hook = tmp_path / name
    hook.write_text(HOOK_SRC)
    return hook


def test_no_binary_runs_python_directly(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    proc = _run(home, _hook(tmp_path))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "python - {}"


def test_binary_gets_pyrun_path_hook_and_stdin(tmp_path: Path) -> None:
    home = tmp_path / "home"
    _fake_gate(home)
    hook = _hook(tmp_path)
    proc = _run(home, hook)
    assert proc.returncode == 7
    assert proc.stdout == f"gate --pyrun {PYRUN} {hook}|{{}}"


def test_inner_run_skips_the_gate_and_unsets_the_marker(tmp_path: Path) -> None:
    home = tmp_path / "home"
    _fake_gate(home)
    proc = _run(home, _hook(tmp_path), {"VEXJOY_GATE_INNER": "1"})
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "python - {}", "python must not inherit VEXJOY_GATE_INNER"


def test_non_executable_binary_is_ignored(tmp_path: Path) -> None:
    home = tmp_path / "home"
    _fake_gate(home).chmod(0o644)
    proc = _run(home, _hook(tmp_path))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "python - {}"


def test_hook_without_a_rule_skips_the_gate(tmp_path: Path) -> None:
    home = tmp_path / "home"
    _fake_gate(home)
    proc = _run(home, _hook(tmp_path, "pretool-unified-gate.py"))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "python - {}", "a hook with no vexgate rule must not pay for the gate"


def test_missing_hook_still_exits_1_before_the_gate(tmp_path: Path) -> None:
    home = tmp_path / "home"
    _fake_gate(home)
    proc = _run(home, home / ".claude" / "hooks" / "ci-merge-gate.py")
    assert proc.returncode == 1
    assert "gate" not in proc.stdout
    assert "is missing" in proc.stderr
