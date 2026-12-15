"""Offline integration tests for schema v18, jev-route.py model-routing wiring, and router-metrics.py reporting."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
HOOKS_LIB = REPO / "hooks" / "lib"

if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


jev_route = _load_module("jev_route_mr_integration", SCRIPTS / "jev-route.py")
rm = _load_module("router_metrics_mr_integration", SCRIPTS / "router-metrics.py")


@pytest.fixture()
def fresh_db(tmp_path: Path, monkeypatch):
    """Point learning_db_v2 at a fresh temp directory with reset init state."""
    monkeypatch.setenv("CLAUDE_LEARNING_DIR", str(tmp_path))
    monkeypatch.syspath_prepend(str(HOOKS_LIB))
    if "learning_db_v2" in sys.modules:
        del sys.modules["learning_db_v2"]
    import learning_db_v2

    monkeypatch.setattr(learning_db_v2, "_initialized", False)
    return learning_db_v2


def _iso_offset(days: float = 0.0) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat(timespec="seconds")


# ---------------------------------------------------------------- learning_db_v2 v17 -> v18


def test_migration_from_v17_creates_v18_tables_and_indexes(fresh_db) -> None:
    """A v17 database migrates cleanly to v18 with both telemetry tables and all indexes."""
    v17_schema = fresh_db._SCHEMA.replace(fresh_db._JEV_MODEL_ROUTING_SIGNALS_DDL, "").replace(
        fresh_db._JEV_EVAL_OUTCOMES_DDL, ""
    )
    with fresh_db.get_connection() as conn:
        conn.executescript(v17_schema)
        conn.execute("DROP TABLE IF EXISTS jev_model_routing_signals")
        conn.execute("DROP TABLE IF EXISTS jev_eval_outcomes")
        conn.execute("PRAGMA user_version = 17")
        conn.commit()

    fresh_db._initialized = False
    fresh_db.init_db()

    with fresh_db.get_connection() as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        mig_row = conn.execute("SELECT version FROM schema_migrations WHERE version = 18").fetchone()
        mr_cols = {r[1] for r in conn.execute("PRAGMA table_info(jev_model_routing_signals)")}
        ev_cols = {r[1] for r in conn.execute("PRAGMA table_info(jev_eval_outcomes)")}
        indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}

    assert version == fresh_db._CURRENT_SCHEMA_VERSION
    assert fresh_db._CURRENT_SCHEMA_VERSION >= 18
    assert mig_row is not None
    assert {
        "id",
        "ts",
        "session_id",
        "turn_index",
        "transport",
        "model",
        "questions_version",
        "task_type",
        "task_type_confidence",
        "task_type_margin",
        "open_endedness_score",
        "open_endedness_level",
        "open_endedness_label",
        "task_shift_score",
        "task_shift_level",
        "task_shift_label",
        "recommended_policy",
        "recommended_model",
        "recommended_effort",
        "suggest_reroute",
        "status",
        "scores_json",
        "request_hash",
        "prev_request_hash",
        "latency_ms",
    } == mr_cols
    assert {
        "id",
        "ts",
        "session_id",
        "eval_source",
        "case_id",
        "router",
        "agent_model",
        "transport",
        "model",
        "questions_version",
        "task_completion",
        "task_completion_confidence",
        "task_completion_margin",
        "objective_veto",
        "user_sentiment",
        "user_sentiment_confidence",
        "user_sentiment_margin",
        "status",
        "scores_json",
        "request_hash",
        "followup_hash",
        "latency_ms",
    } == ev_cols
    assert {
        "idx_jev_mr_ts",
        "idx_jev_mr_session",
        "idx_jev_eval_ts",
        "idx_jev_eval_session",
        "idx_jev_eval_source",
    } <= indexes


def test_record_stats_and_prune_model_routing_and_eval_outcomes(fresh_db) -> None:
    """Recording, aggregating stats, and pruning work for both v18 tables."""
    now_ts = _iso_offset(0)
    old_ts = _iso_offset(-120)

    assert fresh_db.record_jev_model_routing_signal(
        transport="vercel-ai-gateway",
        status="ok",
        session_id="s1",
        turn_index=1,
        model="typesafe-ai/jev-1.14.0",
        questions_version="model-routing-v1",
        task_type="lookup",
        task_type_confidence=0.92,
        task_type_margin=0.75,
        open_endedness_score=0.4,
        open_endedness_level=0,
        open_endedness_label="closed_specified",
        recommended_policy="low-risk",
        recommended_model="haiku",
        recommended_effort="low",
        suggest_reroute=False,
        scores={"lookup": 0.92},
        request_hash="abcd1234",
        latency_ms=100.0,
        ts=now_ts,
    )
    assert fresh_db.record_jev_model_routing_signal(
        transport="vercel-ai-gateway",
        status="ok",
        session_id="s1",
        turn_index=2,
        task_type="design",
        open_endedness_score=2.6,
        open_endedness_level=3,
        open_endedness_label="highly_open_ended",
        task_shift_score=2.2,
        task_shift_level=2,
        task_shift_label="phase_shift",
        recommended_policy="standard",
        recommended_model="opus",
        recommended_effort="medium",
        suggest_reroute=True,
        request_hash="ef567890",
        prev_request_hash="abcd1234",
        latency_ms=200.0,
        ts=now_ts,
    )
    assert fresh_db.record_jev_model_routing_signal(
        transport="unavailable",
        status="unavailable",
        session_id="s2",
        turn_index=1,
        ts=now_ts,
    )
    # Old record outside 30-day window and eligible for 90-day pruning.
    assert fresh_db.record_jev_model_routing_signal(
        transport="vercel-ai-gateway",
        status="ok",
        session_id="s-old",
        turn_index=1,
        task_type="bugfix",
        open_endedness_score=1.0,
        recommended_policy="standard",
        ts=old_ts,
    )

    mr_stats = fresh_db.jev_model_routing_stats(days=30.0)
    assert mr_stats["total"] == 3
    assert mr_stats["ok"] == 2
    assert mr_stats["unavailable"] == 1
    assert mr_stats["task_types"] == {"lookup": 1, "design": 1}
    assert mr_stats["avg_open_endedness"] == pytest.approx(1.5, abs=1e-4)
    assert mr_stats["shift_detected_count"] == 1
    assert mr_stats["reroute_suggested_count"] == 1
    assert mr_stats["recommended_policies"] == {"low-risk": 1, "standard": 1}
    assert mr_stats["avg_latency_ms"] == pytest.approx(150.0, abs=1e-2)

    assert fresh_db.record_jev_eval_outcome(
        eval_source="benchmark",
        transport="vercel-ai-gateway",
        status="ok",
        session_id="s1",
        case_id="case-1",
        router="d",
        agent_model="opus",
        task_completion="complete",
        task_completion_confidence=0.91,
        task_completion_margin=0.65,
        objective_veto=False,
        user_sentiment="satisfied",
        user_sentiment_confidence=0.88,
        user_sentiment_margin=0.6,
        latency_ms=120.0,
        ts=now_ts,
    )
    assert fresh_db.record_jev_eval_outcome(
        eval_source="live",
        transport="vercel-ai-gateway",
        status="ok",
        session_id="s2",
        router="do",
        task_completion="incomplete",
        objective_veto=True,
        user_sentiment="frustrated",
        latency_ms=180.0,
        ts=now_ts,
    )
    assert fresh_db.record_jev_eval_outcome(
        eval_source="live",
        transport="none",
        status="unavailable",
        session_id="s3",
        router="d",
        ts=now_ts,
    )
    assert fresh_db.record_jev_eval_outcome(
        eval_source="benchmark",
        transport="vercel-ai-gateway",
        status="ok",
        session_id="s-old",
        router="d",
        task_completion="complete",
        ts=old_ts,
    )

    ev_stats = fresh_db.jev_eval_outcome_stats(days=30.0)
    assert ev_stats["total"] == 3
    assert ev_stats["ok"] == 2
    assert ev_stats["unavailable"] == 1
    assert ev_stats["task_completion"] == {"complete": 1, "incomplete": 1}
    assert ev_stats["objective_vetoes"] == 1
    assert ev_stats["user_sentiment"] == {"satisfied": 1, "frustrated": 1}
    assert ev_stats["by_router"] == {
        "d": {"task_completion": {"complete": 1}, "user_sentiment": {"satisfied": 1}},
        "do": {"task_completion": {"incomplete": 1}, "user_sentiment": {"frustrated": 1}},
    }
    assert ev_stats["avg_latency_ms"] == pytest.approx(150.0, abs=1e-2)

    pruned = fresh_db.prune_ancillary(jev_calls_days=90)
    assert pruned["jev_model_routing_signals"] == 1
    assert pruned["jev_eval_outcomes"] == 1


# ---------------------------------------------------------------- router-metrics.py


def test_router_metrics_loads_v18_telemetry_and_preserves_router_keys(fresh_db, tmp_path: Path, capsys) -> None:
    """router-metrics attaches jev_model_routing and jev_eval per router without extra top-level keys."""
    t0 = datetime.now(timezone.utc).timestamp()
    ts_iso = _iso_offset(0)

    ev_path = tmp_path / "route-events.jsonl"
    events = [
        {"type": "decision", "ts": t0, "session": "sa", "agent": "main", "skill": "programming", "router": "d"},
        {"type": "decision", "ts": t0 + 10, "session": "sb", "agent": "general-purpose", "skill": "testing"},
    ]
    ev_path.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")

    # Missing learning DB degrades gracefully.
    missing_db = tmp_path / "does-not-exist.db"
    assert rm.load_jev_model_routing(missing_db, {"sa"}) == {}
    assert rm.load_jev_eval_outcomes(missing_db, {"sa"}) == {}

    # Older learning DB without v18 tables degrades gracefully.
    legacy_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy_db)
    conn.execute("CREATE TABLE learnings (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()
    assert rm.load_jev_model_routing(legacy_db, {"sa"}) == {}
    assert rm.load_jev_eval_outcomes(legacy_db, {"sa"}) == {}

    # Populate v18 learning.db.
    fresh_db.record_jev_model_routing_signal(
        transport="vercel-ai-gateway",
        status="ok",
        session_id="sa",
        turn_index=1,
        task_type="lookup",
        open_endedness_score=0.5,
        recommended_policy="low-risk",
        suggest_reroute=False,
        ts=ts_iso,
    )
    fresh_db.record_jev_model_routing_signal(
        transport="vercel-ai-gateway",
        status="ok",
        session_id="sa",
        turn_index=2,
        task_type="design",
        open_endedness_score=2.5,
        task_shift_score=2.1,
        task_shift_level=2,
        recommended_policy="standard",
        suggest_reroute=True,
        ts=ts_iso,
    )
    fresh_db.record_jev_eval_outcome(
        eval_source="live",
        transport="vercel-ai-gateway",
        status="ok",
        session_id="sa",
        router="d",
        task_completion="complete",
        objective_veto=False,
        user_sentiment="satisfied",
        ts=ts_iso,
    )
    fresh_db.record_jev_eval_outcome(
        eval_source="benchmark",
        transport="vercel-ai-gateway",
        status="ok",
        session_id=None,
        router="do",
        task_completion="partial",
        objective_veto=True,
        user_sentiment="neutral",
        ts=ts_iso,
    )

    ldb_path = fresh_db.get_db_path()
    decisions = rm.load_decisions(ev_path, since=t0 - 60)
    sessions = {d["session"] for d in decisions}
    mr = rm.load_jev_model_routing(ldb_path, sessions, since=t0 - 60)
    ev = rm.load_jev_eval_outcomes(ldb_path, sessions, since=t0 - 60)

    report = rm.summarize(decisions, {}, model_routing=mr, eval_outcomes=ev)
    assert set(report) == {"d", "do"}
    assert report["d"]["jev_model_routing"] == {
        "turns": 2,
        "task_types": {"lookup": 1, "design": 1},
        "avg_open_endedness": 1.5,
        "shift_detected": 1,
        "reroute_suggested": 1,
        "recommended_policies": {"low-risk": 1, "standard": 1},
    }
    assert report["d"]["jev_eval"] == {
        "n": 1,
        "task_completion": {"complete": 1},
        "objective_vetoes": 0,
        "user_sentiment": {"satisfied": 1},
    }
    assert "jev_model_routing" not in report["do"]
    assert report["do"]["jev_eval"] == {
        "n": 1,
        "task_completion": {"partial": 1},
        "objective_vetoes": 1,
        "user_sentiment": {"neutral": 1},
    }

    # Backwards-compatible 2-arg call omits the optional keys.
    legacy_report = rm.summarize(decisions, {})
    assert set(legacy_report) == {"d", "do"}
    assert "jev_model_routing" not in legacy_report["d"]
    assert "jev_eval" not in legacy_report["d"]

    # CLI JSON and human-readable modes with --learning-db.
    assert (
        rm.main(
            ["--events", str(ev_path), "--usage-db", str(tmp_path / "u.db"), "--learning-db", str(ldb_path), "--json"]
        )
        == 0
    )
    cli_json = json.loads(capsys.readouterr().out)
    assert set(cli_json) == {"d", "do"}
    assert cli_json["d"]["jev_model_routing"]["turns"] == 2

    assert (
        rm.main(["--events", str(ev_path), "--usage-db", str(tmp_path / "u.db"), "--learning-db", str(ldb_path)]) == 0
    )
    cli_text = capsys.readouterr().out
    assert "jev model routing:" in cli_text
    assert "jev eval:" in cli_text


# ---------------------------------------------------------------- jev-route.py opt-in model routing


def _combined_jev_answers(*, include_shift: bool = True) -> dict:
    attach_keys = list(jev_route.NOUL_SIGNAL_KEYS) + [
        f"{jev_route.DOMAIN_NOUL_PREFIX}{jev_route._sanitize_key(n)}" for n in jev_route.DOMAIN_NOUL_INSTRUCTIONS
    ]
    answers: dict = {k: {"noul": 0.05} for k in attach_keys}
    answers["tests_requested"] = {"noul": 0.9}
    answers["domain__programming"] = {"noul": 0.85}
    answers["task_type"] = {
        "choice": "design",
        "confidence": 0.88,
        "probabilities": {
            "design": 0.84,
            "lookup": 0.02,
            "feature_implementation": 0.08,
            "bugfix": 0.02,
            "investigation": 0.04,
        },
    }
    answers["open_endedness"] = {
        "score": 2.6,
        "confidence": 0.85,
        "probabilities": {"0": 0.02, "1": 0.08, "2": 0.2, "3": 0.7},
    }
    if include_shift:
        answers["task_shift"] = {
            "score": 2.4,
            "confidence": 0.86,
            "probabilities": {"0": 0.02, "1": 0.08, "2": 0.38, "3": 0.52},
        }
    return {"answers": answers, "usage": {"input_tokens": 900, "output_tokens": 260}}


def test_jev_route_prepare_and_finalize_with_opt_in_model_routing() -> None:
    """include_model_routing=True batches Nouls + model-routing signals in one Jev call and passes through finalize."""
    captured: list[dict] = []

    def fake_call_jev(payload: dict, timeout: float):
        captured.append(payload)
        return _combined_jev_answers(include_shift=True), 15.0

    with (
        mock.patch.object(jev_route, "_run_pre_route", return_value={"matched": False}),
        mock.patch.object(jev_route.jev_transport, "available", return_value=(True, "")),
        mock.patch.object(jev_route, "_call_jev", side_effect=fake_call_jev),
    ):
        prepared = jev_route.prepare(
            "Now design a multi-tenant event bus architecture",
            5.0,
            {"languages": ["python"]},
            include_model_routing=True,
            previous_request="Where is verify_token defined?",
            previous_routing={"task_type": "lookup", "recommended_policy": "low-risk"},
            provider="anthropic",
        )

    assert len(captured) == 1
    payload = captured[0]
    assert payload["state"]["request"] == "Now design a multi-tenant event bus architecture"
    assert payload["state"]["current_message"] == "Now design a multi-tenant event bus architecture"
    assert payload["state"]["previous_message"] == "Where is verify_token defined?"
    assert payload["state"]["project"] == {"languages": ["python"]}
    assert {"tests_requested", "domain__programming", "task_type", "open_endedness", "task_shift"} <= set(
        payload["questions"]
    )

    assert prepared["error"] is None
    assert prepared["signals"]["tests_requested"] is True
    assert prepared["domain_scores"]["programming"] == 0.85
    mr = prepared["model_routing"]
    assert mr is not None
    assert mr["task_type"]["choice"] == "design"
    assert mr["open_endedness"]["label"] == "highly_open_ended"
    assert mr["task_shift"]["score"] == 2.4
    rec = mr["recommendation"]
    assert rec["recommended_policy"] == "standard"
    assert rec["recommended_model"] == "opus"
    assert rec["advisory_tier"] == "fable_candidate"
    assert rec["shift_detected"] is True
    assert rec["suggest_reroute"] is True

    entries = [
        {"name": "workflow", "type": "skill"},
        {"name": "programming", "type": "skill"},
        {"name": "testing", "type": "skill"},
    ]
    route = jev_route.finalize(prepared, {"skill": "workflow", "complexity": "medium"}, entries)
    assert route["model_routing"] == mr
    assert route["attach"] == ["programming", "testing"]

    # Without model_routing in prepared, finalize omits the key.
    plain_route = jev_route.finalize({}, {"skill": "workflow"}, entries)
    assert "model_routing" not in plain_route


def test_jev_route_model_routing_parse_failure_fails_open() -> None:
    """A malformed model-routing head leaves attachment evidence intact and sets model_routing to None."""
    bad = _combined_jev_answers(include_shift=False)
    bad["answers"]["task_type"] = {"choice": "not_a_type", "probabilities": {"not_a_type": 1.0}}

    with (
        mock.patch.object(jev_route, "_run_pre_route", return_value={"matched": False}),
        mock.patch.object(jev_route.jev_transport, "available", return_value=(True, "")),
        mock.patch.object(jev_route, "_call_jev", return_value=(bad, 10.0)),
    ):
        prepared = jev_route.prepare("fix parser", 5.0, include_model_routing=True)

    assert prepared["error"] is None
    assert prepared["signals"]["tests_requested"] is True
    assert prepared["model_routing"] is None
    assert "model_routing_error" in prepared
