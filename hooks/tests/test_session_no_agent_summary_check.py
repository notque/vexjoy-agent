"""Tests for hooks/session-no-agent-summary-check.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

HOOK_PATH = Path(__file__).resolve().parents[1] / "session-no-agent-summary-check.py"


def _run_hook(env_overrides: dict[str, str], stdin_text: str = "") -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "SESSION_NO_AGENT_SUMMARY_CHECK_BYPASS"}
    env.update(env_overrides)
    return subprocess.run(
        [sys.executable, str(HOOK_PATH)],
        input=stdin_text,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def test_warns_when_pid_marker_missing(tmp_path: Path) -> None:
    """When preload PID marker does not exist, emit a systemMessage JSON warning."""
    res = _run_hook({"CC_AGENT_SUMMARY_STATE": str(tmp_path), "CLAUDE_PID": "42424"})
    assert res.returncode == 0
    payload = json.loads(res.stdout)
    assert "systemMessage" in payload
    assert "NOT loaded in this session" in payload["systemMessage"]


def test_warns_when_static_verdict_failed(tmp_path: Path) -> None:
    """When PID marker exists and matching verdict file reports static FAIL, warn with exe path."""
    exe_path = "/usr/local/bin/claude-code"
    pids_dir = tmp_path / "pids"
    pids_dir.mkdir(parents=True)
    (pids_dir / "55555").write_text(f"{exe_path}\n", encoding="utf-8")
    (tmp_path / "build-check.txt").write_text(f"static FAIL anchor missing exe={exe_path}\nextra\n", encoding="utf-8")

    res = _run_hook({"CC_AGENT_SUMMARY_STATE": str(tmp_path), "CLAUDE_PID": "55555"})
    assert res.returncode == 0
    payload = json.loads(res.stdout)
    assert "systemMessage" in payload
    assert "no longer contains the code it blocks" in payload["systemMessage"]
    assert exe_path in payload["systemMessage"]


def test_silent_when_preload_loaded_and_static_pass(tmp_path: Path) -> None:
    """When PID marker exists and static verdict passed, exit 0 silently."""
    exe_path = "/usr/local/bin/claude-code"
    pids_dir = tmp_path / "pids"
    pids_dir.mkdir(parents=True)
    (pids_dir / "77777").write_text(f"{exe_path}\n", encoding="utf-8")
    (tmp_path / "build-check.txt").write_text(f"static PASS exe={exe_path}\n", encoding="utf-8")

    res = _run_hook({"CC_AGENT_SUMMARY_STATE": str(tmp_path), "CLAUDE_PID": "77777"})
    assert res.returncode == 0
    assert res.stdout.strip() == ""


def test_fail_open_on_unreadable_marker_or_txt_entry(tmp_path: Path) -> None:
    """Unreadable marker (e.g. directory) or unreadable .txt entry exits 0 without crashing."""
    pids_dir = tmp_path / "pids"
    (pids_dir / "88888").mkdir(parents=True)

    res = _run_hook({"CC_AGENT_SUMMARY_STATE": str(tmp_path), "CLAUDE_PID": "88888"})
    assert res.returncode == 0
    assert res.stdout.strip() == ""

    # Valid marker, but a directory named *.txt in state dir triggers OSError on read_text().
    (pids_dir / "88889").write_text("/bin/claude\n", encoding="utf-8")
    (tmp_path / "broken.txt").mkdir()

    res2 = _run_hook({"CC_AGENT_SUMMARY_STATE": str(tmp_path), "CLAUDE_PID": "88889"})
    assert res2.returncode == 0
    assert res2.stdout.strip() == ""


def test_bypass_env_exits_zero_without_stdout(tmp_path: Path) -> None:
    """Setting SESSION_NO_AGENT_SUMMARY_CHECK_BYPASS=1 suppresses systemMessage and exits 0."""
    res = _run_hook(
        {
            "CC_AGENT_SUMMARY_STATE": str(tmp_path),
            "CLAUDE_PID": "99999",
            "SESSION_NO_AGENT_SUMMARY_CHECK_BYPASS": "1",
        }
    )
    assert res.returncode == 0
    assert res.stdout.strip() == ""
