"""Tests for Antigravity env parity, conversationId resolution, and PreInvocation deduplication
in hooks/jev-route-injector-userprompt.py.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_HOOKS_DIR = Path(__file__).resolve().parents[1]
if str(_HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(_HOOKS_DIR))
_HOOKS_LIB = _HOOKS_DIR / "lib"
if str(_HOOKS_LIB) not in sys.path:
    sys.path.insert(0, str(_HOOKS_LIB))

_spec = importlib.util.spec_from_file_location(
    "jev_route_injector_agy", _HOOKS_DIR / "jev-route-injector-userprompt.py"
)
_mod = importlib.util.module_from_spec(_spec)
_mod.__name__ = "jev_route_injector_agy"
_spec.loader.exec_module(_mod)

hook = _mod

_AGY_ENV_VARS = (
    "ANTIGRAVITY_AGENT",
    "VEXJOY_HOOK_RUNTIME",
    "ANTIGRAVITY_APP_DATA_DIR",
    "ANTIGRAVITY_CONVERSATION_ID",
    "ANTIGRAVITY_SESSION_ID",
    "AGY_SESSION_ID",
    "HARNESS",
    "AGY_SESSION",
    "ANTIGRAVITY_BRAIN_DIR",
)


def _clear_agy_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in _AGY_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.delenv("CODEX_SESSION_ID", raising=False)
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)


@pytest.mark.parametrize(
    ("env_key", "env_val"),
    [
        ("ANTIGRAVITY_AGENT", "1"),
        ("VEXJOY_HOOK_RUNTIME", "antigravity"),
        ("ANTIGRAVITY_APP_DATA_DIR", "/tmp/agy-app"),
        ("ANTIGRAVITY_CONVERSATION_ID", "conv-123"),
        ("ANTIGRAVITY_SESSION_ID", "sess-123"),
        ("AGY_SESSION_ID", "agy-123"),
        ("HARNESS", "agy"),
        ("HARNESS", "AGY"),
        ("AGY_SESSION", "1"),
        ("ANTIGRAVITY_BRAIN_DIR", "/tmp/agy-brain"),
    ],
)
def test_antigravity_env_detection_parity(
    monkeypatch: pytest.MonkeyPatch,
    env_key: str,
    env_val: str,
) -> None:
    _clear_agy_env(monkeypatch)
    assert hook._is_antigravity_env() is False
    assert hook._detect_provider() == "anthropic"

    monkeypatch.setenv(env_key, env_val)
    assert hook._is_antigravity_env() is True
    assert hook._detect_provider() == "antigravity"


def test_resolve_session_id_fallbacks(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_agy_env(monkeypatch)
    assert hook._resolve_session_id({"session_id": "sid-1", "conversationId": "cid-1"}) == "sid-1"
    assert hook._resolve_session_id({"conversationId": "cid-2"}) == "cid-2"
    assert hook._resolve_session_id({}) == ""

    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "env-cid-3")
    assert hook._resolve_session_id({}) == "env-cid-3"
    assert hook._resolve_session_id({"conversationId": "cid-2"}) == "cid-2"


def test_antigravity_preinvocation_deduplicates_same_prompt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    _clear_agy_env(monkeypatch)
    state_dir = tmp_path / "jev_route_state"
    monkeypatch.setenv("VEXJOY_JEV_ROUTE_STATE_DIR", str(state_dir))
    monkeypatch.setenv("ANTIGRAVITY_AGENT", "1")

    event = {"conversationId": "conv-dedup-1", "prompt": "/d fix hook parity"}
    mock_route = MagicMock(return_value={"matched": True, "skill": "toolkit"})

    with (
        patch.object(hook, "read_stdin", return_value=json.dumps(event)),
        patch.object(hook, "run_jev_route", mock_route),
    ):
        # First invocation executes jev-route.py and injects JEV_RESULT.
        with pytest.raises(SystemExit) as exc1:
            hook.main()
        assert exc1.value.code == 0
        out1 = json.loads(capsys.readouterr().out)
        assert "JEV_RESULT" in out1["hookSpecificOutput"]["additionalContext"]
        assert mock_route.call_count == 1
        assert mock_route.call_args[0][1] == "conv-dedup-1"
        assert (state_dir.stat().st_mode & 0o777) == 0o700

        # Second invocation with identical prompt returns empty output without re-running jev-route.py.
        with pytest.raises(SystemExit) as exc2:
            hook.main()
        assert exc2.value.code == 0
        out2 = json.loads(capsys.readouterr().out)
        assert "additionalContext" not in out2.get("hookSpecificOutput", {})
        assert mock_route.call_count == 1

    # Distinct prompt in the same conversation runs jev-route.py again.
    event2 = {"conversationId": "conv-dedup-1", "prompt": "/d run tests now"}
    with (
        patch.object(hook, "read_stdin", return_value=json.dumps(event2)),
        patch.object(hook, "run_jev_route", mock_route),
    ):
        with pytest.raises(SystemExit) as exc3:
            hook.main()
        assert exc3.value.code == 0
        out3 = json.loads(capsys.readouterr().out)
        assert "JEV_RESULT" in out3["hookSpecificOutput"]["additionalContext"]
        assert mock_route.call_count == 2


def test_claude_code_does_not_deduplicate_repeated_prompt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    _clear_agy_env(monkeypatch)
    state_dir = tmp_path / "jev_route_state"
    monkeypatch.setenv("VEXJOY_JEV_ROUTE_STATE_DIR", str(state_dir))
    monkeypatch.setenv("CLAUDECODE", "1")

    event = {"session_id": "claude-sess-1", "prompt": "/d fix hook parity"}
    mock_route = MagicMock(return_value={"matched": True, "skill": "toolkit"})

    with (
        patch.object(hook, "read_stdin", return_value=json.dumps(event)),
        patch.object(hook, "run_jev_route", mock_route),
    ):
        for expected_calls in (1, 2):
            with pytest.raises(SystemExit) as exc:
                hook.main()
            assert exc.value.code == 0
            out = json.loads(capsys.readouterr().out)
            assert "JEV_RESULT" in out["hookSpecificOutput"]["additionalContext"]
            assert mock_route.call_count == expected_calls

    assert not state_dir.exists()
