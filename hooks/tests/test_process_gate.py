"""Process gates advise by default: the call goes through and the reason shows once per session."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parent.parent
DROP = ("PLAN_GATE_BYPASS", "SYNTHESIS_GATE_BYPASS", "DISPATCH_SPEC_GATE_BYPASS", "CLAUDE_PROJECT_DIR")


def _run(hook: str, event: dict, home: Path, **env: str) -> dict:
    base = {k: v for k, v in os.environ.items() if k not in DROP}
    result = subprocess.run(
        [sys.executable, str(HOOKS / f"{hook}.py")],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        env=base | {"HOME": str(home), "USERPROFILE": str(home)} | env,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout).get("hookSpecificOutput", {}) if result.stdout.strip() else {}


def _event(hook: str, tmp_path: Path, session: str = "session-one") -> dict:
    repo = tmp_path / "repo"
    if not repo.exists():
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        (repo / "skills" / "x").mkdir(parents=True)
        (repo / "adr").mkdir()
        (repo / "adr" / "a.md").write_text("# a\n", encoding="utf-8")
        session_file = {"adr_path": "adr/a.md", "adr_name": "a", "domain": "a"}
        (repo / ".adr-session.json").write_text(json.dumps(session_file), encoding="utf-8")
    common = {"session_id": session, "cwd": str(repo), "hook_event_name": "PreToolUse"}
    if hook == "pretool-dispatch-spec-gate":
        prompt = "[do-route] agent=general-purpose skill=x complexity=medium\nfix it"
        return common | {"tool_name": "Agent", "tool_input": {"prompt": prompt}}
    target = str(repo / "skills" / "x" / "SKILL.md")
    return common | {"tool_name": "Write", "tool_input": {"file_path": target, "content": "x"}}


@pytest.mark.parametrize("hook", ["pretool-plan-gate", "pretool-synthesis-gate", "pretool-dispatch-spec-gate"])
def test_gate_advises_once_and_blocks_on_request(hook: str, tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    first = _run(hook, _event(hook, tmp_path), home)
    assert "permissionDecision" not in first
    assert "Advice, not a block" in first["additionalContext"]
    assert not _run(hook, _event(hook, tmp_path), home).get("additionalContext")
    assert _run(hook, _event(hook, tmp_path, "session-two"), home)["additionalContext"]
    blocked = _run(hook, _event(hook, tmp_path), home, VEXJOY_PROCESS_GATES="deny")
    assert blocked["permissionDecision"] == "deny"


def test_disallowed_effort_still_blocks(tmp_path: Path) -> None:
    event = _event("pretool-dispatch-spec-gate", tmp_path)
    event["tool_input"]["prompt"] = "[do-route] agent=general-purpose skill=x complexity=simple effort=max\nfix it"
    assert _run("pretool-dispatch-spec-gate", event, tmp_path)["permissionDecision"] == "deny"


def test_unsafe_plan_gate_target_still_blocks(tmp_path: Path) -> None:
    event = _event("pretool-plan-gate", tmp_path)
    event["tool_input"]["file_path"] = "../skills/x/SKILL.md"
    assert _run("pretool-plan-gate", event, tmp_path)["permissionDecision"] == "deny"


def test_advice_survives_a_broken_state_path_and_ignores_changing_numbers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import process_gate

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    event = {"session_id": "s"}
    assert process_gate.first_time("g", "plan is 30 hours old", event)
    assert not process_gate.first_time("g", "plan is 31 hours old", event)
    state = tmp_path / ".claude" / "state" / "process-gates"
    shutil.rmtree(state)
    state.write_text("a file, not a directory", encoding="utf-8")
    assert process_gate.first_time("g", "x", event)
    assert process_gate.first_time("g", "x", event)
