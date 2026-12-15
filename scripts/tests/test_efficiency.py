"""Tests for scripts/lib/efficiency.py and scripts/efficiency-report.py.

Fixtures under fixtures/efficiency/ are small synthetic transcripts in each
runtime's shape. Hand-computed expected values sit next to each assertion.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = SCRIPTS_DIR.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "efficiency"
CLI = SCRIPTS_DIR / "efficiency-report.py"
sys.path.insert(0, str(SCRIPTS_DIR))

from lib import efficiency


def _extract(name: str, **kwargs):
    return efficiency.extract_text((FIXTURES / name).read_text(encoding="utf-8"), **kwargs)


def test_claude_session_dedupes_usage_by_message_id():
    result = _extract("claude_session.jsonl", changed_files=2)
    m = result["metrics"]
    assert result["runtime"] == "claude-code"
    # msg_1 appears on two rows (one per content block); it counts once.
    assert m["turn_count"] == 3
    assert m["input_tokens"] == 10 + 4 + 6
    assert m["output_tokens"] == 5 + 15 + 10
    assert m["cache_read_tokens"] == 100 + 200 + 300
    assert m["cache_write_tokens"] == 20
    assert m["total_tokens"] == 20 + 600 + 20 + 30
    assert m["cache_read_ratio"] == round(600 / 640, 4)
    assert m["tool_call_count"] == 3
    # Two human prompts; the tool_result row and the isMeta row are not prompts.
    assert m["user_turn_count"] == 2
    assert m["tokens_per_changed_file"] == 335.0
    assert m["cost_usd"] is None
    assert result["unknown"] == {"cost_usd": efficiency.R_NO_COST}


def test_claude_stream_json_reads_cost_and_counts_bad_lines():
    result = _extract("claude_stream.ndjson")
    m = result["metrics"]
    assert result["runtime"] == "claude-code"
    assert result["parse_errors"] == 1
    assert m["turn_count"] == 2
    assert m["tool_call_count"] == 1
    assert m["user_turn_count"] == 1
    assert m["total_tokens"] == 55 + 100 + 50 + 30
    assert m["cost_usd"] == 0.0123
    assert m["changed_files"] is None
    assert result["unknown"]["tokens_per_changed_file"] == efficiency.R_NO_CHANGED


def test_claude_json_result_falls_back_to_result_usage():
    result = _extract("claude_result.json")
    m = result["metrics"]
    assert m["turn_count"] == 4
    assert m["total_tokens"] == 100 + 300 + 0 + 40
    assert m["cache_read_ratio"] == 0.75
    assert m["cost_usd"] == 0.5
    # A bare result object carries no tool rows: unknown, never 0.
    assert m["tool_call_count"] is None
    assert result["unknown"]["tool_call_count"] == efficiency.R_NO_TOOLS


def test_codex_takes_last_cumulative_total_and_splits_cached_input():
    result = _extract("codex_rollout.jsonl", changed_files=4)
    m = result["metrics"]
    assert result["runtime"] == "codex"
    # Codex input_tokens includes cached input: 2500 total, 2000 cached.
    assert m["input_tokens"] == 500
    assert m["cache_read_tokens"] == 2000
    assert m["output_tokens"] == 120
    assert m["total_tokens"] == 2620
    assert m["cache_read_ratio"] == 0.8
    # Two token_count rows repeat the same total; two distinct totals = two generations.
    assert m["turn_count"] == 2
    assert m["tool_call_count"] == 2
    assert m["user_turn_count"] == 1
    assert m["tokens_per_changed_file"] == 655.0
    assert result["unknown"]["cost_usd"] == efficiency.R_NO_COST


def test_antigravity_reports_tokens_and_unknown_tool_calls():
    result = _extract("antigravity_transcript.jsonl")
    m = result["metrics"]
    assert result["runtime"] == "antigravity"
    assert m["turn_count"] == 2
    assert m["total_tokens"] == 500 + 300 + 0 + 50
    assert m["cache_read_ratio"] == 0.375
    assert m["tool_call_count"] is None
    assert result["unknown"]["tool_call_count"] == efficiency.R_NO_TOOLS


def test_unknown_format_returns_every_metric_null_with_reason():
    result = _extract("unknown_format.json")
    assert result["runtime"] == "unknown"
    assert all(value is None for value in result["metrics"].values())
    assert set(result["unknown"].values()) == {efficiency.R_UNKNOWN_FORMAT}


def test_empty_transcript_is_unknown_not_zero():
    result = efficiency.extract_text("")
    assert result["runtime"] == "unknown"
    assert result["metrics"]["total_tokens"] is None
    assert result["unknown"]["total_tokens"] == efficiency.R_EMPTY


def test_zero_changed_files_leaves_ratio_unknown():
    result = _extract("codex_rollout.jsonl", changed_files=0)
    assert result["metrics"]["changed_files"] == 0
    assert result["metrics"]["tokens_per_changed_file"] is None
    assert result["unknown"]["tokens_per_changed_file"] == efficiency.R_ZERO_CHANGED


def test_count_porcelain_paths_counts_edits_and_untracked():
    status = " M a.py\nA  b.py\n?? c.py\nR  d.py -> e.py\n\n"
    assert efficiency.count_porcelain_paths(status) == 4


def _row(passed, tokens, turns):
    return {"passed": passed, "metrics": {"total_tokens": tokens, "turn_count": turns, "tool_call_count": 1}}


@pytest.mark.parametrize(
    ("baseline", "candidate", "verdict", "flag"),
    [
        # Same accuracy, 50% more tokens: the edit costs more and buys nothing.
        ([_row(True, 100, 4), _row(False, 100, 4)], [_row(True, 150, 4), _row(False, 150, 4)], "cost_up_no_gain", True),
        # Same accuracy, fewer turns: cheaper.
        ([_row(True, 100, 10)], [_row(True, 100, 5)], "cheaper", False),
        # Accuracy rose: improved even when it costs more.
        ([_row(False, 100, 4)], [_row(True, 300, 9)], "improved", False),
        # Accuracy fell: regressed even when cheaper.
        ([_row(True, 100, 4)], [_row(False, 50, 2)], "regressed", True),
        # Within the 10% threshold: neutral.
        ([_row(True, 100, 10)], [_row(True, 105, 10)], "neutral", False),
        # Ungraded rows: no verdict.
        ([{"passed": None, "metrics": {}}], [_row(True, 1, 1)], "insufficient_data", False),
    ],
)
def test_compare_arms_verdicts(baseline, candidate, verdict, flag):
    report = efficiency.compare_arms(baseline, candidate)
    assert report["verdict"] == verdict
    assert report["flag"] is flag


def test_compare_ignores_missing_metrics_in_medians():
    report = efficiency.compare_arms(
        [_row(True, 100, 4), {"passed": True, "metrics": {"total_tokens": None}}],
        [_row(True, 100, 4)],
    )
    assert report["baseline"]["total_tokens"] == 100.0
    assert report["baseline"]["total_tokens_n"] == 1


def _run_cli(*args, env=None):
    return subprocess.run(
        [sys.executable, str(CLI), *args], capture_output=True, text=True, timeout=60, check=False, env=env
    )


def test_cli_extract_json_matches_library():
    proc = _run_cli("extract", str(FIXTURES / "codex_rollout.jsonl"), "--changed-files", "4", "--json")
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["metrics"]["tokens_per_changed_file"] == 655.0
    assert data["runtime"] == "codex"


def test_cli_compare_strict_flags_cost_rise(tmp_path):
    base = tmp_path / "base.json"
    cand = tmp_path / "cand.jsonl"
    base.write_text(json.dumps([{"passed": True, "transcript": str(FIXTURES / "claude_result.json")}]))
    cand.write_text(json.dumps({"passed": True, "transcript": str(FIXTURES / "claude_session.jsonl")}) + "\n")
    advisory = _run_cli("compare", "--baseline", str(base), "--candidate", str(cand))
    assert advisory.returncode == 0, advisory.stderr
    assert "verdict: cost_up_no_gain" in advisory.stdout
    strict = _run_cli("compare", "--baseline", str(base), "--candidate", str(cand), "--strict")
    assert strict.returncode == 1


def test_cli_record_writes_efficiency_columns(tmp_path):
    env = {"CLAUDE_LEARNING_DIR": str(tmp_path / "learning"), "PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
    proc = _run_cli(
        "extract", str(FIXTURES / "claude_session.jsonl"), "--changed-files", "2", "--record", "--key", "k", env=env
    )
    assert proc.returncode == 0, proc.stderr
    conn = sqlite3.connect(tmp_path / "learning" / "learning.db")
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM telemetry_runs").fetchone()
    conn.close()
    assert row["topic"] == "eval"
    assert row["key"] == "k"
    assert row["token_count"] == 670
    assert row["turn_count"] == 3
    assert row["tool_call_count"] == 3
    assert row["changed_files"] == 2
    assert row["cost_usd"] is None
    assert row["runtime"] == "claude-code"


def test_v18_db_migrates_and_old_rows_stay_readable(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_LEARNING_DIR", str(tmp_path))
    sys.path.insert(0, str(REPO_ROOT / "hooks" / "lib"))
    import learning_db_v2 as ldb

    db = tmp_path / "learning.db"
    conn = sqlite3.connect(db)
    conn.executescript(ldb._TELEMETRY_DDL)
    conn.execute(
        "INSERT INTO telemetry_runs (run_id, topic, key, token_count, source) VALUES ('old', 'routing', 'a:b', 42, 't')"
    )
    conn.execute("PRAGMA user_version = 18")
    conn.commit()
    conn.close()

    monkeypatch.setattr(ldb, "_initialized", False)
    ldb.record_telemetry_run(topic="eval", key="k", run_id="new", source="t", token_count=7, turn_count=2)

    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    assert conn.execute("PRAGMA user_version").fetchone()[0] == ldb._CURRENT_SCHEMA_VERSION
    rows = {r["run_id"]: dict(r) for r in conn.execute("SELECT * FROM telemetry_runs")}
    conn.close()
    assert rows["old"]["token_count"] == 42
    assert rows["old"]["turn_count"] is None
    assert rows["new"]["turn_count"] == 2


def test_record_rejects_unknown_efficiency_field(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_LEARNING_DIR", str(tmp_path))
    sys.path.insert(0, str(REPO_ROOT / "hooks" / "lib"))
    import learning_db_v2 as ldb

    with pytest.raises(TypeError, match="bogus"):
        ldb.record_telemetry_run(topic="eval", key="k", run_id="r", source="t", bogus=1)


AGGREGATE = REPO_ROOT / "skills" / "meta" / "toolkit" / "scripts" / "skill-creator" / "aggregate_benchmark.py"


def _eval_dir(root: Path, name: str, config: str, pass_rate: float, tokens: int, turns: int) -> None:
    eval_dir = root / name
    (eval_dir / config).mkdir(parents=True)
    (eval_dir / "grading.json").write_text(json.dumps({"configuration": config, "pass_rate": pass_rate}))
    timing = {
        "duration_seconds": 1.0,
        "tokens_total": tokens,
        "efficiency": {"metrics": {"total_tokens": tokens, "turn_count": turns, "tool_call_count": 2}},
    }
    (eval_dir / config / "timing.json").write_text(json.dumps(timing))


def test_skill_benchmark_flags_a_skill_that_costs_more_without_gain(tmp_path):
    _eval_dir(tmp_path, "eval-1", "with_skill", 0.5, tokens=2000, turns=8)
    _eval_dir(tmp_path, "eval-2", "without_skill", 0.5, tokens=1000, turns=8)
    proc = subprocess.run(
        [sys.executable, str(AGGREGATE), str(tmp_path), "--skill-name", "demo"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    bench = json.loads((tmp_path / "benchmark.json").read_text())
    assert bench["efficiency"]["verdict"] == "cost_up_no_gain"
    assert bench["efficiency"]["relative_deltas"]["total_tokens"] == 1.0
    assert "**Verdict**: cost_up_no_gain" in (tmp_path / "benchmark.md").read_text()


def test_run_eval_writes_efficiency_into_timing(tmp_path):
    import importlib.util

    path = REPO_ROOT / "skills" / "meta" / "toolkit" / "scripts" / "skill-creator" / "run_eval.py"
    spec = importlib.util.spec_from_file_location("skill_creator_run_eval", path)
    run_eval = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(run_eval)
    module = run_eval._load_efficiency()
    assert module is not None
    extracted = module.extract_text((FIXTURES / "claude_result.json").read_text(), runtime="claude-code")
    run_eval._write_timing(tmp_path, duration=1.0, tokens=140, timed_out=False, efficiency=extracted)
    timing = json.loads((tmp_path / "timing.json").read_text())
    assert timing["tokens_total"] == 140
    assert timing["efficiency"]["metrics"]["turn_count"] == 4
