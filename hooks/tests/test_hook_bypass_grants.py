"""A session grant (scripts/hook-bypass.py) lifts each blocking hook family, and only for its session.

Every case runs the same event three ways: no grant (must block, the negative
control), a grant for another session (must still block), and a grant for the
event's session (must allow). The grant dir is a tmp dir and every
*_BYPASS/*_SKIP/*_DISABLE variable is stripped, so nothing real is read.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parent.parent
SID = "grant-test-session-1"
OTHER_SID = "grant-test-session-2"


def _clean_env(tmp: Path, grant_dir: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.endswith(("_BYPASS", "_SKIP", "_DISABLE"))}
    for key in ("GIT_COMMON_DIR", "GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "CLAUDE_HOOKS_DEBUG"):
        env.pop(key, None)
    env.update(
        {
            "HOME": str(tmp / "home"),
            "VEXJOY_BYPASS_GRANT_DIR": str(grant_dir),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "VEXJOY_PROCESS_GATES": "deny",
        }
    )
    (tmp / "home").mkdir(exist_ok=True)
    return env


def _grant(grant_dir: Path, sid: str, name: str) -> None:
    path = grant_dir / sid / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"expires": time.time() + 300}), encoding="utf-8")


def _run(hook: str, event: dict, env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(HOOKS / hook)],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        env=env,
        cwd=cwd,
        timeout=30,
    )


def _denied(proc: subprocess.CompletedProcess[str]) -> str | None:
    """The deny or block reason, or None when the hook allowed the call."""
    if proc.returncode == 2:
        return proc.stderr
    assert proc.returncode == 0, proc.stderr
    if not proc.stdout.strip():
        return None
    out = json.loads(proc.stdout)["hookSpecificOutput"]
    return out["permissionDecisionReason"] if out.get("permissionDecision") == "deny" else None


def _git(*args: str, cwd: Path) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env=env, timeout=30)


def _branch_safety_case(tmp: Path) -> tuple[str, str, dict, bool]:
    repo = tmp / "repo"
    repo.mkdir()
    _git("init", "-q", str(repo), cwd=tmp)
    _git("symbolic-ref", "HEAD", "refs/heads/main", cwd=repo)
    event = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "git commit -m x"}}
    event["cwd"] = str(repo)
    return "pretool-branch-safety.py", "BRANCH_SAFETY_BYPASS", event, True


def _plan_gate_case(tmp: Path) -> tuple[str, str, dict, bool]:
    root = tmp / "project"
    root.mkdir()
    _git("init", "-q", str(root), cwd=tmp)
    (root / "skills" / "example").mkdir(parents=True)
    event = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Write",
        "tool_input": {"file_path": str(root / "skills" / "example" / "SKILL.md"), "content": "x"},
        "cwd": str(root),
    }
    return "pretool-plan-gate.py", "PLAN_GATE_BYPASS", event, False


def _dispatch_spec_case(tmp: Path) -> tuple[str, str, dict, bool]:
    event = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Agent",
        "tool_input": {"prompt": "[do-route] agent=general-purpose complexity=medium\nDo the thing."},
        "cwd": str(tmp),
    }
    return "pretool-dispatch-spec-gate.py", "DISPATCH_SPEC_GATE_BYPASS", event, False


def _config_protection_case(tmp: Path) -> tuple[str, str, dict, bool]:
    event = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Write",
        "tool_input": {"file_path": str(tmp / ".eslintrc.json"), "content": "{}"},
        "cwd": str(tmp),
    }
    return "pretool-config-protection.py", "CONFIG_PROTECTION_BYPASS", event, False


CASES = {
    "branch-safety": _branch_safety_case,
    "plan-gate": _plan_gate_case,
    "dispatch-spec": _dispatch_spec_case,
    "config-protection": _config_protection_case,
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_grant_lifts_the_block_for_its_session_only(tmp_path: Path, case: str):
    grant_dir = tmp_path / "grants"
    hook, name, event, bash = CASES[case](tmp_path)
    env = _clean_env(tmp_path, grant_dir)
    event = {**event, "session_id": SID}

    reason = _denied(_run(hook, event, env, tmp_path))
    assert reason, f"{hook} did not block the fixture; the grant test would prove nothing"
    assert f"hook-bypass.py grant {name}" in reason
    assert (f"{name}=1" in reason) is bash

    _grant(grant_dir, OTHER_SID, name)
    assert _denied(_run(hook, event, env, tmp_path)), "a grant for another session must not lift the block"

    _grant(grant_dir, SID, name)
    assert _denied(_run(hook, event, env, tmp_path)) is None


def test_inline_prefix_lifts_branch_safety(tmp_path: Path):
    _, name, event, _ = _branch_safety_case(tmp_path)
    env = _clean_env(tmp_path, tmp_path / "grants")
    event["tool_input"] = {"command": f"{name}=1 git commit -m x"}
    assert _denied(_run("pretool-branch-safety.py", event, env, tmp_path)) is None
    event["tool_input"] = {"command": f"{name}=1 git commit -m x && git commit -m y"}
    reason = _denied(_run("pretool-branch-safety.py", event, env, tmp_path))
    assert reason and "was ignored" in reason


# ---------------------------------------------------------------------------
# stop-drift-guard: in-process, because a real drift fixture needs the whole
# toolkit. The negative control proves main() reaches handle_stop without a grant.
# ---------------------------------------------------------------------------


def _load_drift_guard():
    spec = importlib.util.spec_from_file_location("stop_drift_guard_grant", HOOKS / "stop-drift-guard.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _drive_drift_guard(monkeypatch, mod, sid: str) -> list[dict]:
    calls: list[dict] = []
    event = {"hook_event_name": "Stop", "session_id": sid, "cwd": "/nonexistent"}
    monkeypatch.setattr(mod, "read_stdin", lambda **_kw: json.dumps(event))
    monkeypatch.setattr(mod, "handle_stop", calls.append)
    with pytest.raises(SystemExit) as exc:
        mod.main()
    assert exc.value.code == 0
    return calls


def test_grant_disables_stop_drift_guard_for_its_session_only(tmp_path: Path, monkeypatch):
    name = "VEXJOY_DRIFT_GUARD_DISABLE"
    grant_dir = tmp_path / "grants"
    monkeypatch.setenv("VEXJOY_BYPASS_GRANT_DIR", str(grant_dir))
    monkeypatch.delenv(name, raising=False)
    mod = _load_drift_guard()

    assert len(_drive_drift_guard(monkeypatch, mod, SID)) == 1
    _grant(grant_dir, OTHER_SID, name)
    assert len(_drive_drift_guard(monkeypatch, mod, SID)) == 1
    _grant(grant_dir, SID, name)
    assert _drive_drift_guard(monkeypatch, mod, SID) == []
