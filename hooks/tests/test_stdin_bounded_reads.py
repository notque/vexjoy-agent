"""B-17: hooks and adapters must not wait forever on a stdin that never closes.

Each case starts the script, writes part of a payload and keeps the pipe open,
the shape of a harness that crashed or wedged mid-write. Before the fix these
scripts blocked in ``sys.stdin.read()`` until the harness killed them; now
each gives up after its bound and exits 0 with its usual fail-safe output.
Normal input (written, then closed) keeps today's behavior; the existing
suites for each script cover that path.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parent.parent

# The hooks read with timeout=2; this is the most a passing case may take.
_MAX_SECONDS = 10.0

# On POSIX the hooks bound stdin with SIGALRM (setitimer, or alarm in the
# worktree guard's fallback). The driver below runs a hook unchanged as
# __main__, but shortens each real-time timer by _TIMER_SCALE and logs the
# seconds the hook asked for, so a case proves the hook's own bound fired
# without waiting the full 2 s. Windows has no setitimer: the driver passes
# through and the case waits the real bound.
_TIMER_SCALE = 0.1
_SCALED = hasattr(signal, "setitimer")
_TIMER_DRIVER = """\
import os, runpy, signal, sys

SCALE = float(os.environ["STDIN_TEST_TIMER_SCALE"])
if hasattr(signal, "setitimer"):
    _setitimer = signal.setitimer

    def _scaled(seconds):
        sys.stderr.write("[test-timer] requested=%g\\n" % seconds)
        return seconds * SCALE

    def setitimer(which, seconds, interval=0.0):
        if which == signal.ITIMER_REAL and seconds > 0:
            seconds = _scaled(seconds)
        return _setitimer(which, seconds, interval)

    def alarm(seconds):
        _setitimer(signal.ITIMER_REAL, _scaled(seconds) if seconds > 0 else 0)
        return 0

    signal.setitimer = setitimer
    signal.alarm = alarm

hook = sys.argv[1]
sys.argv = sys.argv[1:]
sys.path[0] = os.path.dirname(os.path.abspath(hook))
runpy.run_path(hook, run_name="__main__")
"""


def _timed_argv(tmp_path: Path, hook: Path) -> list[str]:
    """argv that runs *hook* through the timer driver."""
    driver = tmp_path / "timer_driver.py"
    driver.write_text(_TIMER_DRIVER, encoding="utf-8")
    return [sys.executable, str(driver), str(hook)]


def _assert_bound(stderr: str, elapsed: float, requested: int) -> None:
    """The hook waited on its own *requested*-second stdin bound before giving up."""
    if _SCALED:
        assert f"[test-timer] requested={requested}" in stderr
        assert elapsed >= requested * _TIMER_SCALE * 0.9
    else:
        assert elapsed >= requested / 2


def _env(home: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update(
        {
            "HOME": str(home),
            "USERPROFILE": str(home),
            "CLAUDE_HOOK_ERRORS_PATH": str(home / "hook-errors.jsonl"),
            "STDIN_TEST_TIMER_SCALE": str(_TIMER_SCALE),
        }
    )
    return env


def _run_with_open_stdin(argv: list[str], *, cwd: Path, env: dict[str, str]) -> tuple[int, str, str, float]:
    """Start argv, send a partial payload, never close stdin; return rc, stdout, stderr, seconds."""
    proc = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=cwd,
        env=env,
    )
    started = time.monotonic()
    try:
        proc.stdin.write('{"hook_event_name": "PreToolUse", "tool_name": ')
        proc.stdin.flush()
        try:
            returncode = proc.wait(timeout=_MAX_SECONDS)
        except subprocess.TimeoutExpired:
            pytest.fail(f"{Path(argv[1]).name} still waiting on stdin after {_MAX_SECONDS:g}s")
        elapsed = time.monotonic() - started
        proc.stdin.close()
        return returncode, proc.stdout.read(), proc.stderr.read(), elapsed
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                stream.close()
            except (OSError, ValueError):
                pass


@pytest.mark.parametrize(
    "hook",
    [
        "pretool-dispatch-spec-gate.py",
        "pending-advisory-injector-userprompt.py",
        "pretool-branch-safety.py",
    ],
)
def test_hook_gives_up_on_a_stdin_that_never_closes(tmp_path: Path, hook: str) -> None:
    rc, stdout, stderr, elapsed = _run_with_open_stdin(
        _timed_argv(tmp_path, HOOKS / hook), cwd=tmp_path, env=_env(tmp_path)
    )
    assert rc == 0, stderr
    _assert_bound(stderr, elapsed, 2)  # the bound is the shared read_stdin(timeout=2)
    assert "stdin read timed out" in stderr
    if stdout.strip():
        # Silent or an empty, valid result: a half-read event never reaches the checks.
        assert "permissionDecision" not in json.loads(stdout).get("hookSpecificOutput", {})


def test_worktree_edit_guard_fallback_reader_is_bounded_too(tmp_path: Path) -> None:
    """With hooks/lib missing, the guard's own fallback reader used to block forever."""
    install = tmp_path / "install"
    install.mkdir()
    shutil.copy(HOOKS / "pretool-worktree-edit-guard.py", install / "pretool-worktree-edit-guard.py")

    rc, stdout, stderr, elapsed = _run_with_open_stdin(
        _timed_argv(tmp_path, install / "pretool-worktree-edit-guard.py"), cwd=tmp_path, env=_env(tmp_path)
    )

    assert rc == 0, stderr
    assert stdout == "", "a timed-out read is a malformed payload: fail open, as with hooks/lib present"
    _assert_bound(stderr, elapsed, 2)


def _child_hook(tmp_path: Path) -> Path:
    hook = tmp_path / "child-hook.py"
    hook.write_text("import sys\nsys.stdin.read()\n", encoding="utf-8")
    return hook


@pytest.mark.parametrize(
    ("policy", "expected"),
    [
        ("closed", {"permissionDecision": "deny"}),
        ("open", None),
    ],
)
def test_codex_adapter_applies_its_failure_policy_when_stdin_never_closes(
    tmp_path: Path, policy: str, expected: dict | None
) -> None:
    argv = [
        sys.executable,
        str(HOOKS / "codex-hook-adapter.py"),
        "--hook",
        str(_child_hook(tmp_path)),
        "--event",
        "PreToolUse",
        "--matcher",
        "Bash",
        "--mode",
        "native",
        "--failure-policy",
        policy,
        "--timeout",
        "0.2",
    ]
    rc, stdout, stderr, elapsed = _run_with_open_stdin(argv, cwd=tmp_path, env=_env(tmp_path))

    assert rc == 0, stderr
    assert elapsed >= 0.18
    output = json.loads(stdout)
    if expected is None:
        assert "stdin was not closed within 0.2s" in output["systemMessage"]
    else:
        specific = output["hookSpecificOutput"]
        assert specific["permissionDecision"] == expected["permissionDecision"]
        assert "stdin was not closed within 0.2s" in specific["permissionDecisionReason"]


@pytest.mark.parametrize(
    ("policy", "expected"),
    [
        ("closed", {"decision": "deny"}),
        ("open", {"decision": "allow"}),
    ],
)
def test_agy_adapter_applies_its_failure_policy_when_stdin_never_closes(
    tmp_path: Path, policy: str, expected: dict
) -> None:
    argv = [
        sys.executable,
        str(HOOKS / "agy-hook-adapter.py"),
        "--hook",
        str(_child_hook(tmp_path)),
        "--event",
        "PreToolUse",
        "--failure-policy",
        policy,
        "--timeout",
        "0.2",
    ]
    env = _env(tmp_path)
    env["VEXJOY_AGY_DEFERRED_DIR"] = str(tmp_path / "deferred")
    rc, stdout, stderr, elapsed = _run_with_open_stdin(argv, cwd=tmp_path, env=env)

    assert rc == 0, stderr
    assert elapsed >= 0.18
    output = json.loads(stdout)
    assert output["decision"] == expected["decision"]
    if policy == "closed":
        assert "stdin was not closed within 0.2s" in output["reason"]


def test_agy_adapter_still_treats_empty_closed_stdin_as_an_empty_event(tmp_path: Path) -> None:
    """Unchanged: an empty, closed stdin runs the hook with {} instead of failing."""
    hook = tmp_path / "echo-hook.py"
    hook.write_text(
        "import json, sys\n"
        "event = json.loads(sys.stdin.read())\n"
        "print(json.dumps({'hookSpecificOutput': {'hookEventName': 'SessionStart',"
        " 'additionalContext': 'ran with ' + str(sorted(event))}}))\n",
        encoding="utf-8",
    )
    env = _env(tmp_path)
    env["VEXJOY_AGY_DEFERRED_DIR"] = str(tmp_path / "deferred")
    result = subprocess.run(
        [sys.executable, str(HOOKS / "agy-hook-adapter.py"), "--hook", str(hook), "--event", "SessionStart"],
        input="",
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env=env,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    steps = json.loads(result.stdout)["injectSteps"]
    assert "ran with" in steps[0]["systemMessage"]["systemMessage"]


def test_stdin_timeout_supports_float_timeout_and_optional_none(tmp_path: Path) -> None:
    """read_stdin_optional supports sub-second float timeouts and returns None on hang."""
    driver = tmp_path / "float_stdin_driver.py"
    driver.write_text(
        f"import json, sys\nsys.path.insert(0, {str(HOOKS / 'lib')!r})\n"
        "from stdin_timeout import read_stdin_optional\n"
        "res = read_stdin_optional(timeout=0.2)\n"
        "print(json.dumps({'result': res}))\n",
        encoding="utf-8",
    )
    rc, stdout, stderr, elapsed = _run_with_open_stdin([sys.executable, str(driver)], cwd=tmp_path, env=_env(tmp_path))
    assert rc == 0, stderr
    assert elapsed < 3.0
    assert json.loads(stdout) == {"result": None}


def test_stdin_timeout_enforces_max_bytes_cap(tmp_path: Path) -> None:
    """read_stdin / read_stdin_optional cap memory at max_bytes including multi-byte UTF-8."""
    driver = tmp_path / "max_bytes_driver.py"
    driver.write_text(
        f"import json, sys\nsys.path.insert(0, {str(HOOKS / 'lib')!r})\n"
        "if hasattr(sys.stdin, 'reconfigure'):\n"
        "    sys.stdin.reconfigure(encoding='utf-8')\n"
        "from stdin_timeout import read_stdin\n"
        "data = read_stdin(timeout=2.0, max_bytes=16)\n"
        "print(json.dumps({'len_bytes': len(data.encode('utf-8')), 'data': data}))\n",
        encoding="utf-8",
    )
    env = _env(tmp_path)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    res = subprocess.run(
        [sys.executable, str(driver)],
        input="🚀" * 20,  # 80 UTF-8 bytes
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=tmp_path,
        env=env,
        timeout=15,
    )
    assert res.returncode == 0, res.stderr
    report = json.loads(res.stdout)
    assert report["len_bytes"] <= 16
    assert report["data"] == "🚀" * 4


def test_stdin_timeout_handles_mocked_stdin_read_and_multichunk_streams(monkeypatch: pytest.MonkeyPatch) -> None:
    """Short reads stop at EOF instead of looping on mocked sys.stdin.read, while multi-chunk streams cap cleanly."""
    import io
    from unittest.mock import patch

    sys.path.insert(0, str(HOOKS / "lib"))
    import stdin_timeout

    payload = '{"tool_name": "Edit"}'
    with patch("sys.stdin.read", return_value=payload) as mock_read:
        assert stdin_timeout.read_stdin(timeout=2.0) == payload
        assert mock_read.call_count == 1

    # Multi-chunk stream (> 64 KiB) still reads across chunks up to max_bytes.
    big_stream = io.StringIO("a" * 150_000)
    monkeypatch.setattr(sys, "stdin", big_stream)
    capped = stdin_timeout.read_stdin(timeout=2.0, max_bytes=100_000)
    assert len(capped) == 100_000
    assert capped == "a" * 100_000
