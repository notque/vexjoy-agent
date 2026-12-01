"""Tests for hooks/precompact-archive.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

HOOK_PATH = Path(__file__).resolve().parents[1] / "precompact-archive.py"


def _run_hook(stdin_text: str, env_overrides: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("PRECOMPACT_ARCHIVE_BYPASS", "CLAUDE_HOOKS_DEBUG", "CLAUDE_PROJECT_DIR")
    }
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run(
        [sys.executable, str(HOOK_PATH)],
        input=stdin_text,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def test_injects_adr_anchor_on_precompact_event(tmp_path: Path) -> None:
    """PreCompact event with valid .adr-session.json prints full ADR recovery anchor."""
    session = {
        "adr_path": "adr/ADR-250-sample.md",
        "adr_hash": "deadbeef1234",
        "domain": "routing",
        "registered_at": "2026-12-01T00:00:00Z",
    }
    (tmp_path / ".adr-session.json").write_text(json.dumps(session), encoding="utf-8")

    event = {"hook_event_name": "PreCompact", "cwd": str(tmp_path)}
    res = _run_hook(json.dumps(event))

    assert res.returncode == 0
    assert "ACTIVE PIPELINE SESSION — ADR ANCHOR" in res.stdout
    assert "adr/ADR-250-sample.md" in res.stdout
    assert "deadbeef1234" in res.stdout
    assert "routing" in res.stdout
    assert "RECOVERY AFTER COMPACTION:" in res.stdout


def test_silent_when_no_session_file_or_non_precompact_event(tmp_path: Path) -> None:
    """Missing .adr-session.json, empty adr_path, and non-PreCompact events exit 0 silently."""
    res_no_file = _run_hook(json.dumps({"hook_event_name": "PreCompact", "cwd": str(tmp_path)}))
    assert res_no_file.returncode == 0
    assert res_no_file.stdout == ""

    (tmp_path / ".adr-session.json").write_text(json.dumps({"adr_path": ""}), encoding="utf-8")
    res_empty_adr = _run_hook(json.dumps({"hook_event_name": "PreCompact", "cwd": str(tmp_path)}))
    assert res_empty_adr.returncode == 0
    assert res_empty_adr.stdout == ""

    (tmp_path / ".adr-session.json").write_text(json.dumps({"adr_path": "adr/x.md"}), encoding="utf-8")
    res_other_event = _run_hook(json.dumps({"hook_event_name": "SessionStart", "cwd": str(tmp_path)}))
    assert res_other_event.returncode == 0
    assert res_other_event.stdout == ""


def test_fail_open_on_malformed_stdin_or_corrupt_session_file(tmp_path: Path) -> None:
    """Empty stdin, invalid JSON stdin, and corrupt .adr-session.json all fail open with exit 0."""
    res_empty = _run_hook("")
    assert res_empty.returncode == 0
    assert res_empty.stdout == ""

    res_bad_stdin = _run_hook("{invalid json")
    assert res_bad_stdin.returncode == 0
    assert res_bad_stdin.stdout == ""

    (tmp_path / ".adr-session.json").write_text("{corrupt", encoding="utf-8")
    res_bad_file = _run_hook(json.dumps({"hook_event_name": "PreCompact", "cwd": str(tmp_path)}))
    assert res_bad_file.returncode == 0
    assert res_bad_file.stdout == ""


def test_bypass_env_exits_zero_silently(tmp_path: Path) -> None:
    """PRECOMPACT_ARCHIVE_BYPASS=1 suppresses output and exits 0 silently."""
    (tmp_path / ".adr-session.json").write_text(json.dumps({"adr_path": "adr/x.md"}), encoding="utf-8")
    event = {"hook_event_name": "PreCompact", "cwd": str(tmp_path)}

    res = _run_hook(json.dumps(event), env_overrides={"PRECOMPACT_ARCHIVE_BYPASS": "1"})
    assert res.returncode == 0
    assert res.stdout == ""
    assert res.stderr == ""
