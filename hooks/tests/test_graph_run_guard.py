#!/usr/bin/env python3
"""Tests for hooks/graph-run-guard.py: wake once for this session's unfinished run, never block."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "graph-run-guard.py"


def _run(event: dict, cwd: Path, **env: str) -> subprocess.CompletedProcess:
    clean = {k: v for k, v in os.environ.items() if k not in {"CLAUDE_PROJECT_DIR", "GRAPH_RUN_GUARD_BYPASS"}}
    payload = json.dumps({"session_id": "s1", "cwd": str(cwd), **event})
    return subprocess.run(
        [sys.executable, str(HOOK)], input=payload, capture_output=True, text=True, env={**clean, **env}, timeout=30
    )


def _state(root: Path, name: str = "r1", **fields: object) -> Path:
    path = root / ".graph" / name / "state.json"
    path.parent.mkdir(parents=True)
    state = {
        "session_id": "s1",
        "status": "running",
        "nodes": {"execute": {"kind": "loop", "status": "done"}, "verify": {"kind": "verify", "status": "pending"}},
        "rejected": [{"approach": "polyfill", "why": "no new dependencies"}],
        **fields,
    }
    path.write_text(json.dumps(state), encoding="utf-8")
    return path


STOP = {"hook_event_name": "Stop"}
COMPACT = {"hook_event_name": "SessionStart", "source": "compact"}


def test_open_run_wakes_once(tmp_path: Path) -> None:
    path = _state(tmp_path)
    (tmp_path / "src").mkdir()
    first = _run(STOP, tmp_path / "src")
    assert first.returncode == 2
    assert str(path) in first.stderr
    assert "verify=pending" in first.stderr
    assert _run(STOP, tmp_path).returncode == 0


def test_a_run_that_later_ends_blocked_wakes_again(tmp_path: Path) -> None:
    path = _state(tmp_path)
    _run(STOP, tmp_path)
    state = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**state, "status": "blocked"}), encoding="utf-8")
    assert "never passed" in _run(STOP, tmp_path).stderr


@pytest.mark.parametrize("fields", [{"status": "done"}, {"status": "closed"}, {"session_id": "s2"}, {"session_id": ""}])
def test_finished_and_foreign_runs_stay_silent(tmp_path: Path, fields: dict) -> None:
    _state(tmp_path, **fields)
    result = _run(STOP, tmp_path)
    assert (result.returncode, result.stderr) == (0, "")


def test_active_stop_hook_bypass_and_bad_state_stay_silent(tmp_path: Path) -> None:
    _state(tmp_path)
    bad = tmp_path / ".graph" / "r2" / "state.json"
    bad.parent.mkdir()
    bad.write_text("{", encoding="utf-8")
    assert _run({**STOP, "stop_hook_active": True}, tmp_path).returncode == 0
    assert _run(STOP, tmp_path, GRAPH_RUN_GUARD_BYPASS="1").returncode == 0
    assert _run(STOP, tmp_path).returncode == 2


def test_compaction_restores_the_run_and_refused_ideas(tmp_path: Path) -> None:
    path = _state(tmp_path)
    context = json.loads(_run(COMPACT, tmp_path).stdout)["hookSpecificOutput"]["additionalContext"]
    assert str(path) in context
    assert "polyfill: no new dependencies" in context
    assert _run({**COMPACT, "source": "startup"}, tmp_path).stdout.strip() in ("", "{}")


def test_compaction_without_an_open_run_adds_nothing(tmp_path: Path) -> None:
    _state(tmp_path, status="done")
    result = _run(COMPACT, tmp_path)
    assert (result.returncode, result.stdout.strip(), result.stderr) == (0, "", "")


def test_event_without_a_session_matches_no_run(tmp_path: Path) -> None:
    _state(tmp_path, session_id=None)
    result = _run({**STOP, "session_id": None}, tmp_path)
    assert (result.returncode, result.stderr) == (0, "")
