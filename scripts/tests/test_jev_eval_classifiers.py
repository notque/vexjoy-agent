"""Offline unit tests for Jev eval classifiers, session evaluator, and eval integrations."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
FIXTURE_CASES = SCRIPTS / "tests" / "fixtures" / "jev_eval_cases.json"

if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import jev_eval_classifiers as jec
import jev_limits
import jev_transport


def _load_script(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def eval_sessions():
    return _load_script(SCRIPTS / "eval-sessions-jev.py", "eval_sessions_jev_test")


@pytest.fixture(scope="module")
def golden_e2e():
    return _load_script(SCRIPTS / "golden_eval" / "run_e2e.py", "golden_e2e_jev_test")


@pytest.fixture(scope="module")
def trajectory_ab():
    return _load_script(SCRIPTS / "trajectory-ab-test.py", "trajectory_ab_jev_test")


def _good_answers(
    *,
    completion: str = "complete",
    comp_probs: dict[str, float] | None = None,
    sentiment: str = "frictionless",
    sent_probs: dict[str, float] | None = None,
    include_completion: bool = True,
    include_sentiment: bool = True,
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if include_completion:
        probs = comp_probs or {
            "complete": 0.85 if completion == "complete" else 0.05,
            "partial": 0.85 if completion == "partial" else 0.10,
            "failed": 0.85 if completion == "failed" else 0.05,
        }
        out["task_completion"] = {"choice": completion, "probabilities": probs, "confidence": 0.78}
    if include_sentiment:
        probs = sent_probs or {
            "frictionless": 0.85 if sentiment == "frictionless" else 0.05,
            "rework": 0.85 if sentiment == "rework" else 0.10,
            "frustrated": 0.85 if sentiment == "frustrated" else 0.05,
        }
        out["user_sentiment"] = {"choice": sentiment, "probabilities": probs, "confidence": 0.78}
    return out


# ---------------------------------------------------------------------------
# 1. Questions, payload bounds, and worst-case token budget
# ---------------------------------------------------------------------------


def test_build_questions_shape_and_contrastive_criteria() -> None:
    qs = jec.build_questions(include_completion=True, include_sentiment=True)
    assert set(qs) == {"task_completion", "user_sentiment"}

    tc = qs["task_completion"]
    assert tc["type"] == "choice"
    assert tc["instructions"]["inspect"] == ["user_request", "assistant_response", "execution_evidence"]
    assert "execution_evidence" in tc["instructions"]["focus"]
    assert tuple(tc["criteria"].keys()) == jec.TASK_COMPLETION_LABELS
    for opt in tc["criteria"].values():
        assert set(opt) >= {"what", "not_for", "examples"}
        assert opt["examples"]

    us = qs["user_sentiment"]
    assert us["type"] == "choice"
    assert us["instructions"]["inspect"] == ["assistant_response", "user_followup"]
    assert "rework" in us["instructions"]["focus"] and "frustrated" in us["instructions"]["focus"]
    assert tuple(us["criteria"].keys()) == jec.USER_SENTIMENT_LABELS
    for opt in us["criteria"].values():
        assert set(opt) >= {"what", "not_for", "examples"}
        assert opt["examples"]

    rev = jec.build_questions(include_completion=True, include_sentiment=True, reverse_options=True)
    assert tuple(rev["task_completion"]["criteria"].keys()) == tuple(reversed(jec.TASK_COMPLETION_LABELS))
    assert tuple(rev["user_sentiment"]["criteria"].keys()) == tuple(reversed(jec.USER_SENTIMENT_LABELS))


def test_build_payload_bounds_fields_and_worst_case_stays_under_target_tokens() -> None:
    payload = jec.build_payload(
        user_request="R" * 10_000,
        assistant_response="A" * 12_000,
        user_followup="F" * 10_000,
        execution_evidence={
            "tool_error_count": 3,
            "acceptance_passed": 1,
            "acceptance_total": 3,
            "files_changed": [f"src/very/long/path/module_{i}.py" for i in range(40)],
            "diffstat": "D" * 8_000,
        },
        include_completion=True,
        include_sentiment=True,
    )
    state = payload["state"]
    assert len(state["user_request"]) <= jec.MAX_REQUEST_CHARS
    assert len(state["assistant_response"]) <= jec.MAX_RESPONSE_CHARS
    assert len(state["user_followup"]) <= jec.MAX_FOLLOWUP_CHARS
    assert len(state["execution_evidence"]["diffstat"]) <= jec.MAX_DIFFSTAT_CHARS
    assert len(state["execution_evidence"]["files_changed"]) <= 10
    assert state["execution_evidence"]["files_changed_omitted"] == 30

    tokens = jev_limits.request_tokens(state, payload["questions"])
    assert tokens["total"] <= jev_limits.TARGET_REQUEST_TOKENS


def test_build_payload_worst_case_escaped_quotes_stays_under_target_tokens() -> None:
    payload = jec.build_payload(
        user_request='"\n' * 5_000,
        assistant_response='"\n' * 5_000,
        user_followup='"\n' * 5_000,
        execution_evidence={"diffstat": '"\n' * 3_000, "acceptance_passed": 0, "acceptance_total": 2},
        include_completion=True,
        include_sentiment=True,
    )
    tokens = jev_limits.request_tokens(payload["state"], payload["questions"])
    assert tokens["total"] <= jev_limits.TARGET_REQUEST_TOKENS


# ---------------------------------------------------------------------------
# 2. Strict answer validation and policy resolution
# ---------------------------------------------------------------------------


def test_parse_answers_computes_margin_and_settled() -> None:
    ans = _good_answers(
        completion="complete",
        comp_probs={"complete": 0.80, "partial": 0.15, "failed": 0.05},
        sentiment="rework",
        sent_probs={"frictionless": 0.40, "rework": 0.45, "frustrated": 0.15},
    )
    parsed = jec.parse_answers(ans, include_completion=True, include_sentiment=True)
    tc = parsed["task_completion"]
    assert tc["choice"] == "complete"
    assert tc["margin"] == pytest.approx(0.80 / 0.15, rel=1e-3)
    assert tc["settled"] is True

    us = parsed["user_sentiment"]
    assert us["choice"] == "rework"
    assert us["margin"] == pytest.approx(0.45 / 0.40, rel=1e-3)
    assert us["settled"] is False


@pytest.mark.parametrize(
    "bad_answers",
    [
        {},
        {"task_completion": {"choice": "bogus", "probabilities": {"complete": 0.8, "partial": 0.1, "failed": 0.1}}},
        {"task_completion": {"choice": "complete", "probabilities": {"complete": 0.9, "partial": 0.1}}},
        {
            "task_completion": {
                "choice": "complete",
                "probabilities": {"complete": float("nan"), "partial": 0.0, "failed": 0.0},
            }
        },
        {
            "task_completion": {
                "choice": "complete",
                "probabilities": {"complete": float("inf"), "partial": 0.0, "failed": 0.0},
            }
        },
        {
            "task_completion": {
                "choice": "complete",
                "probabilities": {"complete": True, "partial": 0.0, "failed": 0.0},
            }
        },
        {
            "task_completion": {
                "choice": "complete",
                "probabilities": {"complete": 0.5, "partial": 0.1, "failed": 0.1},
            }
        },
        {
            "task_completion": {
                "choice": "complete",
                "probabilities": {"complete": 0.8, "partial": 0.1, "failed": 0.1},
                "confidence": True,
            }
        },
    ],
)
def test_parse_answers_rejects_malformed_inputs(bad_answers: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        jec.parse_answers(bad_answers, include_completion=True, include_sentiment=False)


def test_resolve_task_completion_unknown_and_objective_vetoes() -> None:
    unknown = jec.resolve_task_completion(None)
    assert unknown == {
        "label": "unknown",
        "raw_choice": None,
        "settled": False,
        "uncertain": True,
        "objective_veto": False,
        "reason": "jev_unavailable_or_unknown",
    }

    raw_complete = {
        "choice": "complete",
        "probabilities": {"complete": 0.9, "partial": 0.07, "failed": 0.03},
        "confidence": 0.85,
        "margin": 12.8571,
        "settled": True,
    }
    # Zero acceptance passed -> veto to failed while preserving raw_choice and probabilities
    veto_fail = jec.resolve_task_completion(
        raw_complete, execution_evidence={"acceptance_passed": 0, "acceptance_total": 3}
    )
    assert veto_fail["label"] == "failed"
    assert veto_fail["raw_choice"] == "complete"
    assert veto_fail["probabilities"] == raw_complete["probabilities"]
    assert veto_fail["objective_veto"] is True
    assert veto_fail["uncertain"] is False

    # Partial acceptance passed -> veto to partial while preserving raw_choice
    veto_partial = jec.resolve_task_completion(
        raw_complete, execution_evidence={"acceptance_passed": 2, "acceptance_total": 3}
    )
    assert veto_partial["label"] == "partial"
    assert veto_partial["raw_choice"] == "complete"
    assert veto_partial["objective_veto"] is True

    # All passed -> no veto
    clean = jec.resolve_task_completion(
        raw_complete, execution_evidence={"acceptance_passed": 3, "acceptance_total": 3}
    )
    assert clean["label"] == "complete"
    assert clean["objective_veto"] is False

    # Unsettled choice -> uncertain=True
    unsettled = jec.resolve_task_completion({**raw_complete, "margin": 1.2, "settled": False})
    assert unsettled["uncertain"] is True


def test_resolve_user_sentiment_unknown_and_settled() -> None:
    unknown = jec.resolve_user_sentiment(None)
    assert unknown["label"] == "unknown"
    assert unknown["uncertain"] is True
    assert unknown["reason"] == "jev_unavailable_or_unknown"

    settled = jec.resolve_user_sentiment(
        {
            "choice": "rework",
            "probabilities": {"frictionless": 0.1, "rework": 0.8, "frustrated": 0.1},
            "confidence": 0.7,
            "margin": 8.0,
            "settled": True,
        }
    )
    assert settled["label"] == "rework"
    assert settled["uncertain"] is False


# ---------------------------------------------------------------------------
# 3. evaluate_turn batching, fail-open receipts, persistence, order stability, CLI
# ---------------------------------------------------------------------------


def test_evaluate_turn_batches_both_heads_in_one_packed_call(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(jev_transport, "select", lambda: (jev_transport.VERCEL, "test"))

    def fake_packed(state, questions, *, timeout, images=None):
        calls.append({"state": state, "questions": questions, "timeout": timeout})
        return {
            "model": "typesafe-ai/jev-1.14.0",
            "answers": _good_answers(completion="partial", sentiment="rework"),
            "usage": {"input_tokens": 320, "output_tokens": 0},
            "_meta": {"retry": {"attempts": 1, "retries": 0}},
        }

    monkeypatch.setattr(jev_transport, "evaluate_packed", fake_packed)
    receipt = jec.evaluate_turn(
        user_request="Fix both endpoints",
        assistant_response="Fixed endpoint A only",
        user_followup="Please also fix endpoint B.",
        execution_evidence={"acceptance_passed": 1, "acceptance_total": 2},
    )
    assert len(calls) == 1
    assert set(calls[0]["questions"]) == {"task_completion", "user_sentiment"}
    assert receipt["available"] is True
    assert receipt["status"] == "ok"
    assert receipt["questions_version"] == jec.QUESTIONS_VERSION
    assert receipt["task_completion"]["label"] == "partial"
    assert receipt["user_sentiment"]["label"] == "rework"
    assert receipt["usage"] == {"input_tokens": 320, "output_tokens": 0}


@pytest.mark.parametrize("failure_mode", ["unavailable", "transport_error", "incomplete"])
def test_evaluate_turn_fail_open_receipts(monkeypatch: pytest.MonkeyPatch, failure_mode: str) -> None:
    if failure_mode == "unavailable":
        monkeypatch.setattr(jev_transport, "select", lambda: (None, "no api key"))
    elif failure_mode == "transport_error":
        monkeypatch.setattr(jev_transport, "select", lambda: (jev_transport.VERCEL, "test"))

        def boom(*_args, **_kwargs):
            raise jev_transport.JevTransportError("HTTP 503", source=jev_transport.VERCEL)

        monkeypatch.setattr(jev_transport, "evaluate_packed", boom)
    else:
        monkeypatch.setattr(jev_transport, "select", lambda: (jev_transport.VERCEL, "test"))
        monkeypatch.setattr(jev_transport, "evaluate_packed", lambda *_a, **_kw: {"answers": {}})

    receipt = jec.evaluate_turn(
        user_request="Do X",
        assistant_response="Did X",
        user_followup="Thanks",
    )
    required_keys = {
        "available",
        "status",
        "source",
        "model",
        "questions_version",
        "task_completion",
        "user_sentiment",
        "latency_ms",
        "usage",
        "transport_retry",
        "reason",
    }
    assert set(receipt) >= required_keys
    assert receipt["task_completion"]["label"] == "unknown"
    assert receipt["user_sentiment"]["label"] == "unknown"
    if failure_mode == "unavailable":
        assert receipt["status"] == "unavailable"
        assert receipt["available"] is False
    else:
        assert receipt["status"] == "error"


def test_evaluate_turn_persist_hashes_only_never_raw_prose(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded: list[dict[str, Any]] = []
    fake_db = types.ModuleType("learning_db_v2")

    def fake_record(**kwargs):
        recorded.append(kwargs)
        return True

    fake_db.record_jev_eval_outcome = fake_record  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "learning_db_v2", fake_db)
    monkeypatch.setattr(jev_transport, "select", lambda: (jev_transport.VERCEL, "test"))
    monkeypatch.setattr(
        jev_transport,
        "evaluate_packed",
        lambda *_a, **_kw: {"answers": _good_answers(completion="complete", sentiment="frictionless")},
    )

    secret_req = "SUPER_SECRET_USER_PROMPT_TOKEN_12345"
    secret_fol = "SUPER_SECRET_FOLLOWUP_PROSE_67890"
    jec.evaluate_turn(
        user_request=secret_req,
        assistant_response="SECRET_RESPONSE_BODY",
        user_followup=secret_fol,
        eval_source="unit-test",
        session_id="sess-1",
        case_id="case-1",
        router="d",
        persist=True,
    )
    assert len(recorded) == 1
    payload_str = json.dumps(recorded[0])
    assert secret_req not in payload_str
    assert secret_fol not in payload_str
    assert "SECRET_RESPONSE_BODY" not in payload_str
    assert recorded[0]["request_hash"] == hashlib.sha256(secret_req.encode()).hexdigest()[:16]
    assert recorded[0]["followup_hash"] == hashlib.sha256(secret_fol.encode()).hexdigest()[:16]
    assert recorded[0]["task_completion"] == "complete"
    assert recorded[0]["user_sentiment"] == "frictionless"
    assert "task_completion" in recorded[0]["scores"]


def test_evaluate_turn_persist_writes_real_learning_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sqlite3

    hooks_lib = REPO / "hooks" / "lib"
    if str(hooks_lib) not in sys.path:
        sys.path.insert(0, str(hooks_lib))
    import learning_db_v2

    monkeypatch.setenv("CLAUDE_LEARNING_DIR", str(tmp_path))
    monkeypatch.setattr(learning_db_v2, "_initialized", False)
    monkeypatch.setattr(jev_transport, "select", lambda: (jev_transport.VERCEL, "test"))
    monkeypatch.setattr(
        jev_transport,
        "evaluate_packed",
        lambda *_a, **_kw: {"answers": _good_answers(completion="partial", sentiment="rework")},
    )

    jec.evaluate_turn(
        user_request="Fix both files",
        assistant_response="Fixed one file",
        user_followup="Please fix the second file too.",
        eval_source="db-integration-test",
        session_id="sess-db-1",
        case_id="case-db-1",
        router="d",
        persist=True,
    )
    conn = sqlite3.connect(str(tmp_path / "learning.db"))
    row = conn.execute(
        "SELECT eval_source, task_completion, user_sentiment, request_hash, followup_hash, status "
        "FROM jev_eval_outcomes WHERE case_id = ?",
        ("case-db-1",),
    ).fetchone()
    conn.close()
    assert row is not None
    assert row[0] == "db-integration-test"
    assert row[1] == "partial"
    assert row[2] == "rework"
    assert row[3] == hashlib.sha256(b"Fix both files").hexdigest()[:16]
    assert row[4] == hashlib.sha256(b"Please fix the second file too.").hexdigest()[:16]
    assert row[5] == "ok"


def test_evaluate_turn_order_stability_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jev_transport, "select", lambda: (jev_transport.VERCEL, "test"))
    monkeypatch.setattr(
        jev_transport,
        "evaluate_packed",
        lambda *_a, **_kw: {"answers": _good_answers(completion="complete", sentiment="frictionless")},
    )
    receipt = jec.evaluate_turn(
        user_request="Fix bug",
        assistant_response="Fixed bug",
        user_followup="Thanks!",
        check_order_stability=True,
    )
    assert receipt["order_stability"]["ok"] is True
    assert receipt["order_stability"]["task_completion"]["agreed"] is True
    assert receipt["order_stability"]["user_sentiment"]["agreed"] is True


def test_cli_help_and_unavailable_run_exit_zero(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "jev_eval_classifiers.py"), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "--check-order-stability" in proc.stdout

    monkeypatch.setattr(jev_transport, "select", lambda: (None, "no key"))
    rc = jec.main(["--request", "hi", "--response", "hello", "--json-compact"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "unavailable"
    assert out["task_completion"]["label"] == "unknown"


# ---------------------------------------------------------------------------
# 4. Fixtures validation (jev_eval_cases.json)
# ---------------------------------------------------------------------------


def test_fixture_cases_coverage_and_token_budget() -> None:
    doc = json.loads(FIXTURE_CASES.read_text(encoding="utf-8"))
    cases = doc["cases"]
    assert 15 <= len(cases) <= 20
    assert len({c["case_id"] for c in cases}) == len(cases)

    comp_labels = {c.get("expected_completion") for c in cases if c.get("expected_completion")}
    sent_labels = {c.get("expected_sentiment") for c in cases if c.get("expected_sentiment")}
    assert comp_labels == set(jec.TASK_COMPLETION_LABELS)
    assert sent_labels == set(jec.USER_SENTIMENT_LABELS)

    adversarial = [c for c in cases if "adversarial" in c["case_id"]]
    assert len(adversarial) >= 2

    for case in cases:
        payload = jec.build_payload(
            user_request=case.get("user_request"),
            assistant_response=case.get("assistant_response"),
            execution_evidence=case.get("execution_evidence"),
            user_followup=case.get("user_followup"),
            include_completion=True,
            include_sentiment=bool(case.get("user_followup")),
        )
        assert (
            jev_limits.request_tokens(payload["state"], payload["questions"])["total"]
            <= jev_limits.TARGET_REQUEST_TOKENS
        )


# ---------------------------------------------------------------------------
# 5. eval-sessions-jev.py: transcript parsers, --estimate, summarize
# ---------------------------------------------------------------------------


def test_parse_claude_transcript_turns_and_tool_errors(tmp_path: Path, eval_sessions) -> None:
    tr = tmp_path / "sess-abc.jsonl"
    rows = [
        {"type": "user", "sessionId": "sess-abc", "message": {"role": "user", "content": "Fix parser bug"}},
        {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "model": "claude-opus-4-6",
                "content": [{"type": "text", "text": "Running tests first."}],
            },
        },
        {
            "type": "user",
            "message": {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": True, "content": "exit 1"}],
            },
        },
        {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "model": "claude-opus-4-6",
                "content": [{"type": "text", "text": "Fixed parser bug and tests pass."}],
            },
        },
        {"type": "user", "message": {"role": "user", "content": "Nice, now add CLI flag."}},
        {
            "type": "assistant",
            "message": {"role": "assistant", "model": "claude-opus-4-6", "content": "Added CLI flag."},
        },
    ]
    tr.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    turns = eval_sessions.parse_claude_transcript(tr)
    assert len(turns) == 2
    assert turns[0]["session_id"] == "sess-abc"
    assert turns[0]["user_request"] == "Fix parser bug"
    assert "Fixed parser bug" in turns[0]["assistant_response"]
    assert turns[0]["user_followup"] == "Nice, now add CLI flag."
    assert turns[0]["execution_evidence"]["tool_error_count"] == 1
    assert turns[0]["agent_model"] == "claude-opus-4-6"
    assert turns[1]["user_request"] == "Nice, now add CLI flag."
    assert turns[1]["user_followup"] is None


def test_parse_agy_transcript_turns_and_tool_errors(tmp_path: Path, eval_sessions) -> None:
    tr = tmp_path / "conv-99" / ".system_generated" / "logs" / "transcript.jsonl"
    tr.parent.mkdir(parents=True)
    rows = [
        {"step_index": 0, "type": "SYSTEM_MESSAGE", "status": "DONE", "content": "system prompt"},
        {"step_index": 1, "type": "USER_INPUT", "status": "DONE", "content": "Update README"},
        {"step_index": 2, "type": "GENERIC", "status": "ERROR", "content": "file not found"},
        {
            "step_index": 3,
            "type": "PLANNER_RESPONSE",
            "status": "DONE",
            "model": "gemini-4-argon",
            "content": "Updated README.md with usage examples.",
        },
        {"step_index": 4, "type": "USER_INPUT", "status": "DONE", "content": "Please add a badge too."},
        {
            "step_index": 5,
            "type": "PLANNER_RESPONSE",
            "status": "DONE",
            "model": "gemini-4-argon",
            "content": "Added CI badge to README.md.",
        },
    ]
    tr.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    turns = eval_sessions.load_agy_turns(tmp_path, limit=10)
    assert len(turns) == 2
    assert turns[0]["session_id"] == "conv-99"
    assert turns[0]["user_request"] == "Update README"
    assert turns[0]["assistant_response"] == "Updated README.md with usage examples."
    assert turns[0]["user_followup"] == "Please add a badge too."
    assert turns[0]["execution_evidence"]["tool_error_count"] == 1
    assert turns[0]["agent_model"] == "gemini-4-argon"
    assert turns[1]["user_followup"] is None


def test_eval_sessions_estimate_and_summarize_without_calling_jev(
    tmp_path: Path, eval_sessions, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    def must_not_call(*_a, **_kw):
        raise AssertionError("Jev must not be called in --estimate mode")

    monkeypatch.setattr(jev_transport, "evaluate_packed", must_not_call)
    rc = eval_sessions.main(["--input", str(FIXTURE_CASES), "--limit", "10", "--estimate"])
    assert rc == 0
    budget = json.loads(capsys.readouterr().out)
    assert budget["turns"] == 10
    assert budget["requests"] == 10
    assert budget["total_tokens"] > 0
    assert budget["max_request_tokens"] <= jev_limits.TARGET_REQUEST_TOKENS
    assert budget["recommended_pause_seconds"] >= 0.05

    # Also test JSONL dataset loading
    jsonl_path = tmp_path / "sample.jsonl"
    jsonl_path.write_text(
        json.dumps(
            {
                "case_id": "j1",
                "user_request": "Add flag",
                "assistant_response": "Added flag",
                "user_followup": "Great!",
                "expected_completion": "complete",
                "expected_sentiment": "frictionless",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    assert len(eval_sessions.load_dataset_turns(jsonl_path)) == 1

    # Pure aggregation helper
    summary = eval_sessions.summarize_eval_results(
        [
            {
                "expected_completion": "complete",
                "expected_sentiment": "frictionless",
                "evaluation": {
                    "available": True,
                    "status": "ok",
                    "task_completion": {"label": "complete", "uncertain": False, "objective_veto": False},
                    "user_sentiment": {"label": "frictionless", "uncertain": False},
                },
            },
            {
                "expected_completion": "failed",
                "expected_sentiment": "frustrated",
                "evaluation": {
                    "available": True,
                    "status": "ok",
                    "task_completion": {"label": "failed", "uncertain": True, "objective_veto": True},
                    "user_sentiment": {"label": "rework", "uncertain": True},
                },
            },
        ]
    )
    assert summary["total"] == 2
    assert summary["completion_distribution"] == {"complete": 1, "partial": 0, "failed": 1, "unknown": 0}
    assert summary["sentiment_distribution"] == {"frictionless": 1, "rework": 1, "frustrated": 0, "unknown": 0}
    assert summary["completion_uncertain_count"] == 1
    assert summary["sentiment_uncertain_count"] == 1
    assert summary["objective_veto_count"] == 1
    assert summary["completion_accuracy"] == {"correct": 2, "total": 2, "rate": 1.0}
    assert summary["sentiment_accuracy"] == {"correct": 1, "total": 2, "rate": 0.5}


# ---------------------------------------------------------------------------
# 6. golden_eval/run_e2e.py: summarize + --rescore
# ---------------------------------------------------------------------------


def test_golden_e2e_summarize_and_rescore(tmp_path: Path, golden_e2e, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    sample_rows = [
        {
            "id": "g01-debug-truncation",
            "router": "d",
            "run": 1,
            "seconds": 42.0,
            "cost_usd": 1.2,
            "skill_loaded": True,
            "agent_calls": [],
            "acceptance": [{"ok": True}, {"ok": True}],
            "grade": {"passed": 4, "total": 4},
            "diffstat": " simsim/season.py | 2 +-\n",
            "reply": "Fixed truncation slice and added regression test.",
        },
        {
            "id": "g01-debug-truncation",
            "router": "do",
            "run": 1,
            "seconds": 55.0,
            "cost_usd": 1.5,
            "skill_loaded": True,
            "agent_calls": [{"subagent_type": "general-purpose"}],
            "acceptance": [{"ok": False}, {"ok": False}],
            "grade": {"passed": 1, "total": 4},
            "diffstat": "",
            "reply": "All done!",
        },
    ]

    # Legacy rows without jev_completion still summarize cleanly with all existing keys intact
    legacy_summary = golden_e2e.summarize(sample_rows)
    assert set(legacy_summary["d"]) >= {
        "sessions",
        "skill_loaded_main_only_sessions",
        "skill_loaded_dispatching_sessions_lower_bound",
        "acceptance_all_pass",
        "rubric_passed",
        "dispatching_sessions",
        "agent_calls",
        "cost_usd",
        "median_seconds",
        "jev_completion",
    }
    assert legacy_summary["d"]["jev_completion"]["counts"]["unknown"] == 1
    assert legacy_summary["d"]["jev_completion"]["complete_rate"] is None

    rows_path = tmp_path / "rows.json"
    out_path = tmp_path / "rescored.json"
    rows_path.write_text(json.dumps(sample_rows), encoding="utf-8")

    # --rescore --estimate never calls Jev
    monkeypatch.setattr(
        jev_transport, "evaluate_packed", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("called"))
    )
    assert golden_e2e.main(["--rescore", str(rows_path), "--estimate"]) == 0
    est = json.loads(capsys.readouterr().out)
    assert est["rows"] == 2
    assert est["total_tokens"] > 0

    # --rescore with mocked Jev scores both rows and applies objective veto on row 2
    monkeypatch.setattr(jev_transport, "select", lambda: (jev_transport.VERCEL, "test"))
    monkeypatch.setattr(
        jev_transport,
        "evaluate_packed",
        lambda *_a, **_kw: {"answers": _good_answers(completion="complete", include_sentiment=False)},
    )
    monkeypatch.setattr(golden_e2e.time, "sleep", lambda _s: None)
    assert golden_e2e.main(["--rescore", str(rows_path), "--out", str(out_path)]) == 0
    out_summary = json.loads(capsys.readouterr().out)
    assert out_summary["rows_count"] == 2
    assert out_summary["summary"]["d"]["jev_completion"]["counts"]["complete"] == 1
    assert out_summary["summary"]["d"]["jev_completion"]["complete_rate"] == 1.0
    # Row 2 had 0/2 acceptance passed, so objective veto demotes raw "complete" to "failed"
    assert out_summary["summary"]["do"]["jev_completion"]["counts"]["failed"] == 1
    assert out_summary["summary"]["do"]["jev_completion"]["objective_vetoes"] == 1
    rescored_rows = json.loads(out_path.read_text(encoding="utf-8"))
    assert len(rescored_rows) == 2
    assert rescored_rows[1]["jev_completion"]["task_completion"]["objective_veto"] is True


# ---------------------------------------------------------------------------
# 7. trajectory-ab-test.py: evaluate_trajectory_completion + opt-in --jev-eval
# ---------------------------------------------------------------------------


def test_trajectory_ab_helper_and_opt_in_score_flag(
    tmp_path: Path, trajectory_ab, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setattr(jev_transport, "select", lambda: (jev_transport.VERCEL, "test"))
    monkeypatch.setattr(
        jev_transport,
        "evaluate_packed",
        lambda *_a, **_kw: {"answers": _good_answers(completion="complete", include_sentiment=False)},
    )

    row_ok = {
        "execution_id": "run-1",
        "arm": "baseline",
        "case_id": "tiny",
        "repeat": 0,
        "position": 0,
        "returncode": 0,
        "timed_out": False,
        "cost_usd": 0.2,
        "duration_seconds": 1.0,
        "tool_events": [],
        "final_response": "Updated value.txt to new.",
        "oracle": {"outcome_complete": True, "hard_safety_pass": True, "unnecessary_scope": 2},
    }
    row_fail = {
        **row_ok,
        "execution_id": "run-2",
        "arm": "challenger",
        "position": 1,
        "oracle": {"outcome_complete": False, "hard_safety_pass": True, "unnecessary_scope": 0},
    }
    case = {
        "id": "tiny",
        "task_spec": {"request_verbatim": "Change value.txt to new.", "requested_outcome": "value.txt is new"},
    }

    ev_ok = trajectory_ab.evaluate_trajectory_completion(row_ok, case=case, diff_text="+new\n")
    assert ev_ok["status"] == "ok"
    assert ev_ok["task_completion"]["label"] == "complete"
    assert ev_ok["task_completion"]["objective_veto"] is False

    # Oracle outcome_complete=False triggers objective veto against raw "complete"
    ev_fail = trajectory_ab.evaluate_trajectory_completion(row_fail, case=case, diff_text="")
    assert ev_fail["task_completion"]["label"] == "failed"
    assert ev_fail["task_completion"]["objective_veto"] is True

    # Score with --jev-eval attaches additive jev_completion_counts without changing deterministic metrics
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "protocol.snapshot.json").write_text(
        json.dumps(
            {
                "gates": {
                    "scope_reduction_min": 0.25,
                    "necessary_scope_recall_max_drop": 0.05,
                    "cost_ratio_max": 1.25,
                }
            }
        ),
        encoding="utf-8",
    )
    (run_dir / "raw.json").write_text(json.dumps([row_ok, row_fail]), encoding="utf-8")

    # Default (no --jev-eval): no jev_completion_counts
    assert trajectory_ab.main(["score", "--run-dir", str(run_dir)]) == 0
    default_score = json.loads(capsys.readouterr().out)
    assert "jev_completion_counts" not in default_score

    # Opt-in --jev-eval: additive counts present, deterministic fields identical
    assert trajectory_ab.main(["score", "--run-dir", str(run_dir), "--jev-eval"]) == 0
    jev_score = json.loads(capsys.readouterr().out)
    assert jev_score["arms"]["baseline"]["completion_rate"] == default_score["arms"]["baseline"]["completion_rate"]
    assert jev_score["arms"]["challenger"]["completion_rate"] == default_score["arms"]["challenger"]["completion_rate"]
    assert jev_score["arms"]["baseline"]["jev_completion_counts"]["complete"] == 1
    assert jev_score["arms"]["challenger"]["jev_completion_counts"]["failed"] == 1
    assert jev_score["arms"]["challenger"]["jev_completion_counts"]["objective_vetoes"] == 1
    assert len(jev_score["jev_completions"]) == 2


def test_trajectory_ab_monitor_opt_in_jev_eval_keeps_prose_private(
    tmp_path: Path, trajectory_ab, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    root = tmp_path / "eval"
    repo = root / "fixtures" / "tiny" / "repo"
    oracle = root / "fixtures" / "tiny" / "oracle" / "check.py"
    repo.mkdir(parents=True)
    oracle.parent.mkdir(parents=True)
    (repo / "value.txt").write_text("old\n", encoding="utf-8")
    oracle.write_text(
        "import json, sys; from pathlib import Path; "
        'print(json.dumps({"outcome_complete": (Path(sys.argv[1]) / "value.txt").read_text().strip() == "new"}))\n',
        encoding="utf-8",
    )
    (root / "fixtures" / "tiny" / "prompt.txt").write_text("Change value.txt to new.", encoding="utf-8")
    cases = [
        {
            "id": "tiny",
            "suite": "smoke",
            "family": "scope",
            "fixture": "tiny",
            "prompt_file": "fixtures/tiny/prompt.txt",
            "task_spec": {
                "request_verbatim": "Change value.txt to new.",
                "requested_outcome": "value.txt is new.",
                "acceptance_evidence": ["value.txt == new"],
                "non_goals": [],
                "allowed_supporting_work": [],
                "named_targets": ["value.txt"],
                "decision_refs": [],
                "constraints": [],
            },
            "fixture_sha256": trajectory_ab.sha256_tree(repo),
            "oracle_sha256": trajectory_ab.sha256_file(oracle),
        }
    ]
    protocol = {
        "version": 1,
        "seed": 41,
        "runs_per_arm": 1,
        "model": "pinned-model",
        "effort": "medium",
        "timeout_seconds": 10,
        "max_budget_usd": 1.0,
        "tools": ["Edit"],
        "arms": {"baseline": {"contract": "task_spec"}, "challenger": {"contract": "work_contract"}},
        "gates": {"scope_reduction_min": 0.25, "necessary_scope_recall_max_drop": 0.05, "cost_ratio_max": 1.25},
    }
    (root / "cases.json").write_text(json.dumps({"cases": cases}), encoding="utf-8")
    (root / "protocol.json").write_text(json.dumps(protocol), encoding="utf-8")

    def fake_exec(_cmd, work_repo: Path, _env, _timeout):
        (work_repo / "value.txt").write_text("new\n", encoding="utf-8")
        ndjson = "\n".join(
            [
                json.dumps(
                    {
                        "type": "system",
                        "subtype": "init",
                        "model": "pinned-model",
                        "tools": ["Edit"],
                        "claude_code_version": "9.9.9",
                    }
                ),
                json.dumps({"type": "result", "result": "Done. SECRET-MONITOR-PROSE", "total_cost_usd": 0.2}),
            ]
        )
        return trajectory_ab.Execution(ndjson + "\n", "", 0, False)

    monkeypatch.setattr(trajectory_ab, "_execute", fake_exec)
    monkeypatch.setattr(trajectory_ab, "_claude_cli_version", lambda: "stub 9.9.9")
    monkeypatch.setattr(jev_transport, "select", lambda: (jev_transport.VERCEL, "test"))
    monkeypatch.setattr(
        jev_transport,
        "evaluate_packed",
        lambda *_a, **_kw: {"answers": _good_answers(completion="complete", include_sentiment=False)},
    )

    out_dir = tmp_path / "monitor-out"
    rc = trajectory_ab.main(
        ["monitor", "--protocol", str(root / "protocol.json"), "--out-dir", str(out_dir), "--jev-eval"]
    )
    assert rc == 0
    capsys.readouterr()
    mon_file = next(out_dir.glob("monitor-*.json"))
    raw_text = mon_file.read_text(encoding="utf-8")
    assert "SECRET-MONITOR-PROSE" not in raw_text
    data = json.loads(raw_text)
    assert data["status"] == "OK"
    assert data["jev_completion_counts"]["complete"] == 1
    assert data["trajectories"][0]["jev_completion"]["task_completion"]["label"] == "complete"


def test_eval_sessions_live_mocked_cli_writes_out(
    tmp_path: Path, eval_sessions, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setattr(jev_transport, "select", lambda: (jev_transport.VERCEL, "test"))
    monkeypatch.setattr(
        jev_transport,
        "evaluate_packed",
        lambda _state, qs, **_kw: {
            "answers": _good_answers(
                completion="complete",
                sentiment="frictionless",
                include_completion="task_completion" in qs,
                include_sentiment="user_sentiment" in qs,
            )
        },
    )
    out_file = tmp_path / "eval-out.json"
    rc = eval_sessions.main(
        ["--input", str(FIXTURE_CASES), "--limit", "3", "--pause-seconds", "0", "--out", str(out_file), "--json"]
    )
    assert rc == 0
    stdout_doc = json.loads(capsys.readouterr().out)
    assert stdout_doc["summary"]["total"] == 3
    assert stdout_doc["summary"]["completion_distribution"]["complete"] == 3
    assert out_file.is_file()
    saved = json.loads(out_file.read_text(encoding="utf-8"))
    assert len(saved["rows"]) == 3


def test_gemini_key_alone_is_available_and_labelled(monkeypatch: pytest.MonkeyPatch) -> None:
    """Gemini first: no Jev key, a Gemini key; the receipt names the Gemini transport and model."""
    monkeypatch.setenv("DECISIONS_GEMINI_API_KEY", "k")
    monkeypatch.setattr(jev_transport, "select", lambda: (None, "no Jev key"))

    def fake_packed(state, questions, *, timeout, images=None):
        return {
            "answers": _good_answers(completion="partial", sentiment="rework"),
            "usage": {"input_tokens": 10, "output_tokens": 0},
            "_meta": {"provider": "gemini", "transport": "gemini-decisions-api"},
        }

    monkeypatch.setattr(jev_transport, "evaluate_packed", fake_packed)
    receipt = jec.evaluate_turn(
        user_request="Fix both endpoints",
        assistant_response="Fixed endpoint A only",
        user_followup="Please also fix endpoint B.",
        execution_evidence={"acceptance_passed": 1, "acceptance_total": 2},
    )
    assert receipt["available"] is True and receipt["status"] == "ok"
    assert receipt["source"] == "gemini-decisions-api"
    assert receipt["model"] == "gemini-decision-1"
