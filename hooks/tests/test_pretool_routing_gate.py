"""Behavior and protocol tests for Gemini Turn-1 routing enforcement hooks."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ROUTING_GATE = ROOT / "hooks" / "pretool-routing-gate.py"
TURN_GATE = ROOT / "hooks" / "gemini-turn-gate-userprompt.py"


def run_hook(
    hook_path: Path,
    payload: dict,
    env_override: dict[str, str] | None = None,
    env_remove: list[str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    # Simulate a non-Claude harness: the turn gate skips Claude Code sessions
    # (CLAUDECODE=1), and this suite itself often runs inside one.
    env.pop("CLAUDECODE", None)
    if env_remove:
        for k in env_remove:
            env.pop(k, None)
    if env_override:
        env.update(env_override)
    return subprocess.run(
        [sys.executable, str(hook_path)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def test_turn_gate_non_trivial_injects_mandate(tmp_path: Path):
    state_dir = tmp_path / "routing_state"
    session_id = "test-session-1"
    payload = {
        "session_id": session_id,
        "prompt": "Refactor the authentication module and add unit tests for OAuth",
    }
    res = run_hook(TURN_GATE, payload, {"VEXJOY_ROUTING_STATE_DIR": str(state_dir)})
    assert res.returncode == 0
    assert "[VEXJOY ROUTING MANDATE]" in res.stdout

    # Verify state file was created and marked not routed
    state_file = state_dir / f"routing-state-{session_id}.json"
    assert state_file.is_file()
    state = json.loads(state_file.read_text())
    assert state["routed"] is False
    assert state["non_trivial"] is True


def test_turn_gate_trivial_continuation_does_not_inject(tmp_path: Path):
    state_dir = tmp_path / "routing_state"
    session_id = "test-session-2"
    payload = {
        "session_id": session_id,
        "prompt": "proceed",
    }
    res = run_hook(TURN_GATE, payload, {"VEXJOY_ROUTING_STATE_DIR": str(state_dir)})
    assert res.returncode == 0
    assert "[VEXJOY ROUTING MANDATE]" not in res.stdout

    state_file = state_dir / f"routing-state-{session_id}.json"
    assert state_file.is_file()
    state = json.loads(state_file.read_text())
    assert state["routed"] is True
    assert state["non_trivial"] is False


def test_routing_gate_allows_read_only_tools(tmp_path: Path):
    state_dir = tmp_path / "routing_state"
    session_id = "test-session-3"

    # Read tool
    res = run_hook(
        ROUTING_GATE,
        {"session_id": session_id, "tool_name": "Read", "tool_input": {"file_path": "foo.txt"}},
        {"VEXJOY_ROUTING_STATE_DIR": str(state_dir)},
    )
    assert res.returncode == 0
    assert "deny" not in res.stdout

    # Read-only git status command
    res = run_hook(
        ROUTING_GATE,
        {"session_id": session_id, "tool_name": "Bash", "tool_input": {"command": "git status"}},
        {"VEXJOY_ROUTING_STATE_DIR": str(state_dir)},
    )
    assert res.returncode == 0
    assert "deny" not in res.stdout


def test_routing_gate_allows_subagent_dispatch(tmp_path: Path):
    state_dir = tmp_path / "routing_state"
    session_id = "test-session-4"

    res = run_hook(
        ROUTING_GATE,
        {
            "session_id": session_id,
            "tool_name": "Agent",
            "tool_input": {"subagent_type": "python-general-engineer", "prompt": "fix bug"},
        },
        {"VEXJOY_ROUTING_STATE_DIR": str(state_dir), "HARNESS": "agy"},
    )
    assert res.returncode == 0
    assert "deny" not in res.stdout

    # Subagent dispatch should mark session as routed in state
    state_file = state_dir / f"routing-state-{session_id}.json"
    assert state_file.is_file()
    state = json.loads(state_file.read_text())
    assert state["routed"] is True


def test_routing_gate_denies_mutating_tool_when_unrouted(tmp_path: Path):
    state_dir = tmp_path / "routing_state"
    session_id = "test-session-5"

    # Initialize unrouted state
    state_file = state_dir / f"routing-state-{session_id}.json"
    state_dir.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"session_id": session_id, "routed": False, "non_trivial": True}))

    # Attempt edit_file — must use HARNESS=agy so provider guard does not short-circuit
    res = run_hook(
        ROUTING_GATE,
        {
            "session_id": session_id,
            "tool_name": "Edit",
            "tool_input": {"file_path": "src/main.rs", "old_string": "a", "new_string": "b"},
        },
        {"VEXJOY_ROUTING_STATE_DIR": str(state_dir), "HARNESS": "agy"},
    )
    assert res.returncode == 0
    data = json.loads(res.stdout)
    assert data["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "VexJoy Routing Gate" in data["hookSpecificOutput"]["permissionDecisionReason"]

    # Attempt mutating bash command
    res = run_hook(
        ROUTING_GATE,
        {
            "session_id": session_id,
            "tool_name": "Bash",
            "tool_input": {"command": "cargo test"},
        },
        {"VEXJOY_ROUTING_STATE_DIR": str(state_dir), "HARNESS": "agy"},
    )
    assert res.returncode == 0
    data = json.loads(res.stdout)
    assert data["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_routing_gate_allows_when_bypass_or_routed(tmp_path: Path):
    state_dir = tmp_path / "routing_state"
    session_id = "test-session-6"

    # Bypass env
    res = run_hook(
        ROUTING_GATE,
        {
            "session_id": session_id,
            "tool_name": "Edit",
            "tool_input": {"file_path": "src/main.rs"},
        },
        {"VEXJOY_ROUTING_STATE_DIR": str(state_dir), "ROUTING_GATE_BYPASS": "1"},
    )
    assert res.returncode == 0
    assert "deny" not in res.stdout

    # State already routed
    state_file = state_dir / f"routing-state-{session_id}.json"
    state_dir.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"session_id": session_id, "routed": True, "non_trivial": True}))

    res = run_hook(
        ROUTING_GATE,
        {
            "session_id": session_id,
            "tool_name": "Bash",
            "tool_input": {"command": "cargo test"},
        },
        {"VEXJOY_ROUTING_STATE_DIR": str(state_dir), "HARNESS": "agy"},
    )
    assert res.returncode == 0
    assert "deny" not in res.stdout


def test_routing_gate_allows_claude_session_no_agy_env(tmp_path: Path):
    """Claude/Anthropic sessions (no AGY env vars) must never be blocked."""
    state_dir = tmp_path / "routing_state"
    session_id = "test-session-claude-1"

    # Initialize unrouted state — same setup that would block AGY sessions
    state_file = state_dir / f"routing-state-{session_id}.json"
    state_dir.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"session_id": session_id, "routed": False, "non_trivial": True}))

    # No AGY env vars present (standard Claude/Anthropic session)
    res = run_hook(
        ROUTING_GATE,
        {
            "session_id": session_id,
            "tool_name": "Edit",
            "tool_input": {"file_path": "src/main.rs", "old_string": "a", "new_string": "b"},
        },
        {
            "VEXJOY_ROUTING_STATE_DIR": str(state_dir),
            "HARNESS": "",
            "AGY_SESSION": "",
            "ANTIGRAVITY_BRAIN_DIR": "",
            "ANTIGRAVITY_AGENT": "",
            "ANTIGRAVITY_APP_DATA_DIR": "",
            "ANTIGRAVITY_CONVERSATION_ID": "",
            "VEXJOY_HOOK_RUNTIME": "",
        },
    )
    assert res.returncode == 0
    assert "deny" not in res.stdout, "Routing gate must not block Claude/Anthropic sessions (no AGY env)"


def test_routing_gate_enforces_for_agy_session(tmp_path: Path):
    """AGY/Gemini sessions must still be blocked when unrouted."""
    state_dir = tmp_path / "routing_state"
    session_id = "test-session-agy-1"

    state_file = state_dir / f"routing-state-{session_id}.json"
    state_dir.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"session_id": session_id, "routed": False, "non_trivial": True}))

    res = run_hook(
        ROUTING_GATE,
        {
            "session_id": session_id,
            "tool_name": "Edit",
            "tool_input": {"file_path": "src/main.rs", "old_string": "a", "new_string": "b"},
        },
        {"VEXJOY_ROUTING_STATE_DIR": str(state_dir), "HARNESS": "agy"},
    )
    assert res.returncode == 0
    data = json.loads(res.stdout)
    assert data["hookSpecificOutput"]["permissionDecision"] == "deny", (
        "Routing gate must still block AGY sessions when unrouted"
    )


def test_routing_gate_enforces_for_agy_session_env2(tmp_path: Path):
    """AGY_SESSION=1 env var also triggers enforcement."""
    state_dir = tmp_path / "routing_state"
    session_id = "test-session-agy-2"

    state_file = state_dir / f"routing-state-{session_id}.json"
    state_dir.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"session_id": session_id, "routed": False, "non_trivial": True}))

    res = run_hook(
        ROUTING_GATE,
        {
            "session_id": session_id,
            "tool_name": "Bash",
            "tool_input": {"command": "cargo test"},
        },
        {"VEXJOY_ROUTING_STATE_DIR": str(state_dir), "AGY_SESSION": "1"},
    )
    assert res.returncode == 0
    data = json.loads(res.stdout)
    assert data["hookSpecificOutput"]["permissionDecision"] == "deny", "AGY_SESSION=1 must trigger enforcement"


def test_routing_gate_enforces_for_agy_session_env3(tmp_path: Path):
    """ANTIGRAVITY_BRAIN_DIR env var also triggers enforcement."""
    state_dir = tmp_path / "routing_state"
    session_id = "test-session-agy-3"

    state_file = state_dir / f"routing-state-{session_id}.json"
    state_dir.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"session_id": session_id, "routed": False, "non_trivial": True}))

    res = run_hook(
        ROUTING_GATE,
        {
            "session_id": session_id,
            "tool_name": "Edit",
            "tool_input": {"file_path": "src/main.rs", "old_string": "a", "new_string": "b"},
        },
        {"VEXJOY_ROUTING_STATE_DIR": str(state_dir), "ANTIGRAVITY_BRAIN_DIR": str(tmp_path / "brain")},
    )
    assert res.returncode == 0
    data = json.loads(res.stdout)
    assert data["hookSpecificOutput"]["permissionDecision"] == "deny", "ANTIGRAVITY_BRAIN_DIR must trigger enforcement"


def test_routing_gate_enforces_for_agy_session_case_insensitive(tmp_path: Path):
    """HARNESS='AGY' (uppercase) must trigger enforcement case-insensitively."""
    state_dir = tmp_path / "routing_state"
    session_id = "test-session-agy-case"

    state_file = state_dir / f"routing-state-{session_id}.json"
    state_dir.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"session_id": session_id, "routed": False, "non_trivial": True}))

    res = run_hook(
        ROUTING_GATE,
        {
            "session_id": session_id,
            "tool_name": "Edit",
            "tool_input": {"file_path": "src/main.rs", "old_string": "a", "new_string": "b"},
        },
        {"VEXJOY_ROUTING_STATE_DIR": str(state_dir), "HARNESS": "AGY"},
    )
    assert res.returncode == 0
    data = json.loads(res.stdout)
    assert data["hookSpecificOutput"]["permissionDecision"] == "deny", (
        "HARNESS='AGY' (uppercase) must trigger enforcement"
    )


def test_routing_gate_allows_claude_session_unset_env(tmp_path: Path):
    """Claude/Anthropic sessions with AGY env vars unset (deleted) must be allowed."""
    state_dir = tmp_path / "routing_state"
    session_id = "test-session-claude-unset"

    state_file = state_dir / f"routing-state-{session_id}.json"
    state_dir.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"session_id": session_id, "routed": False, "non_trivial": True}))

    res = run_hook(
        ROUTING_GATE,
        {
            "session_id": session_id,
            "tool_name": "Edit",
            "tool_input": {"file_path": "src/main.rs", "old_string": "a", "new_string": "b"},
        },
        env_override={"VEXJOY_ROUTING_STATE_DIR": str(state_dir)},
        env_remove=[
            "HARNESS",
            "AGY_SESSION",
            "ANTIGRAVITY_BRAIN_DIR",
            "ANTIGRAVITY_AGENT",
            "ANTIGRAVITY_APP_DATA_DIR",
            "ANTIGRAVITY_CONVERSATION_ID",
            "VEXJOY_HOOK_RUNTIME",
        ],
    )
    assert res.returncode == 0
    assert "deny" not in res.stdout


def test_routing_gate_allows_when_state_not_explicitly_nontrivial(tmp_path: Path):
    """If state is not explicitly marked non-trivial, tool use is allowed even if AGY env is set and transcript missing."""
    state_dir = tmp_path / "routing_state"
    session_id = "test-session-no-nontrivial-state"

    # State file does NOT have non_trivial=True (e.g. empty or omitted)
    res = run_hook(
        ROUTING_GATE,
        {
            "session_id": session_id,
            "tool_name": "Edit",
            "tool_input": {"file_path": "src/main.rs", "old_string": "a", "new_string": "b"},
        },
        {
            "VEXJOY_ROUTING_STATE_DIR": str(state_dir),
            "HARNESS": "agy",
            "ANTIGRAVITY_BRAIN_DIR": str(tmp_path / "brain"),
        },
    )
    assert res.returncode == 0
    assert "deny" not in res.stdout


@pytest.mark.parametrize(
    "approval_prompt",
    [
        "[Approved] job_package_02_phase_01b.md",
        "> [Approved] job_package_02_phase_01b.md",
        "> /artifact\nReview submitted\n> [Approved] job_package_02_phase_01b.md",
        "/artifact review submitted",
        "approved, proceed with the 4 subagents",
        "approve and execute the plan",
    ],
)
def test_turn_gate_approved_artifact_continuation_does_not_inject(tmp_path: Path, approval_prompt: str):
    """Artifact reviews and plan approvals should not re-trigger turn-1 routing mandates."""
    state_dir = tmp_path / "routing_state"
    session_id = "test-session-approval"
    payload = {
        "session_id": session_id,
        "prompt": approval_prompt,
    }
    res = run_hook(TURN_GATE, payload, {"VEXJOY_ROUTING_STATE_DIR": str(state_dir)})
    assert res.returncode == 0
    assert "[VEXJOY ROUTING MANDATE]" not in res.stdout

    state_file = state_dir / f"routing-state-{session_id}.json"
    assert state_file.is_file()
    state = json.loads(state_file.read_text())
    assert state["routed"] is True
    assert state["non_trivial"] is False


def test_turn_gate_mandate_text_includes_multi_subagent_directive(tmp_path: Path):
    """Non-trivial prompt mandate must forbid collapsing multi-subagent plans into one."""
    state_dir = tmp_path / "routing_state"
    session_id = "test-session-multi-agent-directive"
    payload = {
        "session_id": session_id,
        "prompt": "Implement the full dynamic schema registry and tantivy integration",
    }
    res = run_hook(TURN_GATE, payload, {"VEXJOY_ROUTING_STATE_DIR": str(state_dir)})
    assert res.returncode == 0
    data = json.loads(res.stdout)
    ctx = data["hookSpecificOutput"]["additionalContext"]
    assert "[VEXJOY ROUTING MANDATE]" in ctx
    assert "never collapse multiple planned subagents into a single monolithic subagent dispatch" in ctx
    assert 'Workspace="inherit"' in ctx
    assert 'Workspace="branch"' in ctx


@pytest.mark.parametrize(
    "mutating_cmd",
    [
        "echo $(rm -rf /tmp/x)",
        "echo `touch /tmp/x`",
        "cat <(touch /tmp/x)",
        "find . -delete",
        "find . -name '*.tmp' -exec rm {} +",
        "find . -execdir sh -c 'echo hi' {} +",
        "find . -ok rm {} ;",
        "find . -okdir rm {} ;",
        "git config user.name evil",
        "git config --global alias.x '!evil'",
        "git config --unset user.name",
        "git config --add alias.x status",
        "git config --replace-all user.name evil",
        "git config -e",
    ],
)
def test_routing_gate_denies_mutating_read_only_bypasses(tmp_path: Path, mutating_cmd: str):
    state_dir = tmp_path / "routing_state"
    session_id = "test-session-ro-bypass"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / f"routing-state-{session_id}.json").write_text(
        json.dumps({"session_id": session_id, "routed": False, "non_trivial": True}),
        encoding="utf-8",
    )

    res = run_hook(
        ROUTING_GATE,
        {"session_id": session_id, "tool_name": "Bash", "tool_input": {"command": mutating_cmd}},
        {"VEXJOY_ROUTING_STATE_DIR": str(state_dir), "HARNESS": "agy"},
    )
    assert res.returncode == 0
    data = json.loads(res.stdout)
    assert data["hookSpecificOutput"]["permissionDecision"] == "deny", mutating_cmd


@pytest.mark.parametrize(
    "read_only_cmd",
    [
        "find . -name '*.py'",
        "git config --get user.name",
        "git config --list",
        "git config -l",
        "git config --get-all remote.origin.url",
        "git config --get-regexp '^alias\\.'",
        "git status",
    ],
)
def test_routing_gate_allows_safe_read_only_bash_and_emits_valid_output(tmp_path: Path, read_only_cmd: str):
    state_dir = tmp_path / "routing_state"
    session_id = "test-session-ro-safe"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / f"routing-state-{session_id}.json").write_text(
        json.dumps({"session_id": session_id, "routed": False, "non_trivial": True}),
        encoding="utf-8",
    )

    res = run_hook(
        ROUTING_GATE,
        {"session_id": session_id, "tool_name": "Bash", "tool_input": {"command": read_only_cmd}},
        {"VEXJOY_ROUTING_STATE_DIR": str(state_dir), "HARNESS": "agy"},
    )
    assert res.returncode == 0
    data = json.loads(res.stdout)
    assert data == {"hookSpecificOutput": {"hookEventName": "PreToolUse"}}


def test_routing_gate_mark_session_routed_uses_unique_temp_file(tmp_path: Path):
    state_dir = tmp_path / "routing_state"
    session_id = "test-session-atomic"
    state_dir.mkdir(parents=True, exist_ok=True)
    # Plant a directory at the old fixed `.tmp` sibling path to prove mkstemp is used.
    (state_dir / f"routing-state-{session_id}.tmp").mkdir()

    res = run_hook(
        ROUTING_GATE,
        {"session_id": session_id, "tool_name": "Agent", "tool_input": {"prompt": "work"}},
        {"VEXJOY_ROUTING_STATE_DIR": str(state_dir), "HARNESS": "agy"},
    )
    assert res.returncode == 0
    state_file = state_dir / f"routing-state-{session_id}.json"
    assert state_file.is_file()
    assert json.loads(state_file.read_text(encoding="utf-8"))["routed"] is True


def test_routing_gate_malformed_json_logs_exception_and_exits_cleanly(tmp_path: Path):
    env = dict(os.environ)
    env.pop("CLAUDECODE", None)
    env.update(
        {
            "HARNESS": "agy",
            "VEXJOY_ROUTING_STATE_DIR": str(tmp_path / "state"),
            "CLAUDE_HOOK_ERRORS_PATH": str(tmp_path / "hook-errors.jsonl"),
        }
    )
    res = subprocess.run(
        [sys.executable, str(ROUTING_GATE)],
        input="{not valid json",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )
    assert res.returncode == 0
    assert "JSONDecodeError" in res.stderr
    assert json.loads(res.stdout) == {"hookSpecificOutput": {"hookEventName": "PreToolUse"}}


def test_routing_gate_checks_event_transcript_path_and_allows_helper_scripts(tmp_path: Path):
    state_dir = tmp_path / "routing_state"
    state_dir.mkdir(parents=True, exist_ok=True)
    session_id = "test-session-tp"
    (state_dir / f"routing-state-{session_id}.json").write_text(
        json.dumps({"session_id": session_id, "routed": False, "non_trivial": True})
    )
    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text(
        json.dumps({"source": "USER_EXPLICIT", "type": "USER_INPUT"})
        + "\n"
        + json.dumps({"source": "MODEL", "content": "=== ROUTING: test ==="})
        + "\n"
    )
    res = run_hook(
        ROUTING_GATE,
        {
            "session_id": session_id,
            "transcript_path": str(transcript),
            "tool_name": "Edit",
            "tool_input": {"file_path": "src/main.rs", "old_string": "a", "new_string": "b"},
        },
        {"VEXJOY_ROUTING_STATE_DIR": str(state_dir), "ANTIGRAVITY_AGENT": "1", "CLAUDECODE": "1"},
    )
    assert res.returncode == 0
    assert "deny" not in res.stdout

    # Helper script allowed before routing
    res_helper = run_hook(
        ROUTING_GATE,
        {
            "session_id": "unrouted-helper",
            "tool_name": "run_command",
            "tool_input": {"CommandLine": "python3 scripts/discover-agy-models.py --no-cache"},
        },
        {"VEXJOY_ROUTING_STATE_DIR": str(state_dir), "ANTIGRAVITY_AGENT": "1"},
    )
    assert res_helper.returncode == 0
    assert "deny" not in res_helper.stdout


@pytest.mark.parametrize(
    "script_cmd",
    [
        "python3 scripts/jev-route.py --request-file /tmp/req.txt --json-compact",
        "python3 scripts/print-route-rules.py --skill toolkit",
        "python3 scripts/d-preflight.py --json",
        "python3 scripts/jev-intent-align.py --intent-file /tmp/intent.txt",
        "python3 scripts/build-dispatch.py --provider google --skill toolkit",
    ],
)
def test_routing_gate_allows_d_helper_scripts_before_routing(tmp_path: Path, script_cmd: str):
    """All /d Phase 1-2 helper scripts must be allowed before the Turn-1 routing banner."""
    state_dir = tmp_path / "routing_state"
    state_dir.mkdir(parents=True, exist_ok=True)
    session_id = "test-session-d-helpers"
    (state_dir / f"routing-state-{session_id}.json").write_text(
        json.dumps({"session_id": session_id, "routed": False, "non_trivial": True}),
        encoding="utf-8",
    )

    res = run_hook(
        ROUTING_GATE,
        {
            "session_id": session_id,
            "tool_name": "run_command",
            "tool_input": {"CommandLine": script_cmd},
        },
        {"VEXJOY_ROUTING_STATE_DIR": str(state_dir), "ANTIGRAVITY_AGENT": "1"},
    )
    assert res.returncode == 0
    assert "deny" not in res.stdout, script_cmd


@pytest.mark.parametrize(
    "banner_text",
    [
        "ROUTING (/d): skill=toolkit pipeline=direct",
        "Classification: Trivial — fixing typo in README",
    ],
)
def test_routing_gate_accepts_d_banners_in_transcript(tmp_path: Path, banner_text: str):
    """/d Phase 3 (ROUTING (/d):) and Phase 1T (Classification: Trivial) satisfy the routing gate."""
    state_dir = tmp_path / "routing_state"
    state_dir.mkdir(parents=True, exist_ok=True)
    session_id = "test-session-d-banner"
    (state_dir / f"routing-state-{session_id}.json").write_text(
        json.dumps({"session_id": session_id, "routed": False, "non_trivial": True}),
        encoding="utf-8",
    )
    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text(
        json.dumps({"source": "USER_EXPLICIT", "type": "USER_INPUT"})
        + "\n"
        + json.dumps({"source": "MODEL", "content": banner_text})
        + "\n",
        encoding="utf-8",
    )

    res = run_hook(
        ROUTING_GATE,
        {
            "session_id": session_id,
            "transcript_path": str(transcript),
            "tool_name": "Edit",
            "tool_input": {"file_path": "src/main.rs", "old_string": "a", "new_string": "b"},
        },
        {"VEXJOY_ROUTING_STATE_DIR": str(state_dir), "ANTIGRAVITY_AGENT": "1"},
    )
    assert res.returncode == 0
    assert "deny" not in res.stdout, banner_text
