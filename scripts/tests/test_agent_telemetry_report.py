"""Tests for scripts/agent-telemetry-report.py."""

from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

_SCRIPT_PATH = Path(__file__).resolve().parents[1] / "agent-telemetry-report.py"


def _load_module() -> Any:
    spec = importlib.util.spec_from_file_location("agent_telemetry_report", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_codex_state_db(codex_dir: Path, threads: list[tuple[str, int, int, str, str, int]]) -> Path:
    codex_dir.mkdir(parents=True, exist_ok=True)
    db = codex_dir / "state_5.sqlite"
    con = sqlite3.connect(str(db))
    con.execute(
        """
        CREATE TABLE threads (
            id TEXT PRIMARY KEY,
            created_at INTEGER,
            updated_at INTEGER,
            source TEXT,
            model_provider TEXT,
            tokens_used INTEGER
        )
        """
    )
    con.executemany(
        "INSERT INTO threads(id, created_at, updated_at, source, model_provider, tokens_used) VALUES (?, ?, ?, ?, ?, ?)",
        threads,
    )
    con.commit()
    con.close()
    return db


def test_codex_expanding_days_window_includes_older_threads(tmp_path: Path) -> None:
    """Running --days 7 then --days 40 against unchanged state_5.sqlite must show days 8-40 threads."""
    mod = _load_module()
    now_epoch = int(time.time())
    two_days_ago = now_epoch - 2 * 86400
    twenty_days_ago = now_epoch - 20 * 86400

    codex_dir = tmp_path / ".codex"
    _make_codex_state_db(
        codex_dir,
        [
            ("t-recent", two_days_ago, two_days_ago, "cli", "openai", 10_000),
            ("t-older", twenty_days_ago, twenty_days_ago, "subagent", "openai", 50_000),
        ],
    )
    warehouse_db = tmp_path / "telemetry.db"
    learning_dir = tmp_path / "learning"

    report_7d = mod.build_report(
        warehouse_db,
        days=7,
        providers=("codex",),
        codex_dir=codex_dir,
        learning_dir=learning_dir,
    )
    assert report_7d["files_ingested_this_run"]["codex"] == 1
    assert len(report_7d["scorecard"]) == 1
    assert report_7d["scorecard"][0]["turns"] == 1
    assert report_7d["scorecard"][0]["in_tok"] == 10_000
    assert report_7d["scorecard"][0]["subagent_turns"] == 0

    # Expand lookback without modifying state_5.sqlite (mtime/size unchanged).
    report_40d = mod.build_report(
        warehouse_db,
        days=40,
        providers=("codex",),
        codex_dir=codex_dir,
        learning_dir=learning_dir,
    )
    assert report_40d["files_ingested_this_run"]["codex"] == 0
    assert len(report_40d["scorecard"]) == 1
    assert report_40d["scorecard"][0]["turns"] == 2
    assert report_40d["scorecard"][0]["in_tok"] == 60_000
    assert report_40d["scorecard"][0]["subagent_turns"] == 1


def test_codex_sqlite_error_closes_connection_cleanly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A sqlite3.Error while querying state_5.sqlite must close the connection and fail gracefully."""
    mod = _load_module()
    codex_dir = tmp_path / ".codex"
    codex_dir.mkdir(parents=True)
    # Create an empty sqlite DB without the `threads` table so SELECT raises OperationalError.
    bad_db = codex_dir / "state_5.sqlite"
    sqlite3.connect(str(bad_db)).close()

    closed = {"count": 0}
    real_connect = sqlite3.connect

    class TrackingConnection:
        def __init__(self, inner: sqlite3.Connection) -> None:
            self._inner = inner

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

        def __setattr__(self, name: str, value: Any) -> None:
            if name == "_inner":
                super().__setattr__(name, value)
            else:
                setattr(self._inner, name, value)

        def close(self) -> None:
            closed["count"] += 1
            self._inner.close()

    def wrapped_connect(*args: Any, **kwargs: Any) -> Any:
        conn = real_connect(*args, **kwargs)
        if kwargs.get("uri"):
            return TrackingConnection(conn)
        return conn

    monkeypatch.setattr(mod.sqlite3, "connect", wrapped_connect)

    warehouse_db = tmp_path / "telemetry.db"
    report = mod.build_report(
        warehouse_db,
        days=7,
        providers=("codex",),
        codex_dir=codex_dir,
        learning_dir=tmp_path / "learning",
    )
    assert report["scorecard"] == []
    assert report["files_ingested_this_run"]["codex"] == 0
    assert closed["count"] == 1


def test_antigravity_non_dict_json_lines_do_not_crash(tmp_path: Path) -> None:
    """Non-dict JSON lines ([], 'str', 123, null) in Antigravity transcripts are skipped safely."""
    mod = _load_module()
    ag_brain = tmp_path / "brain"
    tr = ag_brain / "conv-abc" / ".system_generated" / "logs" / "transcript.jsonl"
    tr.parent.mkdir(parents=True)

    now_iso = datetime.now(timezone.utc).isoformat()
    valid_row = {
        "model": "gemini-4-argon",
        "input_tokens": 1200,
        "output_tokens": 300,
        "cache_read_tokens": 400,
        "created_at": now_iso,
        "step_index": 7,
    }
    tr.write_text(
        "\n".join(
            [
                "[]",
                '"just a string"',
                "123",
                "null",
                "{broken json",
                json.dumps(valid_row),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    warehouse_db = tmp_path / "telemetry.db"
    report = mod.build_report(
        warehouse_db,
        days=7,
        providers=("antigravity",),
        ag_brain=ag_brain,
        learning_dir=tmp_path / "learning",
    )
    assert report["files_ingested_this_run"]["antigravity"] == 1
    assert len(report["scorecard"]) == 1
    row = report["scorecard"][0]
    assert row["provider"] == "antigravity"
    assert row["model"] == "gemini-4-argon"
    assert row["turns"] == 1
    assert row["in_tok"] == 1200
    assert row["out_tok"] == 300
    assert row["cr_tok"] == 400


def test_empty_and_missing_provider_dirs_return_empty_report(tmp_path: Path) -> None:
    """Missing provider directories and empty DBs produce a clean empty report."""
    mod = _load_module()
    warehouse_db = tmp_path / "warehouse" / "empty.db"
    report = mod.build_report(
        warehouse_db,
        days=7,
        providers=("claude", "codex", "antigravity"),
        claude_projects=tmp_path / "no-claude",
        codex_dir=tmp_path / "no-codex",
        ag_brain=tmp_path / "no-ag",
        learning_dir=tmp_path / "no-learning",
    )
    assert report["window_days"] == 7
    assert report["scorecard"] == []
    assert report["effort_breakdown"] == []
    assert report["effort_runaways"] == []
    assert report["structural_signals"] == {}
    assert report["hook_health"] == {"governance_blocks": {}, "hook_crashes": {}}
    assert report["files_ingested_this_run"] == {"claude": 0, "codex": 0, "antigravity": 0}


def test_cli_json_and_markdown_formatting(tmp_path: Path) -> None:
    """CLI --json emits parseable JSON and default/--md emits markdown scorecard."""
    fake_home = tmp_path / "home"
    codex_dir = fake_home / ".codex"
    recent_ts = int((datetime.now(timezone.utc) - timedelta(hours=3)).timestamp())
    _make_codex_state_db(
        codex_dir,
        [("t-cli-1", recent_ts, recent_ts, "cli", "openai", 25_000)],
    )
    warehouse_db = tmp_path / "cli_telemetry.db"
    env = {
        **os.environ,
        "HOME": str(fake_home),
        "CLAUDE_LEARNING_DIR": str(tmp_path / "learning"),
    }

    res_json = subprocess.run(
        [sys.executable, str(_SCRIPT_PATH), "--days", "7", "--provider", "codex", "--db", str(warehouse_db), "--json"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert res_json.returncode == 0, res_json.stderr
    payload = json.loads(res_json.stdout)
    assert payload["window_days"] == 7
    assert payload["providers"] == ["codex"]
    assert len(payload["scorecard"]) == 1
    assert payload["scorecard"][0]["model"] == "openai:codex"
    assert payload["scorecard"][0]["turns"] == 1

    res_md = subprocess.run(
        [sys.executable, str(_SCRIPT_PATH), "--days", "7", "--provider", "codex", "--db", str(warehouse_db), "--md"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert res_md.returncode == 0, res_md.stderr
    assert "# Agent Telemetry Report (last 7d)" in res_md.stdout
    assert "## Provider / Model Scorecard" in res_md.stdout
    assert "`openai:codex`" in res_md.stdout
