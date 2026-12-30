"""Tests for the Antigravity-to-VexJoy hook compatibility adapter (hooks/agy-hook-adapter.py)."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ADAPTER_PATH = ROOT / "hooks" / "agy-hook-adapter.py"


def _load_adapter():
    spec = importlib.util.spec_from_file_location("agy_hook_adapter", ADAPTER_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def adapter():
    return _load_adapter()


def _agy_event(
    event: str = "PreToolUse",
    *,
    conversation_id: str = "conv-agy-123",
    tool_name: str = "run_command",
    args: dict | None = None,
    **extra: object,
) -> dict:
    payload: dict = {
        "hookEventName": event,
        "conversationId": conversation_id,
        "workspacePaths": [str(ROOT)],
        "modelName": "gemini-4-argon-high",
        "stepIndex": 4,
    }
    if event in ("PreToolUse", "PostToolUse"):
        payload["toolCall"] = {
            "name": tool_name,
            "id": "call-1",
            "args": args if args is not None else {"CommandLine": "git status"},
        }
    payload.update(extra)
    return payload


def _write_hook(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "child-hook.py"
    path.write_text(body, encoding="utf-8")
    return path


def _run_cli(
    hook: Path,
    event: str,
    failure_policy: str,
    payload: dict | str,
    *,
    matcher: str = "run_command",
    drain_deferred: bool = False,
    timeout: float = 5,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    stdin = payload if isinstance(payload, str) else json.dumps(payload)
    cmd = [
        sys.executable,
        str(ADAPTER_PATH),
        "--hook",
        str(hook),
        "--event",
        event,
        "--matcher",
        matcher,
        "--failure-policy",
        failure_policy,
        "--timeout",
        str(timeout),
    ]
    if drain_deferred:
        cmd.append("--drain-deferred")
    env = dict(os.environ)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        cmd,
        input=stdin,
        text=True,
        capture_output=True,
        cwd=ROOT,
        env=env,
        check=False,
    )


def test_normalize_agy_payload_maps_camel_case_and_tools(adapter):
    payload = _agy_event(
        "PreToolUse",
        tool_name="run_command",
        args={"CommandLine": "pytest -q", "toolSummary": "Run tests"},
        transcriptPath="/tmp/transcript.jsonl",
    )
    norm = adapter.normalize_agy_payload(payload, agy_event="PreToolUse")

    assert norm["hook_event_name"] == "PreToolUse"
    assert norm["session_id"] == "conv-agy-123"
    assert norm["cwd"] == str(ROOT)
    assert norm["transcript_path"] == "/tmp/transcript.jsonl"
    assert norm["tool_name"] == "Bash"
    assert norm["agy_tool_name"] == "run_command"
    assert norm["tool_input"]["command"] == "pytest -q"
    assert norm["tool_input"]["description"] == "Run tests"


@pytest.mark.parametrize(
    ("agy_tool", "agy_args", "expected_claude_tool", "expected_keys"),
    [
        (
            "write_file",
            {"Path": "/tmp/a.py", "Content": "print(1)\n"},
            "Write",
            {"file_path": "/tmp/a.py", "content": "print(1)\n"},
        ),
        (
            "edit_file",
            {"Path": "/tmp/a.py", "Target": "old", "Replacement": "new"},
            "Edit",
            {"file_path": "/tmp/a.py", "old_string": "old", "new_string": "new"},
        ),
        (
            "read_file",
            {"Path": "/tmp/a.py"},
            "Read",
            {"file_path": "/tmp/a.py"},
        ),
        (
            "invoke_subagent",
            {"TypeName": "research", "Role": "Explorer", "Prompt": "check files", "Model": "flash"},
            "Agent",
            {"subagent_type": "research", "description": "Explorer", "prompt": "check files", "model": "flash"},
        ),
        (
            "run_workflow",
            {"Script": "def workflow(ctx): pass", "Description": "fan-out"},
            "Workflow",
            {"script": "def workflow(ctx): pass", "description": "fan-out"},
        ),
    ],
)
def test_normalize_tool_input_mappings(adapter, agy_tool, agy_args, expected_claude_tool, expected_keys):
    payload = _agy_event("PreToolUse", tool_name=agy_tool, args=agy_args)
    norm = adapter.normalize_agy_payload(payload, agy_event="PreToolUse")
    assert norm["tool_name"] == expected_claude_tool
    for k, v in expected_keys.items():
        assert norm["tool_input"][k] == v


def test_normalize_pre_invocation_maps_to_user_prompt_submit(adapter):
    payload = _agy_event("PreInvocation", lastUserInput="ship the argon feature")
    norm = adapter.normalize_agy_payload(payload, agy_event="PreInvocation")
    assert norm["hook_event_name"] == "UserPromptSubmit"
    assert norm["prompt"] == "ship the argon feature"
    assert norm["userMessage"] == "ship the argon feature"


def test_map_claude_updated_input_to_agy(adapter):
    orig = {"CommandLine": "git push", "WaitMsBeforeAsync": 5000}
    updated = {"command": "git push --force-with-lease"}
    res = adapter.map_claude_updated_input_to_agy("run_command", orig, updated)
    assert res["CommandLine"] == "git push --force-with-lease"
    assert res["WaitMsBeforeAsync"] == 5000

    edit_orig = {"Path": "a.py", "Target": "x", "Replacement": "y"}
    edit_upd = {"file_path": "b.py", "old_string": "x2", "new_string": "y2"}
    edit_res = adapter.map_claude_updated_input_to_agy("edit_file", edit_orig, edit_upd)
    assert edit_res == {"Path": "b.py", "Target": "x2", "Replacement": "y2"}


def test_session_start_and_pre_invocation_emit_inject_steps(adapter):
    norm_event = {"session_id": "conv-1"}
    out_ss = adapter.translate_child_result("SessionStart", 0, "branch briefing", "", normalized_event=norm_event)
    assert out_ss == {"injectSteps": [{"systemMessage": {"systemMessage": "branch briefing"}}]}

    claude_json = json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "UserPromptSubmit",
                "additionalContext": "[do-route] skill=do model=gemini-4-argon",
            }
        }
    )
    out_pre = adapter.translate_child_result("PreInvocation", 0, claude_json, "", normalized_event=norm_event)
    assert out_pre == {
        "injectSteps": [{"systemMessage": {"systemMessage": "[do-route] skill=do model=gemini-4-argon"}}]
    }


def test_pretooluse_allow_deny_ask_and_overwrite(adapter):
    norm_event = {
        "session_id": "conv-1",
        "agy_tool_name": "run_command",
        "agy_tool_args": {"CommandLine": "git status", "WaitMsBeforeAsync": 5000},
    }

    # Exit 0 empty -> allow
    assert adapter.translate_child_result("PreToolUse", 0, "", "", normalized_event=norm_event) == {"decision": "allow"}

    # Exit 2 -> deny with stderr reason
    deny_exit2 = adapter.translate_child_result(
        "PreToolUse", 2, "", "blocked by branch safety", normalized_event=norm_event
    )
    assert deny_exit2 == {
        "decision": "deny",
        "reason": "blocked by branch safety",
    }

    # Claude JSON deny
    claude_deny = json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": "credential file blocked",
            }
        }
    )
    assert adapter.translate_child_result("PreToolUse", 0, claude_deny, "", normalized_event=norm_event) == {
        "decision": "deny",
        "reason": "credential file blocked",
    }

    # Claude JSON overwrite with updatedInput
    claude_overwrite = json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "updatedInput": {"command": "rtk git status"},
            }
        }
    )
    overwrite_out = adapter.translate_child_result("PreToolUse", 0, claude_overwrite, "", normalized_event=norm_event)
    assert overwrite_out == {
        "decision": "allow",
        "overwrite": {"CommandLine": "rtk git status", "WaitMsBeforeAsync": 5000},
    }


def test_posttooluse_returns_empty_json_and_queues_deferred_context_for_pre_invocation(tmp_path: Path):
    state_dir = tmp_path / "agy-state"
    env = {"VEXJOY_AGY_DEFERRED_DIR": str(state_dir)}

    post_hook = _write_hook(
        tmp_path,
        'import json\nprint(json.dumps({"hookSpecificOutput": {"additionalContext": "syntax warning in foo.py"}}))\n',
    )
    post_payload = _agy_event(
        "PostToolUse",
        conversation_id="conv-defer-1",
        tool_name="write_file",
        args={"Path": "foo.py", "Content": "x = 1\n"},
    )
    post_res = _run_cli(post_hook, "PostToolUse", "open", post_payload, matcher="write_file", extra_env=env)
    assert post_res.returncode == 0
    assert json.loads(post_res.stdout) == {}

    pre_hook = _write_hook(tmp_path, 'print("fresh prompt context")\n')
    pre_payload = _agy_event("PreInvocation", conversation_id="conv-defer-1", lastUserInput="next turn")
    pre_res = _run_cli(
        pre_hook,
        "PreInvocation",
        "open",
        pre_payload,
        matcher="",
        drain_deferred=True,
        extra_env=env,
    )
    assert pre_res.returncode == 0
    pre_data = json.loads(pre_res.stdout)
    assert len(pre_data["injectSteps"]) == 1
    injected = pre_data["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "syntax warning in foo.py" in injected
    assert "fresh prompt context" in injected

    # Second PreInvocation after drain should not repeat the old PostToolUse context
    pre_res_2 = _run_cli(
        pre_hook,
        "PreInvocation",
        "open",
        pre_payload,
        matcher="",
        drain_deferred=True,
        extra_env=env,
    )
    assert pre_res_2.returncode == 0
    assert json.loads(pre_res_2.stdout) == {
        "injectSteps": [{"systemMessage": {"systemMessage": "fresh prompt context"}}]
    }


def test_posttooluse_detects_run_command_failure_and_queues_diagnostic(tmp_path: Path):
    state_dir = tmp_path / "agy-state-err"
    env = {"VEXJOY_AGY_DEFERRED_DIR": str(state_dir)}

    noop_hook = _write_hook(tmp_path, "print('{}')\n")
    post_payload = _agy_event(
        "PostToolUse",
        conversation_id="conv-err-cmd",
        tool_name="run_command",
        args={"CommandLine": "pytest"},
        toolResult={"output": "Command exited with code 1.\nFAIL: test_a", "exitCode": 1},
    )
    post_res = _run_cli(noop_hook, "PostToolUse", "open", post_payload, matcher="run_command", extra_env=env)
    assert post_res.returncode == 0
    assert json.loads(post_res.stdout) == {}

    pre_hook = _write_hook(tmp_path, 'print("ready for fixes")\n')
    pre_payload = _agy_event("PreInvocation", conversation_id="conv-err-cmd", lastUserInput="fix it")
    pre_res = _run_cli(
        pre_hook,
        "PreInvocation",
        "open",
        pre_payload,
        matcher="",
        drain_deferred=True,
        extra_env=env,
    )
    assert pre_res.returncode == 0
    pre_data = json.loads(pre_res.stdout)
    assert len(pre_data["injectSteps"]) == 1
    injected = pre_data["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[diagnostic] Tool 'run_command' execution failed (exit code 1" in injected
    assert "ready for fixes" in injected


def test_posttooluse_detects_file_error_and_queues_diagnostic(tmp_path: Path):
    state_dir = tmp_path / "agy-state-file-err"
    env = {"VEXJOY_AGY_DEFERRED_DIR": str(state_dir)}

    noop_hook = _write_hook(tmp_path, "print('{}')\n")
    post_payload = _agy_event(
        "PostToolUse",
        conversation_id="conv-err-file",
        tool_name="edit_file",
        args={"Path": "a.py", "Target": "foo", "Replacement": "bar"},
        toolResult="Error: Target must exactly match existing file text.",
    )
    post_res = _run_cli(noop_hook, "PostToolUse", "open", post_payload, matcher="edit_file", extra_env=env)
    assert post_res.returncode == 0
    assert json.loads(post_res.stdout) == {}

    pre_hook = _write_hook(tmp_path, 'print("retry turn")\n')
    pre_payload = _agy_event("PreInvocation", conversation_id="conv-err-file", lastUserInput="retry")
    pre_res = _run_cli(
        pre_hook,
        "PreInvocation",
        "open",
        pre_payload,
        matcher="",
        drain_deferred=True,
        extra_env=env,
    )
    assert pre_res.returncode == 0
    pre_data = json.loads(pre_res.stdout)
    injected = pre_data["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[diagnostic] Tool 'edit_file' execution failed" in injected


def test_stop_and_post_invocation_translate_continuation_decisions(adapter):
    norm_event = {"session_id": "conv-1"}
    # Stop exit 2 -> continue
    stop_cont = adapter.translate_child_result("Stop", 2, "", "unfinished goals remain", normalized_event=norm_event)
    assert stop_cont == {
        "decision": "continue",
        "reason": "unfinished goals remain",
    }

    # Stop JSON decision=block -> continue
    stop_json = json.dumps({"decision": "block", "reason": "run verification first"})
    assert adapter.translate_child_result("Stop", 0, stop_json, "", normalized_event=norm_event) == {
        "decision": "continue",
        "reason": "run verification first",
    }

    # Stop exit 0 -> allow
    assert adapter.translate_child_result("Stop", 0, "", "", normalized_event=norm_event) == {"decision": "allow"}

    # PostInvocation exit 2 -> force_continue
    post_inv = adapter.translate_child_result("PostInvocation", 2, "", "keep going", normalized_event=norm_event)
    assert post_inv == {
        "terminationBehavior": "force_continue",
    }


def test_failure_policies_on_invalid_input_and_hook_crash(tmp_path: Path):
    crashing_hook = _write_hook(tmp_path, "import sys\nsys.stderr.write('boom\\n')\nsys.exit(1)\n")
    payload = _agy_event("PreToolUse", tool_name="run_command", args={"CommandLine": "rm -rf /"})

    closed_res = _run_cli(crashing_hook, "PreToolUse", "closed", payload)
    assert closed_res.returncode == 0
    closed_data = json.loads(closed_res.stdout)
    assert closed_data["decision"] == "deny"
    assert "boom" in closed_data["reason"]

    open_res = _run_cli(crashing_hook, "PreToolUse", "open", payload)
    assert open_res.returncode == 0
    open_data = json.loads(open_res.stdout)
    assert open_data["decision"] == "allow"


def test_queue_deferred_context_handles_corrupt_json(tmp_path: Path, adapter):
    state_dir = tmp_path / "agy-state-corrupt"
    os.environ["VEXJOY_AGY_DEFERRED_DIR"] = str(state_dir)
    try:
        def_path = adapter._deferred_path("conv-corrupt")
        def_path.parent.mkdir(parents=True, exist_ok=True)
        def_path.write_text("{not valid json", encoding="utf-8")
        adapter.queue_deferred_context("conv-corrupt", "advisory message")
        # Advisory must survive a corrupt file — drain must return it.
        result = adapter.drain_deferred_context("conv-corrupt")
        assert result == ["advisory message"]
    finally:
        os.environ.pop("VEXJOY_AGY_DEFERRED_DIR", None)


def test_deferred_dir_fallback_resolution(tmp_path: Path, adapter, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # never create ~/.gemini in the real home
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    custom_dir = tmp_path / "custom-deferred"
    monkeypatch.setenv("VEXJOY_AGY_DEFERRED_DIR", str(custom_dir))
    assert adapter._deferred_dir() == custom_dir

    monkeypatch.delenv("VEXJOY_AGY_DEFERRED_DIR", raising=False)
    state_root = tmp_path / "custom-state"
    monkeypatch.setenv("VEXJOY_STATE_DIR", str(state_root))
    assert adapter._deferred_dir() == state_root / "agy-deferred"

    monkeypatch.delenv("VEXJOY_STATE_DIR", raising=False)
    default_dir = adapter._deferred_dir()
    assert default_dir == tmp_path / "home" / ".gemini" / "state" / "agy-deferred"
    assert default_dir.is_dir()


# ---------------------------------------------------------------------------
# B-17: the deferred queue's last-resort directory and its parallel writers
# ---------------------------------------------------------------------------

posix_only = pytest.mark.skipif(not hasattr(os, "getuid"), reason="POSIX ownership and modes")


@pytest.fixture
def no_home_queue(tmp_path: Path, monkeypatch):
    """HOME cannot hold ~/.gemini (it is a file), so the queue falls back to the temp dir."""
    import tempfile

    blocked_home = tmp_path / "home-is-a-file"
    blocked_home.write_text("", encoding="utf-8")
    monkeypatch.setenv("HOME", str(blocked_home))
    monkeypatch.setenv("USERPROFILE", str(blocked_home))
    monkeypatch.delenv("VEXJOY_AGY_DEFERRED_DIR", raising=False)
    monkeypatch.delenv("VEXJOY_STATE_DIR", raising=False)
    system_tmp = tmp_path / "system-tmp"
    system_tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(system_tmp))
    return system_tmp


@posix_only
def test_fallback_queue_dir_is_per_user_and_owner_only(adapter, no_home_queue: Path):
    expected = no_home_queue / f"vexjoy-agy-deferred-{os.getuid()}"

    adapter.queue_deferred_context("conv-fallback", "advisory one")

    assert adapter._deferred_dir() == expected
    info = expected.lstat()
    assert info.st_mode & 0o777 == 0o700
    assert info.st_uid == os.getuid()
    assert not (no_home_queue / "vexjoy-agy-deferred").exists(), "no shared directory any more"
    assert adapter.drain_deferred_context("conv-fallback") == ["advisory one"]


@posix_only
def test_fallback_refuses_a_planted_symlink(adapter, no_home_queue: Path, tmp_path: Path):
    attacker = tmp_path / "attacker-readable"
    attacker.mkdir()
    for name in ("vexjoy-agy-deferred", f"vexjoy-agy-deferred-{os.getuid()}"):
        (no_home_queue / name).symlink_to(attacker, target_is_directory=True)

    adapter.queue_deferred_context("conv-symlink", "private advisory")

    assert list(attacker.iterdir()) == [], "nothing may be written through the symlink"
    assert adapter._deferred_dir() is None
    assert adapter.drain_deferred_context("conv-symlink") == []


@posix_only
def test_fallback_refuses_a_dir_owned_by_someone_else(adapter, no_home_queue: Path, monkeypatch):
    other_uid = os.getuid() + 1
    planted = no_home_queue / f"vexjoy-agy-deferred-{other_uid}"
    planted.mkdir(mode=0o700)  # owned by the real uid, not the one the adapter runs as
    monkeypatch.setattr(os, "getuid", lambda: other_uid)

    adapter.queue_deferred_context("conv-foreign", "private advisory")

    assert list(planted.iterdir()) == []
    assert adapter._deferred_dir() is None


@posix_only
def test_fallback_refuses_a_dir_open_to_others(adapter, no_home_queue: Path):
    planted = no_home_queue / f"vexjoy-agy-deferred-{os.getuid()}"
    planted.mkdir()
    planted.chmod(0o777)

    adapter.queue_deferred_context("conv-open", "private advisory")

    assert list(planted.iterdir()) == []
    assert planted.stat().st_mode & 0o777 == 0o777, "the adapter must not change modes it did not set"


def test_leftover_fixed_temp_name_does_not_drop_the_advisory(adapter, tmp_path: Path, monkeypatch):
    queue_dir = tmp_path / "queue"
    monkeypatch.setenv("VEXJOY_AGY_DEFERRED_DIR", str(queue_dir))
    path = adapter._deferred_path("conv-tmp")
    queue_dir.mkdir()
    path.with_suffix(".tmp").mkdir()  # the old shared temp name, left behind

    adapter.queue_deferred_context("conv-tmp", "kept advisory")

    assert adapter.drain_deferred_context("conv-tmp") == ["kept advisory"]
    assert [p.name for p in queue_dir.iterdir() if p.name.endswith(".tmp") and p.is_file()] == []


_QUEUE_DRIVER = """
import importlib.util, sys
spec = importlib.util.spec_from_file_location("agy_driver", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
for n in range(int(sys.argv[3])):
    module.queue_deferred_context("conv-parallel", f"{sys.argv[2]}-{n}")
"""


def test_parallel_queue_writers_keep_every_message(adapter, tmp_path: Path, monkeypatch):
    queue_dir = tmp_path / "queue"
    driver = tmp_path / "driver.py"
    driver.write_text(_QUEUE_DRIVER, encoding="utf-8")
    env = {**os.environ, "VEXJOY_AGY_DEFERRED_DIR": str(queue_dir), "HOME": str(tmp_path)}
    writers, per_writer = 6, 15
    procs = [
        subprocess.Popen(
            [sys.executable, str(driver), str(ADAPTER_PATH), f"w{w}", str(per_writer)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        for w in range(writers)
    ]
    for proc in procs:
        _, err = proc.communicate(timeout=60)
        assert proc.returncode == 0, err.decode()

    monkeypatch.setenv("VEXJOY_AGY_DEFERRED_DIR", str(queue_dir))
    drained = adapter.drain_deferred_context("conv-parallel")
    assert sorted(drained) == sorted(f"w{w}-{n}" for w in range(writers) for n in range(per_writer))


@pytest.mark.skipif(sys.platform == "win32", reason="fcntl lock holder")
def test_a_held_queue_lock_is_waited_for_then_the_write_goes_ahead(adapter, tmp_path: Path, monkeypatch):
    import fcntl
    import time

    queue_dir = tmp_path / "queue"
    queue_dir.mkdir()
    driver = tmp_path / "driver.py"
    driver.write_text(_QUEUE_DRIVER, encoding="utf-8")
    env = {**os.environ, "VEXJOY_AGY_DEFERRED_DIR": str(queue_dir), "HOME": str(tmp_path)}
    with open(queue_dir / adapter._QUEUE_LOCK_NAME, "w") as held:
        fcntl.flock(held.fileno(), fcntl.LOCK_EX)
        started = time.monotonic()
        result = subprocess.run(
            [sys.executable, str(driver), str(ADAPTER_PATH), "held", "1"],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        elapsed = time.monotonic() - started
    assert result.returncode == 0, result.stderr
    assert elapsed >= adapter._LOCK_WAIT_SECONDS
    monkeypatch.setenv("VEXJOY_AGY_DEFERRED_DIR", str(queue_dir))
    assert adapter.drain_deferred_context("conv-parallel") == ["held-0"]


def test_pretooluse_allow_queues_advisory_for_next_preinvocation(adapter, tmp_path: Path, monkeypatch):
    queue_dir = tmp_path / "queue"
    monkeypatch.setenv("VEXJOY_AGY_DEFERRED_DIR", str(queue_dir))
    norm_event = {"session_id": "conv-pre-adv", "agy_tool_name": "read_file", "agy_tool_args": {"Path": ".env"}}
    child_stdout = json.dumps(
        {
            "systemMessage": "ADVISORY: sensitive read",
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "additionalContext": "Check user approval before sharing.",
            },
        }
    )

    out = adapter.translate_child_result("PreToolUse", 0, child_stdout, "", normalized_event=norm_event)
    assert out == {"decision": "allow"}

    pre_inv = adapter.translate_child_result(
        "PreInvocation",
        0,
        "",
        "",
        normalized_event={"session_id": "conv-pre-adv"},
        drain_deferred=True,
    )
    injected = pre_inv["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "ADVISORY: sensitive read" in injected
    assert "Check user approval before sharing." in injected


def test_preinvocation_exit2_and_block_decision_inject_reason(adapter):
    out_exit2 = adapter.translate_child_result(
        "PreInvocation",
        2,
        "",
        "Must confirm destructive plan first.",
        normalized_event={"session_id": "conv-pre-block"},
    )
    msg_exit2 = out_exit2["injectSteps"][0]["errorMessage"]["userMessage"]
    assert "Must confirm destructive plan first." in msg_exit2
    assert out_exit2["terminationBehavior"] == "terminate"

    block_stdout = json.dumps({"decision": "block", "reason": "Gate rejected prompt."})
    out_block = adapter.translate_child_result(
        "PreInvocation",
        0,
        block_stdout,
        "",
        normalized_event={"session_id": "conv-pre-block"},
    )
    msg_block = out_block["injectSteps"][0]["errorMessage"]["userMessage"]
    assert "Gate rejected prompt." in msg_block
    assert out_block["terminationBehavior"] == "terminate"


def test_agy_adapter_decodes_utf8_child_output_cleanly(tmp_path: Path):
    hook = tmp_path / "utf8-hook.py"
    hook.write_text(
        "import json, sys\n"
        "sys.stdin.read()\n"
        "sys.stdout.buffer.write((json.dumps({'additionalContext': 'café 🚀 ok'}, ensure_ascii=False) + '\\n').encode('utf-8'))\n",
        encoding="utf-8",
    )
    env = {**os.environ, "VEXJOY_AGY_DEFERRED_DIR": str(tmp_path / "deferred")}
    result = subprocess.run(
        [sys.executable, str(ADAPTER_PATH), "--hook", str(hook), "--event", "SessionStart"],
        input="{}",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=tmp_path,
        env=env,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    msg = json.loads(result.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "café" in msg and "🚀" in msg


def test_agy_adapter_maps_swarm_and_ignores_exit1_search_commands(adapter):
    claude_tool, claude_input = adapter.map_agy_tool_to_claude(
        "swarm",
        {
            "action": "add",
            "name": "worker-1",
            "brief": "do work",
            "model": "gemini-4-neon-medium",
            "workspace": "share",
        },
    )
    assert claude_tool == "Swarm"
    assert claude_input["action"] == "add"
    assert claude_input["name"] == "worker-1"

    failed, diag = adapter.detect_tool_failure(
        {
            "agy_tool_name": "run_command",
            "tool_input": {"command": "rg -n needle src/"},
            "tool_result": {"is_error": True, "exit_code": 1, "output": ""},
        }
    )
    assert failed is False
    assert diag == ""


def test_routing_decision_recorder_accepts_swarm_brief(tmp_path, monkeypatch):
    import importlib.util
    import io
    import json as _json

    recorder_path = Path(__file__).resolve().parents[1] / "routing-decision-recorder.py"
    spec = importlib.util.spec_from_file_location("routing_decision_recorder", recorder_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    recorded = []
    monkeypatch.setattr(mod, "claim_dispatch", lambda _sid, _sig: True)
    monkeypatch.setattr("learning_db_v2.record_learning", lambda **kw: recorded.append(kw) or "dec-1")
    payload = _json.dumps(
        {
            "tool_name": "Swarm",
            "session_id": "sess-swarm-1",
            "tool_input": {
                "action": "add",
                "name": "worker-1",
                "brief": "[do-route] agent=self skill=testing complexity=complex\nRun tests",
            },
        }
    )

    def _fake_read_stdin(timeout: float = 2) -> str:
        del timeout
        return payload

    monkeypatch.setattr(mod, "read_stdin", _fake_read_stdin)
    with pytest.raises(SystemExit) as exc_info:
        mod.main()
    assert exc_info.value.code == 0
    assert len(recorded) == 1
    assert recorded[0]["key"] == "self:testing"


def test_bypass_env_emits_valid_agy_json(adapter, monkeypatch, capsys):
    for event, expected in (
        ("PreToolUse", {"decision": "allow"}),
        ("Stop", {"decision": "allow"}),
        ("PostToolUse", {}),
    ):
        monkeypatch.setenv("AGY_HOOK_ADAPTER_BYPASS", "1")
        monkeypatch.setattr(sys, "argv", ["agy-hook-adapter.py", "--hook", "dummy.py", "--event", event])
        assert adapter.main() == 0
        out = json.loads(capsys.readouterr().out.strip())
        assert out == expected


def test_preinvocation_block_emits_error_step_and_terminates(adapter):
    for rc, stdout in (
        (2, json.dumps({"reason": "blocked by policy"})),
        (0, json.dumps({"decision": "block", "reason": "denied"})),
        (0, json.dumps({"continue": False, "reason": "stopped"})),
    ):
        out = adapter.translate_child_result(
            "PreInvocation",
            rc,
            stdout,
            "",
            normalized_event={"agy_tool_name": "", "session_id": "conv-pre-1"},
            drain_deferred=False,
        )
        assert out["terminationBehavior"] == "terminate"
        assert out["injectSteps"][0]["errorMessage"]["userMessage"] in ("blocked by policy", "denied", "stopped")


def test_stop_forwards_continuation_active(adapter):
    normalized = adapter.normalize_agy_payload({"conversationId": "c1", "continuationActive": True}, agy_event="Stop")
    assert normalized["stop_hook_active"] is True


def test_map_claude_updated_input_read_file(adapter):
    mapped = adapter.map_claude_updated_input_to_agy("read_file", {"Path": "/old"}, {"file_path": "/new"})
    assert mapped == {"Path": "/new"}


def test_exit2_extracts_structured_stdout_reason(adapter):
    out = adapter.translate_child_result(
        "PreToolUse",
        2,
        json.dumps({"hookSpecificOutput": {"permissionDecisionReason": "structured reason"}}),
        "",
        normalized_event={"agy_tool_name": "run_command", "session_id": "conv-exit2"},
        drain_deferred=False,
    )
    assert out == {"decision": "deny", "reason": "structured reason"}


def test_detect_tool_failure_ignores_error_substring_in_read_file(adapter):
    has_err, _ = adapter.detect_tool_failure(
        {
            "agy_tool_name": "read_file",
            "tool_result": {"is_error": False, "error": None, "output": "1: error: not a failure"},
        }
    )
    assert has_err is False


def test_queue_deferred_context_dedups_diagnostic_lines(adapter, tmp_path, monkeypatch):
    monkeypatch.setenv("AGY_DEFERRED_CONTEXT_DIR", str(tmp_path))
    adapter.queue_deferred_context("conv-dedup", "[diagnostic] Tool 'run_command' failed")
    adapter.queue_deferred_context("conv-dedup", "advisory note\n[diagnostic] Tool 'run_command' failed")
    drained = adapter.drain_deferred_context("conv-dedup")
    assert drained == ["[diagnostic] Tool 'run_command' failed", "advisory note"]


def test_missing_hook_skips_with_reinstall_advice_under_closed_policy(tmp_path):
    payload = {"conversationId": "c-missing", "toolCall": {"name": "run_command", "args": {"CommandLine": "ls"}}}
    env = {**os.environ, "VEXJOY_AGY_DEFERRED_DIR": str(tmp_path / "q")}
    p = subprocess.run(
        [sys.executable, str(ADAPTER_PATH), "--hook", str(tmp_path / "gone.py"), "--event", "PreToolUse",
         "--matcher", "run_command", "--failure-policy", "closed"],
        input=json.dumps(payload), text=True, capture_output=True, env=env, check=False,
    )  # fmt: skip
    assert p.returncode == 0
    assert json.loads(p.stdout) == {"decision": "allow"}
    assert "gone.py" in p.stderr and "install.sh" in p.stderr
    queued = "".join(f.read_text() for f in (tmp_path / "q").rglob("*.json"))
    assert "gone.py" in queued


def test_no_workspace_takes_cwd_from_leading_set_location(adapter, tmp_path):
    def norm(cmd, **extra):
        payload = {"conversationId": "c1", "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}, **extra}
        return adapter.normalize_agy_payload(payload, agy_event="PreToolUse")

    assert norm(f"Set-Location '{tmp_path}'; git push")["cwd"] == str(tmp_path)
    assert norm(f"Set-Location -Path {tmp_path}; git status")["cwd_source"] == "command"
    assert norm(f"cd {tmp_path} && git push")["cwd"] == str(tmp_path)
    assert "cwd" not in norm("git push")
    assert "cwd" not in norm(f"Set-Location {tmp_path / 'nope'}; git push")
    assert norm(f"cd {tmp_path}; x", workspacePaths=["/elsewhere"])["cwd"] == "/elsewhere"


# ---------------------------------------------------------------------------
# The deferred queue loses, repeats, and strands nothing, with or without its lock
# ---------------------------------------------------------------------------

_DRAIN_DRIVER = """
import importlib.util, json, sys, time
from pathlib import Path
spec = importlib.util.spec_from_file_location("agy_driver", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module._LOCK_WAIT_SECONDS = float(sys.argv[3])
batches, slowest = [], 0.0
while True:
    last = Path(sys.argv[2]).exists()
    started = time.monotonic()
    batches.append(module.drain_deferred_context("conv-parallel"))
    slowest = max(slowest, time.monotonic() - started)
    if last:
        break
print(json.dumps({"batches": batches, "slowest": slowest}))
"""

_LOCK_HOLDER = """
import importlib.util, os, sys, time
from pathlib import Path
spec = importlib.util.spec_from_file_location("agy_driver", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
fd = os.open(str(Path(sys.argv[2]) / module._QUEUE_LOCK_NAME), os.O_CREAT | os.O_RDWR, 0o600)
assert module._try_lock(fd)
print("held", flush=True)
time.sleep(120)
"""


@pytest.fixture
def queue_dir(tmp_path: Path, monkeypatch) -> Path:
    directory = tmp_path / "queue"
    directory.mkdir()
    monkeypatch.setenv("VEXJOY_AGY_DEFERRED_DIR", str(directory))
    return directory


@pytest.fixture
def held_lock(queue_dir: Path):
    """Another process holds the queue lock for the whole test."""
    holder = subprocess.Popen(
        [sys.executable, "-c", _LOCK_HOLDER, str(ADAPTER_PATH), str(queue_dir)], stdout=subprocess.PIPE, text=True
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "held"
        yield holder
    finally:
        holder.kill()
        holder.communicate()


def _race(tmp_path: Path, *, lock_wait: float, writers: int, per_writer: int, drainers: int) -> list[list[list[str]]]:
    """Run writers against drainers; return each drainer's batches."""
    done = tmp_path / "writers-done"
    write = _QUEUE_DRIVER.replace("for n in", f"module._LOCK_WAIT_SECONDS = {lock_wait}\nfor n in", 1)

    def start(code: str, *args: str) -> subprocess.Popen[str]:
        cmd = [sys.executable, "-c", code, str(ADAPTER_PATH), *args]
        return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    drain_procs = [start(_DRAIN_DRIVER, str(done), str(lock_wait)) for _ in range(drainers)]
    write_procs = [start(write, f"w{w}", str(per_writer)) for w in range(writers)]
    try:
        for proc in write_procs:
            _, err = proc.communicate(timeout=60)
            assert proc.returncode == 0 and not err, err
        done.touch()
        results = []
        for proc in drain_procs:
            out, err = proc.communicate(timeout=60)
            assert proc.returncode == 0 and not err, err
            results.append(json.loads(out))
    finally:
        for proc in [*write_procs, *drain_procs]:
            proc.kill()
            proc.wait()
    assert max(r["slowest"] for r in results) < 2
    return [r["batches"] for r in results]


def _assert_in_writer_order(messages: list[str]) -> None:
    by_writer: dict[str, list[int]] = {}
    for message in messages:
        writer, n = message.split("-")
        by_writer.setdefault(writer, []).append(int(n))
    assert all(numbers == sorted(numbers) for numbers in by_writer.values()), by_writer


@pytest.mark.parametrize("drainers", [1, 4])
def test_held_lock_with_concurrent_writers_and_drains_delivers_each_message_once(
    adapter, tmp_path: Path, queue_dir: Path, held_lock, drainers: int
):
    writers, per_writer = 6, 100
    results = _race(tmp_path, lock_wait=0.0, writers=writers, per_writer=per_writer, drainers=drainers)

    drained = [m for batches in results for batch in batches for m in batch]
    drained += adapter.drain_deferred_context("conv-parallel")  # what a losing drain left pending
    assert sorted(drained) == sorted(f"w{w}-{n}" for w in range(writers) for n in range(per_writer))
    for batches in results:
        for batch in batches:
            _assert_in_writer_order(batch)
    if drainers == 1:
        _assert_in_writer_order(drained)
    assert [p.name for p in queue_dir.iterdir()] == [adapter._QUEUE_LOCK_NAME]


def test_working_lock_with_concurrent_writers_and_drains_delivers_each_message_once(
    adapter, tmp_path: Path, queue_dir: Path
):
    results = _race(tmp_path, lock_wait=1.0, writers=4, per_writer=40, drainers=3)
    drained = [m for batches in results for batch in batches for m in batch]
    drained += adapter.drain_deferred_context("conv-parallel")
    assert sorted(drained) == sorted(f"w{w}-{n}" for w in range(4) for n in range(40))


def test_stuck_lock_holder_never_blocks_a_call_past_two_seconds(adapter, held_lock):
    import time

    started = time.monotonic()
    adapter.queue_deferred_context("conv-stuck", "advisory")
    queued = time.monotonic()
    assert adapter.drain_deferred_context("conv-stuck") == ["advisory"]
    drained = time.monotonic()
    assert queued - started < 2
    assert drained - queued < 2


def test_order_survives_a_clock_that_steps_back(adapter, queue_dir: Path, monkeypatch):
    clock = iter([5_000, 5_000, 4_000, 9_000])
    monkeypatch.setattr(adapter.time, "time_ns", lambda: next(clock))
    for n in range(4):
        adapter.queue_deferred_context("conv-clock", f"m{n}")
    assert adapter.drain_deferred_context("conv-clock") == ["m0", "m1", "m2", "m3"]


def test_listing_that_misses_an_older_file_does_not_reorder(adapter, queue_dir: Path, monkeypatch):
    for n in range(3):
        adapter.queue_deferred_context("conv-list", f"m{n}")
    real, calls = os.listdir, []

    def listdir(path):
        calls.append(path)
        names = sorted(real(path))
        return [n for n in names if n != oldest] if len(calls) == 2 else names

    oldest = min(p.name for p in queue_dir.glob("queued-*"))
    monkeypatch.setattr(adapter.os, "listdir", listdir)
    assert adapter.drain_deferred_context("conv-list") == ["m0", "m1", "m2"]


def test_drain_killed_before_its_delete_leaves_the_message_pending(adapter, queue_dir: Path, monkeypatch):
    adapter.queue_deferred_context("conv-kill", "survivor")
    (queue_dir / "deferred-conv-kill.json").write_text('["older"]', encoding="utf-8")

    class Killed(BaseException):
        pass

    def die(*_args):
        raise Killed

    for _ in range(2):
        with monkeypatch.context() as patch:
            patch.setattr(adapter.Path, "open", die)
            with pytest.raises(Killed):
                adapter.drain_deferred_context("conv-kill")
    assert adapter.drain_deferred_context("conv-kill") == ["older", "survivor"]


def test_duplicates_pending_across_files_appear_once(adapter, queue_dir: Path):
    diag = "[diagnostic] Tool 'run_command' failed"
    for text in ("note", f"first\n{diag}", "note", f"first\n{diag}", f"second\n{diag}", diag):
        adapter.queue_deferred_context("conv-dup", text)
    assert adapter.drain_deferred_context("conv-dup") == ["note", f"first\n{diag}", "second"]
    adapter.queue_deferred_context("conv-dup", "note")
    assert adapter.drain_deferred_context("conv-dup") == ["note"], "only pending messages suppress a repeat"


def test_queue_file_from_the_previous_version_is_delivered_first(adapter, queue_dir: Path):
    adapter.queue_deferred_context("conv-old", "new")
    adapter.queue_deferred_context("conv-old", "old one")
    (queue_dir / "deferred-conv-old.json").write_text('["old one", "caf\u00e9"]', encoding="utf-8")
    assert adapter.drain_deferred_context("conv-old") == ["old one", "caf\u00e9", "new"]
    assert adapter.drain_deferred_context("conv-old") == []


def test_similar_conversation_ids_stay_separate(adapter, queue_dir: Path):
    ids = ["a", "a.b", "a~b", "a_b", "a/b", "A", "x" * 90, "x" * 91, "\ud800"]
    for n, conversation_id in enumerate(ids):
        adapter.queue_deferred_context(conversation_id, f"for {n}")
    assert [adapter.drain_deferred_context(i) for i in ids] == [[f"for {n}"] for n in range(len(ids))]


@pytest.mark.parametrize("garbage", [b"{not json", b"\xff\xfe", b"", b'{"a": 1}'])
def test_one_corrupt_file_does_not_lose_the_others(adapter, queue_dir: Path, garbage: bytes):
    for n in range(3):
        adapter.queue_deferred_context("conv-bad", f"m{n}")
    sorted(queue_dir.glob("queued-*"))[1].write_bytes(garbage)
    (queue_dir / "deferred-conv-bad.json").write_bytes(garbage)
    assert adapter.drain_deferred_context("conv-bad") == ["m0", "m2"]
    assert list(queue_dir.glob("*.json")) == []


def test_empty_drain_and_leftover_temp_files(adapter, queue_dir: Path, monkeypatch):
    stale, fresh = queue_dir / ".deferred-dead.tmp", queue_dir / ".deferred-live.tmp"
    stale.touch()
    fresh.touch()
    os.utime(stale, (1, 1))
    assert adapter.drain_deferred_context("conv-empty") == []
    assert [p.name for p in queue_dir.iterdir()] == [fresh.name], "a live writer keeps its temp file"
    monkeypatch.setenv("VEXJOY_AGY_DEFERRED_DIR", str(queue_dir / "missing"))
    assert adapter.drain_deferred_context("conv-empty") == []


@posix_only
def test_queue_files_are_owner_only(adapter, queue_dir: Path):
    adapter.queue_deferred_context("conv-private", "private advisory")
    assert {p.stat().st_mode & 0o777 for p in queue_dir.iterdir()} == {0o600}


def test_a_missing_folder_holds_no_messages(adapter, tmp_path: Path):
    assert adapter._pending_files(tmp_path / "none", "queued-") == []


def test_a_message_that_cannot_be_queued_is_reported(adapter, queue_dir: Path, monkeypatch, capsys):
    def full(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(adapter, "_write_queue", full)
    adapter.queue_deferred_context("c", "text")
    assert "could not queue an advisory: disk full" in capsys.readouterr().err


def test_a_blocked_prompt_keeps_the_queued_messages(tmp_path: Path) -> None:
    hooks = {"say": "print('ADVISORY-1')", "block": "import sys; sys.exit(2)", "ok": ""}
    for name, text in hooks.items():
        (tmp_path / f"{name}.py").write_text(text, encoding="utf-8")
    env = {"VEXJOY_AGY_DEFERRED_DIR": str(tmp_path / "q")}

    def call(name: str, event: str, drain: bool = True) -> str:
        payload = {"conversationId": "c1"}
        return _run_cli(tmp_path / f"{name}.py", event, "open", payload, drain_deferred=drain, extra_env=env).stdout

    call("say", "PostToolUse", False)
    assert "ADVISORY-1" not in call("block", "PreInvocation")
    assert "ADVISORY-1" in call("ok", "PreInvocation")
    assert "ADVISORY-1" not in call("ok", "PreInvocation")


@pytest.mark.skipif(os.name == "nt", reason="Windows deletes one file only once")
def test_two_renames_of_one_file_deliver_it_once(adapter, tmp_path: Path, monkeypatch, capsys):
    """macOS can let both renames succeed. A hard link gives the same two names on every system."""
    monkeypatch.setattr(adapter.os, "rename", os.link)
    source = tmp_path / "queued.json"
    source.write_text('["hello"]', encoding="utf-8")
    first, second = tmp_path / "first.json", tmp_path / "second.json"
    with source.open("rb") as other:
        assert adapter._try_lock(other.fileno())
        assert adapter._take_file(source, first) == [], "another drain is reading it"
    first.unlink()  # The name stays for the next drain, in case the other one dies.
    assert adapter._take_file(source, first) == ["hello"]
    assert adapter._take_file(source, second) == []
    assert not first.exists() and not second.exists()
    assert capsys.readouterr().err == ""


def test_without_file_locks_the_delete_decides(adapter, tmp_path: Path, monkeypatch):
    def unsupported(_fd):
        raise OSError("no locks here")

    monkeypatch.setattr(adapter, "_try_lock", unsupported)
    source, claimed = tmp_path / "queued.json", tmp_path / "claimed.json"
    source.write_text('["hello"]', encoding="utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(adapter.Path, "unlink", unsupported)
        assert adapter._take_file(source, claimed) == [], "another drain deleted it first"
    assert claimed.read_text(encoding="utf-8") == '["hello"]'
    assert adapter._take_file(claimed, source) == ["hello"]
    assert not source.exists()


@pytest.mark.skipif(os.name == "nt", reason="Windows has no lock on the file itself")
def test_with_file_locks_a_failed_delete_loses_nothing(adapter, tmp_path: Path, monkeypatch):
    def gone(_path):
        raise FileNotFoundError

    source, claimed = tmp_path / "queued.json", tmp_path / "claimed.json"
    source.write_text('["hello"]', encoding="utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(adapter.Path, "unlink", gone)
        assert adapter._take_file(source, claimed) == ["hello"], "another drain renamed the claim"
    assert adapter._take_file(claimed, source) == []
    assert list(tmp_path.iterdir()) == [], "the empty file goes with the next drain"
