"""Tests for scripts/generate-codex-hooks-json.py."""

import importlib.util
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Module import helper (hyphen in filename requires importlib)
# ---------------------------------------------------------------------------

_SCRIPT_PATH = Path(__file__).parent.parent / "generate-codex-hooks-json.py"


def _load_module():
    """Load generate-codex-hooks-json.py as a module."""
    spec = importlib.util.spec_from_file_location("generate_codex_hooks_json", _SCRIPT_PATH)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


_mod = _load_module()
parse_allowlist = _mod.parse_allowlist
build_hooks_json = _mod.build_hooks_json


# ---------------------------------------------------------------------------
# Test 1: Empty allowlist
# ---------------------------------------------------------------------------


def test_empty_allowlist_produces_empty_hooks():
    """Empty allowlist text produces {'hooks': {}}."""
    entries = parse_allowlist("")
    result = build_hooks_json(entries)
    assert result == {"hooks": {}}


def test_comments_and_blanks_only_produces_empty():
    """Allowlist with only comments and blank lines produces empty hooks."""
    text = "# This is a comment\n\n# Another comment\n"
    entries = parse_allowlist(text)
    result = build_hooks_json(entries)
    assert result == {"hooks": {}}


# ---------------------------------------------------------------------------
# Test 2: Single SessionStart with no matcher
# ---------------------------------------------------------------------------


def test_single_session_start_no_matcher():
    """SessionStart entry with no matcher gets default matcher 'startup|resume'."""
    text = "SessionStart:afk-mode.py matcher=startup|resume class=native mode=native failure=open\n"
    entries = parse_allowlist(text)
    result = build_hooks_json(entries, codex_hooks_dir="/home/user/.codex/hooks")

    assert "SessionStart" in result["hooks"]
    blocks = result["hooks"]["SessionStart"]
    assert len(blocks) == 1
    block = blocks[0]
    assert block["matcher"] == "startup|resume"
    assert len(block["hooks"]) == 1
    hook = block["hooks"][0]
    assert hook["type"] == "command"
    assert "afk-mode.py" in hook["command"]
    assert hook["timeout"] == 600


# ---------------------------------------------------------------------------
# Test 3: Multiple SessionStart entries grouped into one matcher block
# ---------------------------------------------------------------------------


def test_multiple_session_start_entries_grouped():
    """Multiple SessionStart entries are grouped into one matcher block."""
    text = (
        "SessionStart:afk-mode.py matcher=startup|resume class=native mode=native failure=open\n"
        "SessionStart:operator-context-detector.py matcher=startup|resume class=native mode=native failure=open\n"
        "SessionStart:session-adr-health-check.py matcher=startup|resume class=native mode=native failure=open\n"
    )
    entries = parse_allowlist(text)
    result = build_hooks_json(entries, codex_hooks_dir="/fake/hooks")

    blocks = result["hooks"]["SessionStart"]
    assert len(blocks) == 1, "All SessionStart entries share the same default matcher, so only one block."
    hook_list = blocks[0]["hooks"]
    assert len(hook_list) == 3
    names = [h["command"] for h in hook_list]
    assert any("afk-mode.py" in n for n in names)
    assert any("operator-context-detector.py" in n for n in names)
    assert any("session-adr-health-check.py" in n for n in names)


# ---------------------------------------------------------------------------
# Test 4: PreToolUse without matcher raises ValueError
# ---------------------------------------------------------------------------


def test_pretooluse_without_matcher_raises():
    """PreToolUse entry without matcher raises ValueError mentioning 'Bash'."""
    text = "PreToolUse:pretool-branch-safety.py class=native mode=native failure=closed\n"
    with pytest.raises(ValueError) as exc_info:
        parse_allowlist(text)
    assert "matcher" in str(exc_info.value)


def test_posttooluse_without_matcher_raises():
    """PostToolUse entry without matcher raises ValueError mentioning 'Bash'."""
    text = "PostToolUse:posttool-bash-injection-scan.py class=native mode=native failure=open\n"
    with pytest.raises(ValueError) as exc_info:
        parse_allowlist(text)
    assert "matcher" in str(exc_info.value)


# ---------------------------------------------------------------------------
# Test 5: PreToolUse+PostToolUse with Bash matcher produce separate event keys
# ---------------------------------------------------------------------------


def test_pretooluse_and_posttooluse_with_bash_matcher():
    """PreToolUse and PostToolUse with Bash matcher produce separate event keys."""
    text = (
        "PreToolUse:pretool-branch-safety.py matcher=Bash class=native mode=native failure=closed\n"
        "PostToolUse:posttool-bash-injection-scan.py matcher=Bash class=native mode=native failure=open\n"
    )
    entries = parse_allowlist(text)
    result = build_hooks_json(entries, codex_hooks_dir="/fake/hooks")

    assert "PreToolUse" in result["hooks"]
    assert "PostToolUse" in result["hooks"]

    pre_blocks = result["hooks"]["PreToolUse"]
    assert len(pre_blocks) == 1
    assert pre_blocks[0]["matcher"] == "Bash"
    assert len(pre_blocks[0]["hooks"]) == 1

    post_blocks = result["hooks"]["PostToolUse"]
    assert len(post_blocks) == 1
    assert post_blocks[0]["matcher"] == "Bash"
    assert len(post_blocks[0]["hooks"]) == 1


# ---------------------------------------------------------------------------
# Test 6: Comments and blank lines are ignored
# ---------------------------------------------------------------------------


def test_comments_and_blank_lines_ignored():
    """Lines starting with # and empty lines do not become entries."""
    text = (
        "# Phase 1: safe on Codex v0.114.0+\n"
        "\n"
        "SessionStart:afk-mode.py matcher=startup|resume class=native mode=native failure=open\n"
        "\n"
        "# Another comment\n"
        "Stop:routing-outcome-stop-fallback.py class=native mode=native failure=open\n"
    )
    entries = parse_allowlist(text)
    assert len(entries) == 2
    events = [e["event"] for e in entries]
    assert "SessionStart" in events
    assert "Stop" in events


# ---------------------------------------------------------------------------
# Test 7: Malformed line raises ValueError with line number
# ---------------------------------------------------------------------------


def test_malformed_line_raises_with_line_number():
    """A line without ':' raises ValueError that includes the line number."""
    text = "# comment\n\nbadline-no-colon\n"
    with pytest.raises(ValueError) as exc_info:
        parse_allowlist(text)
    msg = str(exc_info.value)
    assert "3" in msg, f"Expected line number 3 in error: {msg}"


def test_malformed_unknown_event_raises():
    """An unknown event name raises ValueError."""
    text = "UnknownEvent:some-hook.py\n"
    with pytest.raises(ValueError) as exc_info:
        parse_allowlist(text)
    assert "UnknownEvent" in str(exc_info.value)


# ---------------------------------------------------------------------------
# Test 8: UserPromptSubmit entry has no matcher field in output
# ---------------------------------------------------------------------------


def test_user_prompt_submit_no_matcher_field():
    """UserPromptSubmit entry produces a block without a 'matcher' key."""
    text = "UserPromptSubmit:review-false-positive-capture.py class=native mode=native failure=open\n"
    entries = parse_allowlist(text)
    result = build_hooks_json(entries, codex_hooks_dir="/fake/hooks")

    assert "UserPromptSubmit" in result["hooks"]
    blocks = result["hooks"]["UserPromptSubmit"]
    assert len(blocks) == 1
    assert "matcher" not in blocks[0], "UserPromptSubmit blocks must not have a 'matcher' field."
    assert "hooks" in blocks[0]


def test_stop_entry_no_matcher_field():
    """Stop entry produces a block without a 'matcher' key."""
    text = "Stop:routing-outcome-stop-fallback.py class=native mode=native failure=open\n"
    entries = parse_allowlist(text)
    result = build_hooks_json(entries, codex_hooks_dir="/fake/hooks")

    blocks = result["hooks"]["Stop"]
    assert len(blocks) == 1
    assert "matcher" not in blocks[0]


def test_adapted_stop_command_preserves_stop_mode_for_block_translation():
    """Stop hooks that exit 2 must run through stop mode for Codex continuation."""
    entries = parse_allowlist("Stop:stop-drift-guard.py class=adapted mode=stop failure=open\n")
    result = build_hooks_json(entries, codex_hooks_dir="/fake/hooks")

    command = result["hooks"]["Stop"][0]["hooks"][0]["command"]
    assert "--event Stop" in command
    assert "--mode stop" in command
    assert "--failure-policy open" in command


# ---------------------------------------------------------------------------
# Test 9: End-to-end CLI with --dry-run produces valid JSON
# ---------------------------------------------------------------------------


def test_cli_dry_run_produces_valid_json():
    """CLI invocation with --dry-run prints valid JSON to stdout."""
    allowlist_text = (
        "# Phase 1 hooks\n"
        "SessionStart:afk-mode.py matcher=startup|resume class=native mode=native failure=open\n"
        "UserPromptSubmit:review-false-positive-capture.py class=native mode=native failure=open\n"
        "PreToolUse:pretool-branch-safety.py matcher=Bash class=native mode=native failure=closed\n"
        "Stop:routing-outcome-stop-fallback.py class=native mode=native failure=open\n"
    )
    with tempfile.TemporaryDirectory() as tmpdir:
        allowlist_path = Path(tmpdir) / "allowlist.txt"
        allowlist_path.write_text(allowlist_text, encoding="utf-8")

        result = subprocess.run(
            [
                sys.executable,
                str(_SCRIPT_PATH),
                "--allowlist",
                str(allowlist_path),
                "--dry-run",
                "--codex-hooks-dir",
                "/fake/hooks",
            ],
            capture_output=True,
            text=True,
        )

    assert result.returncode == 0, f"CLI exited non-zero: {result.stderr}"
    parsed = json.loads(result.stdout)

    assert "hooks" in parsed
    assert "SessionStart" in parsed["hooks"]
    assert "UserPromptSubmit" in parsed["hooks"]
    assert "PreToolUse" in parsed["hooks"]
    assert "Stop" in parsed["hooks"]

    # Verify structure depth: hooks.SessionStart[0].hooks[0].command
    session_hook = parsed["hooks"]["SessionStart"][0]["hooks"][0]
    assert session_hook["type"] == "command"
    assert "afk-mode.py" in session_hook["command"]
    assert session_hook["timeout"] == 600


# ---------------------------------------------------------------------------
# Test 10: Event ordering is canonical
# ---------------------------------------------------------------------------


def test_event_ordering():
    """Present events retain their relative order from the current release."""
    text = (
        "Stop:routing-outcome-stop-fallback.py class=native mode=native failure=open\n"
        "PostToolUse:posttool-bash-injection-scan.py matcher=Bash class=native mode=native failure=open\n"
        "SessionStart:afk-mode.py matcher=startup|resume class=native mode=native failure=open\n"
        "PreToolUse:pretool-branch-safety.py matcher=Bash class=native mode=native failure=closed\n"
        "UserPromptSubmit:review-false-positive-capture.py class=native mode=native failure=open\n"
    )
    entries = parse_allowlist(text)
    result = build_hooks_json(entries, codex_hooks_dir="/fake/hooks")

    keys = list(result["hooks"].keys())
    expected_order = ["SessionStart", "PreToolUse", "PostToolUse", "UserPromptSubmit", "Stop"]
    assert keys == expected_order, f"Got order: {keys}"


# ---------------------------------------------------------------------------
# Test 11: Command shape uses python3 and the configured hooks dir
# ---------------------------------------------------------------------------


def test_command_shape_uses_configured_dir():
    """Hook command uses python3 and the codex-hooks-dir path."""
    text = "SessionStart:afk-mode.py matcher=startup|resume class=native mode=native failure=open\n"
    entries = parse_allowlist(text)
    result = build_hooks_json(entries, codex_hooks_dir="/home/testuser/.codex/hooks")

    hook = result["hooks"]["SessionStart"][0]["hooks"][0]
    cmd = hook["command"]
    assert cmd.startswith("python3 "), f"Command should start with 'python3 ': {cmd}"
    assert "/home/testuser/.codex/hooks/afk-mode.py" in cmd


def test_command_shape_default_dir_uses_home():
    """Hook command uses $HOME/.codex/hooks when codex_hooks_dir is not specified."""
    import os

    home = os.environ.get("HOME", "~")
    text = "SessionStart:afk-mode.py matcher=startup|resume class=native mode=native failure=open\n"
    entries = parse_allowlist(text)
    result = build_hooks_json(entries)

    hook = result["hooks"]["SessionStart"][0]["hooks"][0]
    cmd = hook["command"]
    assert f"{home}/.codex/hooks/afk-mode.py" in cmd


# ---------------------------------------------------------------------------
# Current Codex hook surface and adapter contract (0.144.1)
# ---------------------------------------------------------------------------


def test_current_codex_event_surface_is_complete():
    """Generator recognizes all ten command-hook events in release order."""
    assert _mod.EVENT_ORDER == [
        "SessionStart",
        "SubagentStart",
        "PreToolUse",
        "PermissionRequest",
        "PostToolUse",
        "PreCompact",
        "PostCompact",
        "UserPromptSubmit",
        "SubagentStop",
        "Stop",
    ]


def test_explicit_adapter_metadata_is_parsed():
    """Allowlist entries carry explicit matcher, adapter mode, and failure policy."""
    entries = parse_allowlist(
        "PreToolUse:pretool-plan-gate.py matcher=Edit|Write class=adapted mode=patch failure=closed\n"
    )
    assert entries == [
        {
            "event": "PreToolUse",
            "filename": "pretool-plan-gate.py",
            "matcher": "Edit|Write",
            "mode": "patch",
            "failure_policy": "closed",
            "classification": "adapted",
        }
    ]


def test_explicit_metadata_requires_classification():
    """Current entries cannot infer native/adapted classification."""
    with pytest.raises(ValueError, match="class"):
        parse_allowlist("Stop:routing-outcome-stop-fallback.py mode=native failure=open")


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("Stop:routing-outcome-stop-fallback.py class=native mode=bogus failure=open", "mode"),
        ("Stop:routing-outcome-stop-fallback.py class=adapted mode=stop failure=bogus", "failure"),
        ("Stop:routing-outcome-stop-fallback.py matcher=* class=adapted mode=stop failure=open", "matcher"),
        ("PreCompact:precompact-archive.py matcher=manual|auto class=adapted mode=patch failure=open", "PreCompact"),
        ("PreToolUse:pretool-plan-gate.py matcher=Bash class=adapted mode=patch failure=closed", "patch"),
    ],
)
def test_invalid_adapter_metadata_is_rejected(line, expected):
    """Impossible event/matcher/mode combinations fail before installation."""
    with pytest.raises(ValueError, match=expected):
        parse_allowlist(line)


def test_generated_command_uses_adapter_cli_contract():
    """Every explicit entry runs its target through the shared adapter."""
    entries = parse_allowlist(
        "PreToolUse:pretool-plan-gate.py matcher=Edit|Write class=adapted mode=patch failure=closed\n"
    )
    result = build_hooks_json(entries, codex_hooks_dir="/fake hooks", windows=False)
    hook = result["hooks"]["PreToolUse"][0]["hooks"][0]
    command = hook["command"]
    assert command == (
        "python3 '/fake hooks/codex-hook-adapter.py' "
        "--hook '/fake hooks/pretool-plan-gate.py' "
        "--event PreToolUse --matcher 'Edit|Write' --mode patch --failure-policy closed"
    )


def test_windows_quoting_handles_spaces_pipes_and_trailing_backslash():
    """windows=True uses cmd.exe double-quoting and escapes trailing backslashes."""
    entries = parse_allowlist(
        "PreToolUse:pretool-plan-gate.py matcher=Edit|Write class=adapted mode=patch failure=closed\n"
    )
    result = build_hooks_json(entries, codex_hooks_dir=r"C:\Users\Jo Doe\.codex\hooks", windows=True)
    command = result["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    assert "'" not in command
    assert r'"C:\Users\Jo Doe\.codex\hooks/codex-hook-adapter.py"' in command
    assert '--matcher "Edit|Write"' in command
    # Trailing backslash in a quoted argument must be doubled for CRT argv parsing.
    assert _mod.quote_cmd("C:\\dir\\", windows=True) == '"C:\\dir\\\\"'


@pytest.mark.parametrize("bad_dir", [r"C:\Users\%USERNAME%\hooks", r"C:\Users\!VAR!\hooks", 'C:\\"bad"', "a\nb"])
def test_windows_quoting_rejects_cmd_metachars(bad_dir):
    """windows=True refuses values cmd.exe would expand or split."""
    entries = parse_allowlist(
        "PreToolUse:pretool-plan-gate.py matcher=Edit|Write class=adapted mode=patch failure=closed\n"
    )
    with pytest.raises(ValueError, match=r"cmd\.exe"):
        build_hooks_json(entries, codex_hooks_dir=bad_dir, windows=True)


def test_all_ten_events_build_in_canonical_order():
    """Generated JSON keeps the release event order regardless of allowlist order."""
    text = "\n".join(
        [
            "Stop:routing-outcome-stop-fallback.py class=native mode=native failure=open",
            "SubagentStop:routing-outcome-recorder.py matcher=* class=native mode=native failure=open",
            "UserPromptSubmit:review-false-positive-capture.py class=native mode=native failure=open",
            "PostCompact:postcompact-handler.py matcher=manual|auto class=native mode=native failure=open",
            "PreCompact:precompact-archive.py matcher=manual|auto class=adapted mode=precompact failure=open",
            "PostToolUse:posttool-bash-injection-scan.py matcher=Bash class=native mode=native failure=open",
            "PermissionRequest:security-review-hook.py matcher=Bash class=native mode=native failure=closed",
            "PreToolUse:pretool-branch-safety.py matcher=Bash class=native mode=native failure=closed",
            "SubagentStart:session-adr-health-check.py matcher=* class=native mode=native failure=open",
            "SessionStart:session-context.py matcher=startup|resume class=native mode=native failure=open",
        ]
    )
    result = build_hooks_json(parse_allowlist(text), codex_hooks_dir="/fake/hooks")
    assert list(result["hooks"]) == _mod.EVENT_ORDER


@pytest.mark.parametrize("matcher", ["Edit|Write", "apply_patch", "^apply_patch$"])
def test_patch_mode_accepts_documented_apply_patch_aliases(matcher):
    """Codex documents both canonical and Claude-compatible edit matchers."""
    entries = parse_allowlist(
        f"PreToolUse:pretool-plan-gate.py matcher={matcher} class=adapted mode=patch failure=closed"
    )
    assert entries[0]["matcher"] == matcher


def test_native_tool_events_accept_mcp_regex_matchers():
    """Current Codex tool hooks can target MCP tool names as well as Bash."""
    entries = parse_allowlist(
        "PermissionRequest:security-review-hook.py matcher=mcp__filesystem__.* class=native mode=native failure=closed"
    )
    assert entries[0]["matcher"] == "mcp__filesystem__.*"


def test_build_rejects_missing_target_hook(tmp_path):
    """hooks.json is never built with a command pointing at a missing source file."""
    entries = parse_allowlist("Stop:missing-hook.py class=native mode=native failure=open")
    with pytest.raises(ValueError, match=r"missing-hook\.py"):
        build_hooks_json(entries, codex_hooks_dir="/fake/hooks", source_hooks_dir=tmp_path)


def test_cli_rejects_allowlist_with_missing_target_hook(tmp_path):
    """CLI generation fails before replacing hooks.json when a target is absent."""
    allowlist = tmp_path / "allowlist.txt"
    output = tmp_path / "hooks.json"
    allowlist.write_text("Stop:missing-hook.py class=native mode=native failure=open\n", encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            str(_SCRIPT_PATH),
            "--allowlist",
            str(allowlist),
            "--source-hooks-dir",
            str(tmp_path / "hooks"),
            "--output",
            str(output),
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert "missing-hook.py" in result.stderr
    assert not output.exists()


def test_subagent_start_warmstart_builds_a_subagent_start_block():
    """The SubagentStart warm-start hook mirrors to Codex once a maintainer adds this line."""
    line = "SubagentStart:subagent-start-warmstart.py matcher=* class=native mode=native failure=open"
    entries = parse_allowlist(line)
    result = build_hooks_json(entries, codex_hooks_dir="/codex/hooks", windows=False)
    assert list(result["hooks"]) == ["SubagentStart"]
    block = result["hooks"]["SubagentStart"][0]
    assert block["matcher"] == "*"
    command = block["hooks"][0]["command"]
    assert "--hook /codex/hooks/subagent-start-warmstart.py" in command
    assert "--event SubagentStart" in command


# ---------------------------------------------------------------------------
# The unified gate guards Codex Bash as well as apply_patch, failing closed
# ---------------------------------------------------------------------------

_REPO = _SCRIPT_PATH.resolve().parent.parent
_ALLOWLIST_PATH = _REPO / "scripts" / "codex-hooks-allowlist.txt"


def test_one_hook_may_register_under_two_matchers():
    """One Claude registration can need a native Bash entry and an apply_patch entry."""
    entries = parse_allowlist(
        "PreToolUse:pretool-unified-gate.py matcher=Bash class=native mode=native failure=closed\n"
        "PreToolUse:pretool-unified-gate.py matcher=Edit|Write class=adapted mode=patch failure=closed\n"
    )
    assert [(e["matcher"], e["mode"]) for e in entries] == [("Bash", "native"), ("Edit|Write", "patch")]


def test_exact_duplicate_registration_is_rejected():
    line = "PreToolUse:pretool-plan-gate.py matcher=Edit|Write class=adapted mode=patch failure=closed\n"
    with pytest.raises(ValueError, match=r"Duplicate hook registration: PreToolUse:pretool-plan-gate\.py"):
        parse_allowlist(line + line)


def _production_unified_gate_on_bash() -> list[str]:
    """The generated command for the unified gate in the shipped Codex config, as argv."""
    entries = parse_allowlist(_ALLOWLIST_PATH.read_text(encoding="utf-8"))
    hooks = build_hooks_json(entries, codex_hooks_dir=str(_REPO / "hooks"))["hooks"]
    commands = [
        handler["command"]
        for block in hooks["PreToolUse"]
        if block.get("matcher") == "Bash"
        for handler in block["hooks"]
        if "pretool-unified-gate.py" in handler["command"]
    ]
    assert len(commands) == 1, commands
    is_posix = os.name != "nt"
    parts = shlex.split(commands[0], posix=is_posix)
    if not is_posix:
        parts = [p[1:-1] if len(p) >= 2 and p[0] == '"' and p[-1] == '"' else p for p in parts]
    return parts


def test_production_config_runs_the_unified_gate_on_bash_failing_closed():
    args = _production_unified_gate_on_bash()
    assert args[args.index("--mode") + 1] == "native"
    assert args[args.index("--failure-policy") + 1] == "closed"


@pytest.mark.parametrize("command", ["rm -rf /", "python3 -m http.server 8080"])
def test_unified_gate_denies_a_dangerous_bash_command_through_the_adapter(command, tmp_path):
    """The command string is only data in the payload; nothing runs it."""
    args = _production_unified_gate_on_bash()
    args[0] = sys.executable
    payload = {
        "session_id": "codex-unified-gate",
        "cwd": str(tmp_path),
        "hook_event_name": "PreToolUse",
        "turn_id": "turn-1",
        "tool_name": "Bash",
        "tool_use_id": "tool-1",
        "tool_input": {"command": command},
    }
    # A gate bypass left in the caller's shell would let the probe through.
    env = {k: v for k, v in os.environ.items() if not k.endswith("_BYPASS")}
    env.update(
        HOME=str(tmp_path / "home"),
        CLAUDE_LEARNING_DIR=str(tmp_path / "learning"),
        CLAUDE_HOOK_ERRORS_PATH=str(tmp_path / "hook-errors.jsonl"),
    )

    result = subprocess.run(
        args, input=json.dumps(payload), capture_output=True, text=True, cwd=tmp_path, env=env, timeout=60
    )

    assert result.returncode == 0, result.stderr
    inner = json.loads(result.stdout)["hookSpecificOutput"]
    assert inner["permissionDecision"] == "deny", result.stdout
    # The gate itself denied: an adapter failure would also deny, under failure=closed.
    assert "[codex-hook-adapter]" not in inner["permissionDecisionReason"]
