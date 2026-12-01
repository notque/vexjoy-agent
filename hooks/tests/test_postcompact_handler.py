"""Tests for hooks/postcompact-handler.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

HOOK_PATH = Path(__file__).resolve().parents[1] / "postcompact-handler.py"


def _run_hook(cwd: Path, env_overrides: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in ("POSTCOMPACT_HANDLER_BYPASS", "CLAUDE_HOOKS_DEBUG")}
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run(
        [sys.executable, str(HOOK_PATH)],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def test_injects_plan_preview_and_adr_session(tmp_path: Path) -> None:
    """Re-injects first 20 lines of task_plan.md and active ADR path from .adr-session.json."""
    plan_lines = [f"Line {i}" for i in range(1, 26)]
    (tmp_path / "task_plan.md").write_text("\n".join(plan_lines) + "\n", encoding="utf-8")
    (tmp_path / ".adr-session.json").write_text(
        json.dumps({"adr_path": "adr/ADR-300-postcompact.md"}),
        encoding="utf-8",
    )

    res = _run_hook(tmp_path)
    assert res.returncode == 0
    assert "[post-compact] Active plan reminder:" in res.stdout
    assert "Line 1" in res.stdout
    assert "Line 20" in res.stdout
    assert "Line 21" not in res.stdout
    assert "[post-compact] Active ADR session: adr/ADR-300-postcompact.md" in res.stdout


def test_silent_when_no_plan_or_adr_session(tmp_path: Path) -> None:
    """When neither task_plan.md nor .adr-session.json exists, exit 0 silently."""
    res = _run_hook(tmp_path)
    assert res.returncode == 0
    assert res.stdout == ""


def test_fail_open_on_malformed_adr_session(tmp_path: Path) -> None:
    """Malformed JSON or non-dict JSON in .adr-session.json exits 0 without crashing."""
    (tmp_path / ".adr-session.json").write_text("{broken json", encoding="utf-8")
    res_bad_json = _run_hook(tmp_path)
    assert res_bad_json.returncode == 0
    assert res_bad_json.stdout == ""

    (tmp_path / ".adr-session.json").write_text("[]", encoding="utf-8")
    res_non_dict = _run_hook(tmp_path)
    assert res_non_dict.returncode == 0
    assert res_non_dict.stdout == ""


def test_bypass_env_exits_zero_silently(tmp_path: Path) -> None:
    """POSTCOMPACT_HANDLER_BYPASS=1 suppresses output and exits 0 silently."""
    (tmp_path / "task_plan.md").write_text("# Plan\nStep 1\n", encoding="utf-8")
    (tmp_path / ".adr-session.json").write_text(json.dumps({"adr_path": "adr/x.md"}), encoding="utf-8")

    res = _run_hook(tmp_path, env_overrides={"POSTCOMPACT_HANDLER_BYPASS": "1"})
    assert res.returncode == 0
    assert res.stdout == ""
    assert res.stderr == ""
