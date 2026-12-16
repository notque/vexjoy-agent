"""Tests for the Claude/Anthropic model-skip guard in gemini-turn-gate-userprompt.py.

Covers hook version 1.1.0 addition: _CLAUDE_MODEL_RE and the early-return guard
in main() that emits valid JSON empty output when the model field matches
claude/anthropic/sonnet/haiku/opus/fable (case-insensitive).

Test cases:
1. claude model string   -> skips injection (valid JSON, no routing mandate)
2. gemini model string   -> proceeds normally (mandate injected for non-trivial prompt)
3. anthropic model string -> skips injection (valid JSON, no routing mandate)
4. empty model string    -> proceeds normally (mandate injected for non-trivial prompt)
5. fable model string    -> skips injection (valid JSON, no routing mandate)
6. ANTHROPIC_MODEL env var -> skips injection when event has no model key
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TURN_GATE = ROOT / "hooks" / "gemini-turn-gate-userprompt.py"

_NON_TRIVIAL_PROMPT = "Refactor the authentication module and add unit tests for OAuth"


def _run(
    payload: dict,
    env_override: dict[str, str] | None = None,
    env_remove: list[str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.pop("CLAUDECODE", None)  # simulate a non-Claude harness unless a test sets it
    for key in env_remove or []:
        env.pop(key, None)
    if env_override:
        env.update(env_override)
    return subprocess.run(
        [sys.executable, str(TURN_GATE)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def _assert_valid_json_skip(res: subprocess.CompletedProcess[str]) -> None:
    """Assert exit 0, valid JSON stdout, and no routing mandate."""
    assert res.returncode == 0
    assert "[VEXJOY ROUTING MANDATE]" not in res.stdout
    parsed = json.loads(res.stdout)
    assert isinstance(parsed, dict)


class TestClaudeModelSkipGuard:
    """Model-skip guard: claude/anthropic/fable model strings produce valid-JSON empty output."""

    def test_claude_model_skips_injection(self, tmp_path: Path) -> None:
        """Model containing 'claude' produces valid JSON empty output, no mandate."""
        res = _run(
            {
                "session_id": "test-skip-claude",
                "model": "claude-sonnet-4-5",
                "prompt": _NON_TRIVIAL_PROMPT,
            },
            {"VEXJOY_ROUTING_STATE_DIR": str(tmp_path / "state")},
            env_remove=["ANTHROPIC_MODEL", "CLAUDE_MODEL", *_AGY_ENV],
        )
        _assert_valid_json_skip(res)

    def test_anthropic_model_skips_injection(self, tmp_path: Path) -> None:
        """Model containing 'anthropic' produces valid JSON empty output, no mandate."""
        res = _run(
            {
                "session_id": "test-skip-anthropic",
                "model": "us.anthropic.claude-3-opus",
                "prompt": _NON_TRIVIAL_PROMPT,
            },
            {"VEXJOY_ROUTING_STATE_DIR": str(tmp_path / "state")},
            env_remove=["ANTHROPIC_MODEL", "CLAUDE_MODEL", *_AGY_ENV],
        )
        _assert_valid_json_skip(res)

    def test_fable_model_skips_injection(self, tmp_path: Path) -> None:
        """Model containing 'fable' produces valid JSON empty output, no mandate."""
        res = _run(
            {
                "session_id": "test-skip-fable",
                "model": "fable",
                "prompt": _NON_TRIVIAL_PROMPT,
            },
            {"VEXJOY_ROUTING_STATE_DIR": str(tmp_path / "state")},
            env_remove=["ANTHROPIC_MODEL", "CLAUDE_MODEL", *_AGY_ENV],
        )
        _assert_valid_json_skip(res)

    def test_anthropic_model_env_var_skips_injection(self, tmp_path: Path) -> None:
        """ANTHROPIC_MODEL env var triggers skip when event has no model key."""
        res = _run(
            {
                "session_id": "test-skip-env",
                "prompt": _NON_TRIVIAL_PROMPT,
            },
            {
                "VEXJOY_ROUTING_STATE_DIR": str(tmp_path / "state"),
                "ANTHROPIC_MODEL": "claude-opus-4",
            },
            env_remove=["CLAUDE_MODEL", *_AGY_ENV],
        )
        _assert_valid_json_skip(res)

    def test_gemini_model_injects_mandate(self, tmp_path: Path) -> None:
        """Gemini model string proceeds normally and injects the routing mandate."""
        res = _run(
            {
                "session_id": "test-gemini",
                "model": "gemini-2.0-flash",
                "prompt": _NON_TRIVIAL_PROMPT,
            },
            {"VEXJOY_ROUTING_STATE_DIR": str(tmp_path / "state")},
            env_remove=["ANTHROPIC_MODEL", "CLAUDE_MODEL", *_AGY_ENV],
        )
        assert res.returncode == 0
        assert "[VEXJOY ROUTING MANDATE]" in res.stdout

    def test_empty_model_injects_mandate(self, tmp_path: Path) -> None:
        """Absent model field proceeds normally and injects the routing mandate."""
        res = _run(
            {
                "session_id": "test-no-model",
                "prompt": _NON_TRIVIAL_PROMPT,
            },
            {"VEXJOY_ROUTING_STATE_DIR": str(tmp_path / "state")},
            env_remove=["ANTHROPIC_MODEL", "CLAUDE_MODEL", *_AGY_ENV],
        )
        assert res.returncode == 0
        assert "[VEXJOY ROUTING MANDATE]" in res.stdout


_AGY_ENV = (
    "HARNESS",
    "AGY_SESSION",
    "ANTIGRAVITY_BRAIN_DIR",
    "ANTIGRAVITY_AGENT",
    "ANTIGRAVITY_APP_DATA_DIR",
    "ANTIGRAVITY_CONVERSATION_ID",
    "VEXJOY_HOOK_RUNTIME",
)


class TestClaudeCodeSessionSkip:
    """CLAUDECODE=1 skips the Gemini-only mandate; Simple work may run in the Claude main thread."""

    def test_claude_code_env_skips_injection_without_model(self, tmp_path: Path) -> None:
        res = _run(
            {"session_id": "test-claudecode", "prompt": _NON_TRIVIAL_PROMPT},
            {"VEXJOY_ROUTING_STATE_DIR": str(tmp_path / "state"), "CLAUDECODE": "1"},
            env_remove=["ANTHROPIC_MODEL", "CLAUDE_MODEL", *_AGY_ENV],
        )
        _assert_valid_json_skip(res)

    def test_antigravity_signal_overrides_claude_code_env(self, tmp_path: Path) -> None:
        res = _run(
            {"session_id": "test-claudecode-agy", "prompt": _NON_TRIVIAL_PROMPT},
            {"VEXJOY_ROUTING_STATE_DIR": str(tmp_path / "state"), "CLAUDECODE": "1", "AGY_SESSION": "1"},
            env_remove=["ANTHROPIC_MODEL", "CLAUDE_MODEL", *_AGY_ENV],
        )
        assert res.returncode == 0
        assert "[VEXJOY ROUTING MANDATE]" in res.stdout


class TestDSlashCommandMandate:
    """/d emits a main-loop Turn-1 mandate while /do keeps the dispatch-first mandate."""

    def test_d_invocation_emits_main_loop_mandate(self, tmp_path: Path) -> None:
        res = _run(
            {
                "session_id": "test-d-mandate",
                "prompt": "/d refactor the hook guards and add tests",
            },
            {"VEXJOY_ROUTING_STATE_DIR": str(tmp_path / "state"), "ANTIGRAVITY_AGENT": "1"},
            env_remove=["ANTHROPIC_MODEL", "CLAUDE_MODEL", *_AGY_ENV],
        )
        assert res.returncode == 0
        ctx = json.loads(res.stdout)["hookSpecificOutput"]["additionalContext"]
        assert "[VEXJOY ROUTING MANDATE]" in ctx
        assert "/d runs in the main loop by default" in ctx
        assert "ROUTING (/d):" in ctx
        assert "Classification: Trivial" in ctx
        assert 'build-dispatch.py (provider="google")' in ctx
        assert "dispatch_reason" in ctx
        assert "invoke_subagent" in ctx
        assert "run_workflow" in ctx
        assert "never collapse multiple planned subagents" in ctx

    def test_do_invocation_keeps_existing_dispatch_mandate(self, tmp_path: Path) -> None:
        res = _run(
            {
                "session_id": "test-do-mandate",
                "prompt": "/do refactor the hook guards and add tests",
            },
            {"VEXJOY_ROUTING_STATE_DIR": str(tmp_path / "state"), "ANTIGRAVITY_AGENT": "1"},
            env_remove=["ANTHROPIC_MODEL", "CLAUDE_MODEL", *_AGY_ENV],
        )
        assert res.returncode == 0
        ctx = json.loads(res.stdout)["hookSpecificOutput"]["additionalContext"]
        assert "[VEXJOY ROUTING MANDATE] Non-trivial task." in ctx
        assert 'Workspace="inherit"' in ctx
        assert 'Workspace="branch"' in ctx
        assert "ROUTING (/d):" not in ctx


class TestFirstMessageOnlyPerSession:
    """Routing mandate fires only on the first message of a session."""

    def test_second_different_prompt_in_same_session_skips_and_preserves_routed(self, tmp_path: Path) -> None:
        state_dir = tmp_path / "state"
        env = {"VEXJOY_ROUTING_STATE_DIR": str(state_dir), "ANTIGRAVITY_AGENT": "1"}

        first = _run(
            {"session_id": "sess-multi-1", "prompt": _NON_TRIVIAL_PROMPT},
            env,
            env_remove=["ANTHROPIC_MODEL", "CLAUDE_MODEL", *_AGY_ENV],
        )
        assert first.returncode == 0
        assert "[VEXJOY ROUTING MANDATE]" in first.stdout

        # Simulate routing gate marking the session routed after Turn 1
        state_file = state_dir / "routing-state-sess-multi-1.json"
        state = json.loads(state_file.read_text(encoding="utf-8"))
        state["routed"] = True
        state_file.write_text(json.dumps(state), encoding="utf-8")

        # Second distinct non-trivial prompt in the same session stays silent and keeps routed=True
        second = _run(
            {
                "session_id": "sess-multi-1",
                "prompt": "Now update the deployment pipeline and add smoke tests",
            },
            env,
            env_remove=["ANTHROPIC_MODEL", "CLAUDE_MODEL", *_AGY_ENV],
        )
        _assert_valid_json_skip(second)
        after = json.loads(state_file.read_text(encoding="utf-8"))
        assert after["routed"] is True

    def test_trivial_first_message_suppresses_later_non_trivial_in_same_session(self, tmp_path: Path) -> None:
        state_dir = tmp_path / "state"
        env = {"VEXJOY_ROUTING_STATE_DIR": str(state_dir), "ANTIGRAVITY_AGENT": "1"}

        first = _run(
            {"session_id": "sess-trivial-first", "prompt": "proceed"},
            env,
            env_remove=["ANTHROPIC_MODEL", "CLAUDE_MODEL", *_AGY_ENV],
        )
        _assert_valid_json_skip(first)

        second = _run(
            {"session_id": "sess-trivial-first", "prompt": _NON_TRIVIAL_PROMPT},
            env,
            env_remove=["ANTHROPIC_MODEL", "CLAUDE_MODEL", *_AGY_ENV],
        )
        _assert_valid_json_skip(second)

    def test_new_session_id_still_fires_on_first_message(self, tmp_path: Path) -> None:
        state_dir = tmp_path / "state"
        env = {"VEXJOY_ROUTING_STATE_DIR": str(state_dir), "ANTIGRAVITY_AGENT": "1"}

        first_session = _run(
            {"session_id": "sess-a", "prompt": _NON_TRIVIAL_PROMPT},
            env,
            env_remove=["ANTHROPIC_MODEL", "CLAUDE_MODEL", *_AGY_ENV],
        )
        assert first_session.returncode == 0
        assert "[VEXJOY ROUTING MANDATE]" in first_session.stdout

        second_session = _run(
            {"session_id": "sess-b", "prompt": _NON_TRIVIAL_PROMPT},
            env,
            env_remove=["ANTHROPIC_MODEL", "CLAUDE_MODEL", *_AGY_ENV],
        )
        assert second_session.returncode == 0
        assert "[VEXJOY ROUTING MANDATE]" in second_session.stdout

    def test_antigravity_conversation_id_env_fallback(self, tmp_path: Path) -> None:
        state_dir = tmp_path / "state"
        env = {
            "VEXJOY_ROUTING_STATE_DIR": str(state_dir),
            "ANTIGRAVITY_CONVERSATION_ID": "conv-env-123",
        }

        first = _run(
            {"prompt": _NON_TRIVIAL_PROMPT},
            env,
            env_remove=["ANTHROPIC_MODEL", "CLAUDE_MODEL", *_AGY_ENV],
        )
        assert first.returncode == 0
        assert "[VEXJOY ROUTING MANDATE]" in first.stdout

        second = _run(
            {"prompt": "Add integration tests for the billing worker"},
            env,
            env_remove=["ANTHROPIC_MODEL", "CLAUDE_MODEL", *_AGY_ENV],
        )
        _assert_valid_json_skip(second)
