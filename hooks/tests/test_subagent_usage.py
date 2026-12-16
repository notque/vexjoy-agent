"""Tests for hooks/lib/subagent_usage.py and its SubagentStop wiring."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HOOKS / "lib"))

import subagent_usage


def _assistant(msg_id: str, usage: dict, text: str = "ok") -> dict:
    return {
        "type": "assistant",
        "message": {
            "id": msg_id,
            "type": "message",
            "role": "assistant",
            "content": [{"type": "text", "text": text}],
            "usage": usage,
        },
    }


def _transcript(tmp_path: Path) -> Path:
    u1 = {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 20}
    u2 = {"input_tokens": 1, "output_tokens": 2, "cache_read_input_tokens": 300, "cache_creation_input_tokens": 0}
    rows = [
        {"type": "user", "message": {"role": "user", "content": "start"}},
        _assistant("msg_a", u1),
        # Session JSONL repeats the usage per content block: count msg_a once.
        _assistant("msg_a", u1, text="second block"),
        # Usage-shaped text inside a tool result must not count.
        {"type": "user", "message": {"role": "user", "content": '{"usage": {"input_tokens": 999}}'}},
        _assistant("msg_b", u2, text='quoted "usage": {"input_tokens": 5000} in text'),
    ]
    path = tmp_path / "agent-abc.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    path.with_suffix(".meta.json").write_text(
        json.dumps({"agentType": "general-purpose", "model": "opus", "pickedEffortModel": "claude-opus-5-5"}),
        encoding="utf-8",
    )
    return path


def _rows(db_dir: Path) -> list[sqlite3.Row]:
    conn = sqlite3.connect(db_dir / "learning.db")
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT * FROM telemetry_runs WHERE topic = 'subagent'").fetchall()
    finally:
        conn.close()


def test_scan_counts_each_message_once_and_ignores_text(tmp_path: Path) -> None:
    usage = subagent_usage.scan_usage(_transcript(tmp_path))
    assert usage == {
        "input_tokens": 11,
        "output_tokens": 7,
        "cache_read_tokens": 400,
        "cache_write_tokens": 20,
        "turn_count": 2,
    }


def test_record_writes_one_row_and_dedupes(tmp_path: Path, monkeypatch) -> None:
    db_dir = tmp_path / "db"
    monkeypatch.setenv("CLAUDE_LEARNING_DIR", str(db_dir))
    import learning_db_v2

    monkeypatch.setattr(learning_db_v2, "_initialized", False, raising=False)
    event = {"agent_id": "abc", "agent_transcript_path": str(_transcript(tmp_path))}
    assert subagent_usage.record_subagent_usage(event, "sess-1") == "recorded"
    assert subagent_usage.record_subagent_usage(event, "sess-1") == "already_recorded"
    rows = _rows(db_dir)
    assert len(rows) == 1
    row = rows[0]
    assert row["key"] == "general-purpose:opus"
    assert row["model_id"] == "claude-opus-5-5"
    assert row["token_count"] == 11 + 7 + 400 + 20
    assert row["turn_count"] == 2
    assert row["cache_read_tokens"] == 400
    assert row["cache_read_ratio"] == round(400 / 431, 4)


def test_reason_codes_for_missing_inputs(tmp_path: Path) -> None:
    assert subagent_usage.record_subagent_usage({}, "s") == "no_agent_id"
    assert subagent_usage.record_subagent_usage({"agent_id": "x"}, "s") == "no_transcript_path"
    missing = {"agent_id": "x", "agent_transcript_path": str(tmp_path / "nope.jsonl")}
    assert subagent_usage.record_subagent_usage(missing, "s") == "transcript_missing"


def test_hook_records_usage_end_to_end(tmp_path: Path) -> None:
    db_dir = tmp_path / "db"
    env = {**os.environ, "CLAUDE_LEARNING_DIR": str(db_dir), "HOME": str(tmp_path)}
    env.pop("ROUTING_OUTCOME_RECORDER_BYPASS", None)
    event = {
        "hook_event_name": "SubagentStop",
        "session_id": "sess-e2e",
        "agent_id": "e2e",
        "agent_type": "Explore",
        "agent_transcript_path": str(_transcript(tmp_path)),
    }
    proc = subprocess.run(
        [sys.executable, str(HOOKS / "routing-outcome-recorder.py")],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert proc.returncode == 0
    rows = _rows(db_dir)
    assert len(rows) == 1
    assert rows[0]["key"] == "Explore:opus"
    assert rows[0]["run_id"] == "subagent:e2e"
