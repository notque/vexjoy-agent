"""A crashed gate fails under the adapters' closed policy and stays an allow when run directly.

The adapters judge a hook by its exit code. A gate that catches its own crash and
exits 0 reads as an allow there, even when it is registered failure=closed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parent.parent
GATES = [
    "ci-merge-gate.py",
    "pretool-synthesis-gate.py",
    "pipeline-phase-gate.py",
    "pretool-unified-gate.py",
]
ADAPTERS = {
    "codex": ("codex-hook-adapter.py", ["--matcher", "Bash", "--mode", "native"]),
    "antigravity": ("agy-hook-adapter.py", []),
}


@pytest.fixture
def crashing_hooks(tmp_path: Path) -> Path:
    """A copy of the hooks whose stdin reader raises inside each gate's main()."""
    root = tmp_path / "hooks"
    shutil.copytree(HOOKS / "lib", root / "lib", ignore=shutil.ignore_patterns("__pycache__"))
    for name in (*GATES, *(adapter for adapter, _ in ADAPTERS.values())):
        shutil.copy(HOOKS / name, root / name)
    with (root / "lib" / "stdin_timeout.py").open("a", encoding="utf-8") as handle:
        handle.write("\n\ndef read_stdin(*args, **kwargs):\n    raise RuntimeError('simulated gate crash')\n")
    return root


def _run(args: list[str], event: dict, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "VEXJOY_HOOK_RUNTIME" and not k.endswith("_BYPASS")}
    env.update(HOME=str(tmp_path), CLAUDE_LEARNING_DIR=str(tmp_path / "learning"))
    env["CLAUDE_HOOK_ERRORS_PATH"] = str(tmp_path / "hook-errors.jsonl")
    return subprocess.run(
        [sys.executable, *args],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,
        timeout=30,
        check=False,
    )


def _adapter_result(root: Path, runtime: str, gate: str, policy: str, tmp_path: Path) -> dict:
    adapter, extra = ADAPTERS[runtime]
    if runtime == "codex":
        event = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}}
    else:
        event = {"conversationId": "c1", "toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}}}
    args = [str(root / adapter), "--hook", str(root / gate), "--event", "PreToolUse", "--failure-policy", policy]
    proc = _run([*args, *extra], event, tmp_path)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def _denied(result: dict) -> bool:
    return result.get("decision") == "deny" or result.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"


@pytest.mark.parametrize("gate", GATES)
@pytest.mark.parametrize("runtime", list(ADAPTERS))
def test_crash_follows_the_adapter_failure_policy(crashing_hooks, tmp_path, runtime, gate):
    closed = _adapter_result(crashing_hooks, runtime, gate, "closed", tmp_path)
    assert _denied(closed)
    assert "simulated gate crash" in json.dumps(closed)
    assert not _denied(_adapter_result(crashing_hooks, runtime, gate, "open", tmp_path))


@pytest.mark.parametrize("gate", GATES)
@pytest.mark.parametrize("runtime", list(ADAPTERS))
def test_healthy_gate_still_allows_through_the_adapter(tmp_path, runtime, gate):
    assert not _denied(_adapter_result(HOOKS, runtime, gate, "closed", tmp_path))


@pytest.mark.parametrize("gate", GATES)
def test_crash_run_directly_allows_and_is_recorded(crashing_hooks, tmp_path, gate):
    proc = _run([str(crashing_hooks / gate)], {"tool_name": "Bash", "tool_input": {"command": "ls"}}, tmp_path)
    assert proc.returncode == 0
    assert proc.stdout == ""
    entries = (tmp_path / "hook-errors.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["hook"] for line in entries] == [gate.removesuffix(".py")]
