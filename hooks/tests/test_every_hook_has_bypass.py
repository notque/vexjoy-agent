#!/usr/bin/env python3
"""Every hooks/*.py entrypoint must read a bypass env var.

A misbehaving hook needs an off switch that does not touch settings.json.
The convention: a module constant `_BYPASS_ENV = "<HOOK_NAME>_BYPASS"`, read
with `os.environ.get(_BYPASS_ENV) == "1"` at the top of `main()`, exiting 0
silently. Older hooks use `_DISABLE` or `_SKIP` names; those count too.

Blocking hooks go further: they read the bypass through
`lib/bypass.py` `bypass_source()`, so the session env, an inline Bash prefix,
and a session grant all work the same way with no restart. BLOCKING_HOOKS lists
them; a call to `bypass_source(<name>, ...)` counts as reading the env too.

Run with: python3 -m pytest hooks/tests/test_every_hook_has_bypass.py -v
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS_DIR = Path(__file__).resolve().parent.parent

# Files that are not hook entrypoints.
EXEMPT = {
    "__init__.py": "package marker",
}

_BYPASS_NAME = re.compile(r"_(BYPASS|DISABLE|SKIP)$")


def _string_constants(tree: ast.AST) -> dict[str, str]:
    """Module-level NAME = "literal" assignments."""
    out: dict[str, str] = {}
    for node in getattr(tree, "body", []):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    out[target.id] = node.value.value
    return out


def _first_arg_name(node: ast.Call, consts: dict[str, str]) -> str | None:
    if not node.args:
        return None
    arg = node.args[0]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return arg.value
    if isinstance(arg, ast.Name) and arg.id in consts:
        return consts[arg.id]
    return None


def _is_environ_get(node: ast.Call) -> bool:
    return (
        isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and isinstance(node.func.value, ast.Attribute)
        and node.func.value.attr == "environ"
    )


def _is_bypass_source(node: ast.Call) -> bool:
    func = node.func
    return (isinstance(func, ast.Name) and func.id == "bypass_source") or (
        isinstance(func, ast.Attribute) and func.attr == "bypass_source"
    )


def _calls(source: str, predicate) -> list[str]:
    tree = ast.parse(source)
    consts = _string_constants(tree)
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and predicate(node):
            name = _first_arg_name(node, consts)
            if name and _BYPASS_NAME.search(name):
                found.append(name)
    return found


def find_bypass_envs(source: str) -> list[str]:
    """Bypass names (_BYPASS/_DISABLE/_SKIP) read via os.environ.get or bypass_source()."""
    return _calls(source, lambda n: _is_environ_get(n) or _is_bypass_source(n))


def find_bypass_source_names(source: str) -> list[str]:
    """Bypass names passed to lib/bypass.py bypass_source() with a session_id (so grants work)."""
    return _calls(source, lambda n: _is_bypass_source(n) and any(k.arg == "session_id" for k in n.keywords))


def _hook_files() -> list[Path]:
    return sorted(p for p in HOOKS_DIR.glob("*.py") if p.name not in EXEMPT)


def _bypass_constant(path: Path) -> str | None:
    return _string_constants(ast.parse(path.read_text(encoding="utf-8"))).get("_BYPASS_ENV")


HOOKS = _hook_files()
CONVENTION_HOOKS = [p for p in HOOKS if _bypass_constant(p)]

# Blocking hooks and the bypass names each must read through bypass_source().
# pretool-unified-gate.py is held out pending an owner decision on its guards.
BLOCKING_HOOKS = {
    "pretool-branch-safety.py": {"BRANCH_SAFETY_BYPASS"},
    "ci-merge-gate.py": {"CI_MERGE_GATE_BYPASS"},
    "pretool-commit-verification-gate.py": {"COMMIT_VERIFY_GATE_BYPASS"},
    "pretool-review-before-push-gate.py": {"REVIEW_PUSH_GATE_BYPASS"},
    "pretool-ruff-format-gate.py": {"RUFF_FORMAT_GATE_BYPASS"},
    "pretool-private-name-leak-gate.py": {"PRIVATE_NAME_GATE_BYPASS"},
    "pipeline-phase-gate.py": {"PIPELINE_PHASE_GATE_BYPASS"},
    "pretool-adr-creation-gate.py": {"ADR_CREATION_GATE_BYPASS"},
    "pretool-config-protection.py": {"CONFIG_PROTECTION_BYPASS"},
    "pretool-dispatch-spec-gate.py": {"DISPATCH_SPEC_GATE_BYPASS"},
    "pretool-plan-gate.py": {"PLAN_GATE_BYPASS"},
    "pretool-synthesis-gate.py": {"SYNTHESIS_GATE_BYPASS"},
    "pretool-worktree-edit-guard.py": {"WORKTREE_EDIT_GUARD_BYPASS"},
    "stop-drift-guard.py": {"VEXJOY_DRIFT_GUARD_DISABLE"},
    "security-review-hook.py": {"VEXJOY_SECURITY_REVIEW_SKIP", "VEXJOY_SECURITY_REVIEW_DISABLE"},
}


def test_exempt_files_exist():
    for name in EXEMPT:
        assert (HOOKS_DIR / name).is_file(), f"stale exemption: {name}"


@pytest.mark.parametrize("path", HOOKS, ids=lambda p: p.name)
def test_hook_reads_a_bypass_env(path: Path):
    envs = find_bypass_envs(path.read_text(encoding="utf-8"))
    assert envs, (
        f'{path.name} has no bypass env var. Add `_BYPASS_ENV = "<HOOK_NAME>_BYPASS"` and exit 0 '
        'when `os.environ.get(_BYPASS_ENV) == "1"` at the top of main().'
    )


@pytest.mark.parametrize("path", CONVENTION_HOOKS, ids=lambda p: p.name)
def test_bypass_exits_zero_with_no_output(path: Path, tmp_path: Path):
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_HOOKS_DEBUG"}
    env[_bypass_constant(path)] = "1"
    env["HOME"] = str(tmp_path)
    result = subprocess.run(
        [sys.executable, str(path)],
        input="{}",
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    # Silent, or the empty-output envelope some older hooks print: no context, no decision.
    if result.stdout.strip():
        payload = json.loads(result.stdout)
        assert set(payload) == {"hookSpecificOutput"}
        assert set(payload["hookSpecificOutput"]) <= {"hookEventName"}, result.stdout


@pytest.mark.parametrize("name", sorted(BLOCKING_HOOKS))
def test_blocking_hook_reads_bypass_through_bypass_source(name: str):
    path = HOOKS_DIR / name
    assert path.is_file(), f"stale BLOCKING_HOOKS entry: {name}"
    missing = BLOCKING_HOOKS[name] - set(find_bypass_source_names(path.read_text(encoding="utf-8")))
    assert not missing, (
        f"{name} does not read {sorted(missing)} through lib/bypass.py bypass_source(); "
        "env-only bypasses need a restart and ignore inline prefixes and session grants."
    )


class TestDetector:
    def test_constant_read_counts(self):
        src = 'import os\n_BYPASS_ENV = "X_BYPASS"\ndef main():\n    if os.environ.get(_BYPASS_ENV) == "1":\n        pass\n'
        assert find_bypass_envs(src) == ["X_BYPASS"]

    def test_inline_literal_counts(self):
        src = 'import os\nif os.environ.get("X_DISABLE") == "1":\n    pass\n'
        assert find_bypass_envs(src) == ["X_DISABLE"]

    def test_removed_bypass_is_detected(self):
        src = "import os\ndef main():\n    return 0\n"
        assert find_bypass_envs(src) == []

    def test_constant_never_read_does_not_count(self):
        src = 'import os\n_BYPASS_ENV = "X_BYPASS"\ndef main():\n    return 0\n'
        assert find_bypass_envs(src) == []

    def test_bypass_source_call_counts(self):
        src = '_BYPASS_ENV = "X_BYPASS"\ndef main():\n    bypass_source(_BYPASS_ENV, session_id="s")\n'
        assert find_bypass_envs(src) == ["X_BYPASS"]
        assert find_bypass_source_names(src) == ["X_BYPASS"]

    def test_bypass_source_without_session_id_does_not_count_for_grants(self):
        src = '_BYPASS_ENV = "X_BYPASS"\ndef main(cmd):\n    bypass_source(_BYPASS_ENV, cmd)\n'
        assert find_bypass_envs(src) == ["X_BYPASS"]
        assert find_bypass_source_names(src) == []

    def test_environ_read_is_not_a_bypass_source_call(self):
        src = 'import os\n_BYPASS_ENV = "X_BYPASS"\nif os.environ.get(_BYPASS_ENV) == "1":\n    pass\n'
        assert find_bypass_source_names(src) == []

    def test_unrelated_env_does_not_count(self):
        src = 'import os\nif os.environ.get("CLAUDE_HOOKS_DEBUG"):\n    pass\n'
        assert find_bypass_envs(src) == []
