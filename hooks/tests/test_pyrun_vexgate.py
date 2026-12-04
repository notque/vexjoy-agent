"""pyrun.sh hands a hook to ~/.claude/vexjoy/bin/vexgate when that binary exists (hooks/gate/README.md).

A stand-in shell script plays the binary, so these tests need no Go toolchain.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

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


def test_stray_handed_over_python_without_a_pin_is_not_passed_to_the_gate(tmp_path: Path) -> None:
    home = tmp_path / "home"
    gate = _fake_gate(home)
    gate.write_text("#!/bin/sh\nprintf 'gate py=%s' \"$VEXJOY_GATE_PY\"\n")
    proc = _run(home, _hook(tmp_path), {"VEXJOY_GATE_PY": "/somewhere/python3"})
    assert proc.stdout == "gate py=", "pyrun.sh hands over only the pin it resolved"


# The real binary: on pass-through it runs the pinned python on hookrun.py itself (VEXJOY_GATE_PY).

GO = shutil.which("go") or next((g for g in ("/usr/local/go/bin/go",) if os.access(g, os.X_OK)), None)
PASS_SRC = (
    "import json, os, sys\n"
    "print(json.dumps([sys.orig_argv[1:], os.environ.get('VEXJOY_GATE_PY'), os.environ.get('VEXJOY_GATE_INNER'),"
    " sys.stdin.read()]))\n"
    "sys.stderr.write('to stderr\\n')\n"
    "sys.exit(3)\n"
)
# A command that wakes ci-merge-gate.py's rule, so the gate must run python.
GATED_PAYLOAD = '{"tool_name":"Bash","tool_input":{"command":"gh pr merge 1"}}'
needs_go = pytest.mark.skipif(GO is None or sys.version_info < (3, 10), reason="needs go and python 3.10+")


@pytest.fixture(scope="module")
def vexgate(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("vexgate") / "vexgate"
    build = subprocess.run(
        [str(GO), "build", "-o", str(out), "."],
        cwd=PYRUN.parents[1] / "gate",
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert build.returncode == 0, build.stderr
    return out


def _pinned_home(root: Path, gate: Path | None) -> Path:
    home = root / ("home-gate" if gate else "home-plain")
    bindir = home / ".claude" / "vexjoy" / "bin"
    bindir.mkdir(parents=True)
    (bindir / "python3").symlink_to(sys.executable)
    if gate:
        shutil.copy2(gate, bindir / "vexgate")
    return home


def _pass_run(argv: list[str], home: Path, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin"), **(extra_env or {})}
    return subprocess.run(argv, input=GATED_PAYLOAD, capture_output=True, text=True, env=env, timeout=60)


@needs_go
def test_gate_pass_through_with_handed_over_python_matches_no_gate(tmp_path: Path, vexgate: Path) -> None:
    hook = tmp_path / "ci-merge-gate.py"  # a gated name with unpinned content: the gate runs python
    hook.write_text(PASS_SRC)
    plain = _pass_run(["/bin/sh", str(PYRUN), str(hook)], _pinned_home(tmp_path, None))
    gated = _pass_run(["/bin/sh", str(PYRUN), str(hook)], _pinned_home(tmp_path, vexgate))
    assert plain.returncode == 3, plain.stderr
    assert (gated.returncode, gated.stdout, gated.stderr) == (plain.returncode, plain.stdout, plain.stderr)
    argv, gate_py, inner, stdin = json.loads(gated.stdout)
    assert argv == [str(PYRUN.parent / "hookrun.py"), str(hook)]
    assert gate_py is None and inner is None, "the gate's hand-over variables must not reach the hook"
    assert stdin == GATED_PAYLOAD


@needs_go
@pytest.mark.parametrize("bogus", ["/nonexistent/python3", "/c/Users/x/python3", "/"])
def test_gate_with_bogus_handed_over_python_falls_back_to_pyrun(tmp_path: Path, vexgate: Path, bogus: str) -> None:
    hook = tmp_path / "ci-merge-gate.py"
    hook.write_text(PASS_SRC)
    plain = _pass_run(["/bin/sh", str(PYRUN), str(hook)], _pinned_home(tmp_path, None))
    fallback = _pass_run(
        [str(vexgate), "--pyrun", str(PYRUN), str(hook)], _pinned_home(tmp_path, vexgate), {"VEXJOY_GATE_PY": bogus}
    )
    assert (fallback.returncode, fallback.stdout, fallback.stderr) == (plain.returncode, plain.stdout, plain.stderr)
