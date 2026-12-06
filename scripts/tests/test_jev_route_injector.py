"""Tests for hooks/jev-route-injector-userprompt.py (v3: route-only).

Covers:
- extract_prompt: all field paths (prompt, message, userMessage, tool_input.prompt, empty/invalid)
- extract_request_text: /d matching, plain-text non-matching, /d with args, empty /d, non-/d input
- run_jev_route: success, timeout, non-zero exit, invalid JSON, missing script
- build_injection: just jev_result, with agent findings, no compose/tool results
- main: full pipeline mock, non-/d passthrough, empty stdin, bad JSON stdin
- read_recent_agent_findings: session-scoped reads, stale files, bad IDs
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Import the module under test (hooks/ is not a package; use spec loader).
_HOOKS_DIR = Path(__file__).resolve().parents[2] / "hooks"
if str(_HOOKS_DIR) not in sys.path:
    sys.path.insert(0, str(_HOOKS_DIR))
# Also need hooks/lib on path for hook_utils/stdin_timeout.
_HOOKS_LIB = _HOOKS_DIR / "lib"
if str(_HOOKS_LIB) not in sys.path:
    sys.path.insert(0, str(_HOOKS_LIB))

_spec = importlib.util.spec_from_file_location("jev_route_injector", _HOOKS_DIR / "jev-route-injector-userprompt.py")
# Prevent the if __name__ == "__main__" block from running during import.
_mod = importlib.util.module_from_spec(_spec)
_mod.__name__ = "jev_route_injector"
_spec.loader.exec_module(_mod)

hook = _mod  # alias for readability


@pytest.fixture(autouse=True)
def _isolate_jev_route_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate Antigravity PreInvocation dedup state so tests do not collide when run inside agy."""
    monkeypatch.setenv("VEXJOY_JEV_ROUTE_STATE_DIR", str(tmp_path / "jev-route-state"))
    for var in (
        "ANTIGRAVITY_AGENT",
        "VEXJOY_HOOK_RUNTIME",
        "ANTIGRAVITY_APP_DATA_DIR",
        "ANTIGRAVITY_CONVERSATION_ID",
        "ANTIGRAVITY_SESSION_ID",
        "AGY_SESSION_ID",
        "HARNESS",
        "AGY_SESSION",
        "ANTIGRAVITY_BRAIN_DIR",
    ):
        monkeypatch.delenv(var, raising=False)


# ------------------------------------------------------------------ #
# Module-level constants (v3: compose/tools removed)
# ------------------------------------------------------------------ #


class TestModuleConstants:
    """Route constants exist."""

    def test_outer_timeout_covers_bounded_gateway_retries(self) -> None:
        worst_gateway_seconds = 3 * hook.JEV_ROUTE_ATTEMPT_TIMEOUT_SECONDS + 2 * 5
        assert worst_gateway_seconds + 2 <= hook.JEV_ROUTE_TIMEOUT_SECONDS
        assert hook.JEV_ROUTE_TIMEOUT_SECONDS < 26


# ------------------------------------------------------------------ #
# extract_prompt
# ------------------------------------------------------------------ #


class TestExtractPrompt:
    """Test all field paths for prompt extraction."""

    def test_top_level_prompt(self) -> None:
        assert hook.extract_prompt({"prompt": "hello"}) == "hello"

    def test_message_field(self) -> None:
        assert hook.extract_prompt({"message": "hello"}) == "hello"

    def test_user_message_field(self) -> None:
        assert hook.extract_prompt({"userMessage": "hello"}) == "hello"

    def test_tool_input_prompt(self) -> None:
        assert hook.extract_prompt({"tool_input": {"prompt": "hello"}}) == "hello"

    def test_priority_order_prompt_wins(self) -> None:
        event = {"prompt": "first", "message": "second", "userMessage": "third"}
        assert hook.extract_prompt(event) == "first"

    def test_priority_order_message_over_user_message(self) -> None:
        event = {"message": "second", "userMessage": "third"}
        assert hook.extract_prompt(event) == "second"

    def test_empty_dict(self) -> None:
        assert hook.extract_prompt({}) == ""

    def test_non_dict_input(self) -> None:
        assert hook.extract_prompt("not a dict") == ""
        assert hook.extract_prompt(None) == ""
        assert hook.extract_prompt([]) == ""

    def test_empty_string_prompt_falls_through(self) -> None:
        assert hook.extract_prompt({"prompt": "", "message": "fallback"}) == "fallback"

    def test_non_string_prompt_falls_through(self) -> None:
        assert hook.extract_prompt({"prompt": 42, "message": "fallback"}) == "fallback"

    def test_tool_input_non_dict(self) -> None:
        assert hook.extract_prompt({"tool_input": "not a dict"}) == ""

    def test_tool_input_empty_string(self) -> None:
        assert hook.extract_prompt({"tool_input": {"prompt": ""}}) == ""


# ------------------------------------------------------------------ #
# extract_request_text
# ------------------------------------------------------------------ #


class TestExtractRequestText:
    """Test /d pattern matching."""

    def test_do_with_request(self) -> None:
        assert hook.extract_request_text("/d fix the bug") == "fix the bug"

    def test_do_alone(self) -> None:
        assert hook.extract_request_text("/d") == ""

    def test_do_with_leading_spaces(self) -> None:
        assert hook.extract_request_text("  /d fix it") == "fix it"

    def test_do_case_insensitive(self) -> None:
        assert hook.extract_request_text("/D fix it") == "fix it"

    def test_do_with_newline(self) -> None:
        assert hook.extract_request_text("/d\nfix the bug") == "fix the bug"

    def test_do_does_not_match(self) -> None:
        assert hook.extract_request_text("/do something") is None

    def test_design_does_not_match(self) -> None:
        assert hook.extract_request_text("/design a page") is None

    def test_non_slash_do(self) -> None:
        assert hook.extract_request_text("hello world") is None

    def test_empty_string(self) -> None:
        assert hook.extract_request_text("") is None

    def test_do_in_middle_does_not_match(self) -> None:
        assert hook.extract_request_text("please /d fix it") is None


# ------------------------------------------------------------------ #
# run_jev_route
# ------------------------------------------------------------------ #


class TestRunJevRoute:
    """Test jev-route.py subprocess execution."""

    @patch("subprocess.run")
    def test_success(self, mock_run: MagicMock) -> None:
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=json.dumps({"matched": True, "agent": "code-reviewer"}),
        )
        result = hook.run_jev_route("fix the bug")
        assert result == {"matched": True, "agent": "code-reviewer"}
        call_args = mock_run.call_args[0][0]
        assert "jev-route.py" in call_args[1]
        assert "--request-file" in call_args
        assert "--with-model-routing" in call_args
        assert "--previous-request-file" not in call_args

    def test_passes_previous_request_file_from_model_routing_state_and_cleans_up(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        state_dir = tmp_path / "mr-state"
        state_dir.mkdir(parents=True)
        (state_dir / "turn-state-sess-prev.json").write_text(
            json.dumps(
                {
                    "turn_index": 1,
                    "last_human_message": "Where is verify_token defined?",
                    "last_request_hash": "0000000000000000",
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_STATE_DIR", str(state_dir))

        seen: dict = {}

        def fake_run(argv, **_kwargs):
            seen["argv"] = argv
            prev_path = Path(argv[argv.index("--previous-request-file") + 1])
            seen["prev_path"] = prev_path
            seen["prev_text"] = prev_path.read_text(encoding="utf-8")
            seen["prev_mode"] = prev_path.stat().st_mode & 0o777
            return MagicMock(returncode=0, stdout=json.dumps({"matched": True, "model_routing": {"status": "ok"}}))

        with patch("subprocess.run", side_effect=fake_run):
            res = hook.run_jev_route(
                "fix verify_token bug", session_id="sess-prev", raw_prompt="/d fix verify_token bug"
            )

        assert res == {"matched": True, "model_routing": {"status": "ok"}}
        assert "--with-model-routing" in seen["argv"]
        assert "--previous-request-file" in seen["argv"]
        assert seen["prev_text"] == "Where is verify_token defined?"
        assert seen["prev_mode"] == 0o600
        assert not seen["prev_path"].exists()

    def test_previous_request_file_handles_parallel_hook_ordering_and_timeout_cleanup(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import hashlib

        state_dir = tmp_path / "mr-state"
        state_dir.mkdir(parents=True)
        raw_prompt = "/d refactor login flow"
        cur_hash = hashlib.sha256(raw_prompt.encode("utf-8")).hexdigest()[:16]
        # Simulate jev-model-route-userprompt having already advanced state for this exact prompt.
        (state_dir / "turn-state-sess-race.json").write_text(
            json.dumps(
                {
                    "turn_index": 2,
                    "last_human_message": raw_prompt,
                    "previous_human_message": "Inspect auth.py",
                    "last_request_hash": cur_hash,
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_STATE_DIR", str(state_dir))

        seen: dict = {}

        def fake_timeout(argv, **_kwargs):
            prev_path = Path(argv[argv.index("--previous-request-file") + 1])
            seen["prev_path"] = prev_path
            seen["prev_text"] = prev_path.read_text(encoding="utf-8")
            raise subprocess.TimeoutExpired(cmd=argv, timeout=20)

        with patch("subprocess.run", side_effect=fake_timeout):
            assert hook.run_jev_route("refactor login flow", session_id="sess-race", raw_prompt=raw_prompt) is None

        assert seen["prev_text"] == "Inspect auth.py"
        assert not seen["prev_path"].exists()

    def test_prompt_travels_in_a_private_temp_file_not_argv(self) -> None:
        secret_prompt = "--help deploy with token ghp_" + "x" * 36
        seen: dict = {}

        def fake_run(argv, **_kwargs):
            path = Path(argv[argv.index("--request-file") + 1])
            seen["argv"] = argv
            seen["text"] = path.read_text(encoding="utf-8")
            seen["mode"] = path.stat().st_mode & 0o777
            seen["path"] = path
            return MagicMock(returncode=0, stdout=json.dumps({"matched": True}))

        with patch("subprocess.run", side_effect=fake_run):
            assert hook.run_jev_route(secret_prompt) == {"matched": True}

        assert all(secret_prompt not in arg and "ghp_" not in arg for arg in seen["argv"])
        assert "--request" not in seen["argv"]
        assert seen["text"] == secret_prompt
        assert seen["mode"] == 0o600
        assert not seen["path"].exists()

    @patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="x", timeout=20))
    def test_temp_file_is_removed_when_the_script_times_out(self, mock_run: MagicMock) -> None:
        assert hook.run_jev_route("test") is None
        argv = mock_run.call_args[0][0]
        assert not Path(argv[argv.index("--request-file") + 1]).exists()

    @patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="x", timeout=20))
    def test_timeout_returns_none(self, _mock: MagicMock) -> None:
        assert hook.run_jev_route("test") is None

    @patch("subprocess.run", side_effect=OSError("no such file"))
    def test_os_error_returns_none(self, _mock: MagicMock) -> None:
        assert hook.run_jev_route("test") is None

    @patch("subprocess.run")
    def test_nonzero_exit_returns_none(self, mock_run: MagicMock) -> None:
        mock_run.return_value = MagicMock(returncode=1, stdout="")
        assert hook.run_jev_route("test") is None

    @patch("subprocess.run")
    def test_invalid_json_returns_none(self, mock_run: MagicMock) -> None:
        mock_run.return_value = MagicMock(returncode=0, stdout="not json{{{")
        assert hook.run_jev_route("test") is None

    @patch("subprocess.run")
    def test_non_dict_json_returns_none(self, mock_run: MagicMock) -> None:
        mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps([1, 2, 3]))
        assert hook.run_jev_route("test") is None

    def test_missing_script_returns_none(self) -> None:
        with patch.object(Path, "is_file", return_value=False):
            assert hook.run_jev_route("test") is None


# ------------------------------------------------------------------ #
# build_injection (v3: route-only, no compose/tools)
# ------------------------------------------------------------------ #


class TestBuildInjection:
    """Test injection string construction (v3: no compose/tools)."""

    def test_jev_result_only(self) -> None:
        text = hook.build_injection({"matched": True})
        assert "JEV_RESULT" in text

    def test_json_embedded_correctly(self) -> None:
        data = {"matched": True, "agent": "test-agent"}
        text = hook.build_injection(data)
        assert json.dumps(data) in text

    def test_text_tells_the_model_to_pick_then_finalize(self) -> None:
        text = hook.build_injection({"forced": None})
        assert "--finalize" in text
        assert "do NOT run scripts/jev-route.py again" in text


# ------------------------------------------------------------------ #
# main
# ------------------------------------------------------------------ #


class TestMain:
    """Test the full pipeline in main()."""

    @patch.object(hook, "read_stdin", return_value="")
    def test_empty_stdin_exits_clean(self, _mock: MagicMock) -> None:
        with pytest.raises(SystemExit) as exc_info:
            hook.main()
        assert exc_info.value.code == 0

    @patch.object(hook, "read_stdin", return_value="not json{{{")
    def test_bad_json_stdin_exits_clean(self, _mock: MagicMock) -> None:
        with pytest.raises(SystemExit) as exc_info:
            hook.main()
        assert exc_info.value.code == 0

    @patch.object(hook, "read_stdin", return_value=json.dumps({"prompt": "hello world"}))
    def test_non_d_prompt_exits_clean(self, _mock: MagicMock) -> None:
        with pytest.raises(SystemExit) as exc_info:
            hook.main()
        assert exc_info.value.code == 0

    @patch.object(hook, "read_stdin", return_value=json.dumps({"prompt": "/d"}))
    def test_bare_d_without_request_exits_clean(self, _mock: MagicMock) -> None:
        with pytest.raises(SystemExit) as exc_info:
            hook.main()
        assert exc_info.value.code == 0

    @patch.object(hook, "run_jev_route", return_value=None)
    @patch.object(hook, "read_stdin", return_value=json.dumps({"prompt": "/d fix bug"}))
    def test_route_failure_exits_clean(self, _stdin: MagicMock, _route: MagicMock) -> None:
        with pytest.raises(SystemExit) as exc_info:
            hook.main()
        assert exc_info.value.code == 0

    @patch.object(hook, "run_jev_route", return_value={"matched": True, "agent": "reviewer"})
    @patch.object(hook, "read_stdin", return_value=json.dumps({"prompt": "/d review PR"}))
    def test_route_only_injects_context(
        self,
        _stdin: MagicMock,
        _route: MagicMock,
        capsys: pytest.CaptureFixture,
    ) -> None:
        """v3: route result injected, no compose/tools."""
        with pytest.raises(SystemExit):
            hook.main()
        captured = capsys.readouterr()
        output = json.loads(captured.out)
        ctx = output["hookSpecificOutput"]["additionalContext"]
        assert "JEV_RESULT" in ctx

    @patch.object(hook, "run_jev_route", return_value={"matched": True, "fallback": True})
    @patch.object(hook, "read_stdin", return_value=json.dumps({"prompt": "/d something"}))
    def test_fallback_route_still_injects(
        self,
        _stdin: MagicMock,
        _route: MagicMock,
        capsys: pytest.CaptureFixture,
    ) -> None:
        """v3: fallback routes still inject JEV_RESULT (compose removed)."""
        with pytest.raises(SystemExit):
            hook.main()
        captured = capsys.readouterr()
        output = json.loads(captured.out)
        ctx = output["hookSpecificOutput"]["additionalContext"]
        assert "JEV_RESULT" in ctx

    @patch.object(hook, "run_jev_route", return_value={"matched": False})
    @patch.object(hook, "read_stdin", return_value=json.dumps({"prompt": "/d something"}))
    def test_unmatched_route_still_injects(
        self,
        _stdin: MagicMock,
        _route: MagicMock,
        capsys: pytest.CaptureFixture,
    ) -> None:
        """v3: unmatched routes still inject JEV_RESULT."""
        with pytest.raises(SystemExit):
            hook.main()
        captured = capsys.readouterr()
        output = json.loads(captured.out)
        ctx = output["hookSpecificOutput"]["additionalContext"]
        assert "JEV_RESULT" in ctx


# =============================================================================
# read_recent_agent_findings: reads only the caller's own session file
# =============================================================================
