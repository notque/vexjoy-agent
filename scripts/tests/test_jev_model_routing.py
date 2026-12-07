"""Offline unit tests for scripts/jev_model_routing.py."""

from __future__ import annotations

import json
import math
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import jev_limits
import jev_model_routing as mr
import jev_transport

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "jev_model_routing_cases.json"


def _valid_answers(*, has_previous: bool = False, **overrides: Any) -> dict[str, Any]:
    answers: dict[str, Any] = {
        "task_type": {
            "choice": "lookup",
            "probabilities": {
                "design": 0.02,
                "lookup": 0.88,
                "feature_implementation": 0.04,
                "bugfix": 0.03,
                "investigation": 0.03,
            },
            "confidence": 0.91,
        },
        "open_endedness": {
            "score": 0.2,
            "probabilities": {"0": 0.85, "1": 0.12, "2": 0.03, "3": 0.0},
            "confidence": 0.88,
        },
    }
    if has_previous:
        answers["task_shift"] = {
            "score": 2.1,
            "probabilities": {"0": 0.05, "1": 0.15, "2": 0.55, "3": 0.25},
            "confidence": 0.72,
        }
    answers.update(overrides)
    return answers


class TestFixtures:
    """Validate labeled regression and adversarial fixtures."""

    def test_fixture_coverage_and_adversarial_cases(self) -> None:
        data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        assert data["version"] == mr.QUESTIONS_VERSION
        cases = data["cases"]
        assert 15 <= len(cases) <= 20

        seen_task_types = {c["expected_task_type"] for c in cases}
        assert seen_task_types == set(mr.TASK_TYPES)

        seen_oe = {c["expected_open_endedness_label"] for c in cases}
        assert seen_oe == set(mr.OPEN_ENDEDNESS_LABELS)

        seen_shifts = {c["expected_task_shift_label"] for c in cases if c["expected_task_shift_label"] is not None}
        assert seen_shifts == set(mr.TASK_SHIFT_LABELS)

        adversarial = [c for c in cases if c.get("adversarial")]
        assert len(adversarial) >= 2
        for case in adversarial:
            payload = mr.build_payload(
                case["current_message"],
                previous_message=case["previous_message"],
                previous_routing=case["previous_routing"],
            )
            assert "current_message" in payload["state"]
            assert jev_limits.request_tokens(payload["state"], payload["questions"])["total"] <= (
                jev_limits.TARGET_REQUEST_TOKENS
            )


class TestPrefilterAndNormalization:
    """Tier-1 deterministic pre-filter and /d, /do normalization."""

    @pytest.mark.parametrize(
        "msg",
        [
            "",
            "   \n\t ",
            "<task-notification><task-id>1</task-id></task-notification>",
            "  <system-reminder>do not reply</system-reminder>",
            "<local-command-stdout>ok</local-command-stdout>",
            "<command-name>/status</command-name>",
            "/clear",
            "/compact focus on auth",
            "/help",
            "/status",
            "/exit",
            "/quit",
            "/model opus",
            "/cost",
            "/usage",
            "/context",
            "/permissions",
            "/d",
            "/do   ",
        ],
    )
    def test_trivially_skippable(self, msg: str) -> None:
        skip, reason = mr.is_trivially_skippable(msg)
        assert skip is True
        assert reason is not None

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("/d fix the crash", "fix the crash"),
            ("/DO   find where auth lives", "find where auth lives"),
            ("  /d\nrefactor hooks  ", "refactor hooks"),
            ("/design a new queue", "/design a new queue"),
            ("/docs update README", "/docs update README"),
            ("plain question about <system-reminder> tags", "plain question about <system-reminder> tags"),
        ],
    )
    def test_normalize_and_non_skippable(self, raw: str, expected: str) -> None:
        skip, reason = mr.is_trivially_skippable(raw)
        assert skip is False
        assert reason is None
        assert mr.normalize_message(raw) == expected


class TestPayloadAndTokenBudget:
    """Payload shape, question criteria invariants, and worst-case token budget."""

    def test_questions_shape_without_and_with_previous(self) -> None:
        q_first = mr.build_questions(has_previous=False)
        assert set(q_first) == {"task_type", "open_endedness"}
        assert q_first["task_type"]["type"] == "choice"
        assert tuple(q_first["task_type"]["criteria"].keys()) == mr.TASK_TYPES
        for opt, crit in q_first["task_type"]["criteria"].items():
            assert set(crit) == {"what", "not_for", "examples"}, opt
            assert crit["examples"]

        q_next = mr.build_questions(has_previous=True)
        assert set(q_next) == {"task_type", "open_endedness", "task_shift"}
        assert q_next["task_shift"]["instructions"]["compare"] == ["previous_message", "current_message"]

        # Score levels must have 4 concrete situation dicts and no numerals.
        digit_re = re.compile(r"\d")
        for head in ("open_endedness", "task_shift"):
            levels = q_next[head]["criteria"]
            assert len(levels) == 4
            for level in levels:
                assert set(level) == {"summary", "signals"}
                assert not digit_re.search(level["summary"])
                for sig in level["signals"]:
                    assert not digit_re.search(sig)

    def test_payload_filters_previous_routing_and_bounds_text(self) -> None:
        long_msg = "x" * (mr.MAX_MESSAGE_CHARS + 500)
        payload = mr.build_payload(
            "/d " + long_msg,
            previous_message=long_msg,
            previous_routing={
                "task_type": "lookup",
                "open_endedness_label": "closed_specified",
                "recommended_policy": "low-risk",
                "secret_extra": "should_be_dropped",
            },
            project={"name": "vexjoy-agent", "languages": ["python"]},
        )
        state = payload["state"]
        assert len(state["current_message"]) <= mr.MAX_MESSAGE_CHARS
        assert len(state["previous_message"]) <= mr.MAX_MESSAGE_CHARS
        assert state["previous_routing"] == {
            "task_type": "lookup",
            "open_endedness_label": "closed_specified",
            "recommended_policy": "low-risk",
        }
        assert state["project"] == {"name": "vexjoy-agent", "languages": ["python"]}
        assert "task_shift" in payload["questions"]

    def test_worst_case_payload_stays_under_target_request_tokens(self) -> None:
        worst_current = "a" * (mr.MAX_MESSAGE_CHARS + 2000)
        worst_previous = "b" * (mr.MAX_MESSAGE_CHARS + 2000)
        payload = mr.build_payload(
            worst_current,
            previous_message=worst_previous,
            previous_routing={
                "task_type": "feature_implementation",
                "open_endedness_label": "moderately_open",
                "recommended_policy": "standard",
            },
            project={"name": "vexjoy-agent-monorepo", "languages": ["python", "typescript", "go"]},
        )
        counts = jev_limits.request_tokens(payload["state"], payload["questions"])
        assert counts["total"] <= jev_limits.TARGET_REQUEST_TOKENS, counts


class TestParseAnswers:
    """Strict validation of Jev response payloads."""

    def test_valid_parse_with_and_without_previous(self) -> None:
        parsed = mr.parse_answers(_valid_answers(has_previous=False), has_previous=False)
        assert parsed["task_type"]["choice"] == "lookup"
        assert parsed["task_type"]["settled"] is True
        assert parsed["task_type"]["margin"] == pytest.approx(0.88 / 0.04, rel=1e-3)
        assert parsed["open_endedness"]["level"] == 0
        assert parsed["open_endedness"]["label"] == "closed_specified"
        assert parsed["task_shift"] is None

        parsed_shift = mr.parse_answers(_valid_answers(has_previous=True), has_previous=True)
        assert parsed_shift["task_shift"]["level"] == 2
        assert parsed_shift["task_shift"]["label"] == "phase_shift"

    def test_infinite_margin_serialized_as_none_and_settled_true(self) -> None:
        answers = _valid_answers()
        answers["task_type"]["probabilities"] = {
            "design": 0.0,
            "lookup": 1.0,
            "feature_implementation": 0.0,
            "bugfix": 0.0,
            "investigation": 0.0,
        }
        parsed = mr.parse_answers(answers)
        assert parsed["task_type"]["settled"] is True
        assert parsed["task_type"]["margin"] is None
        # Must remain strict RFC 8259 JSON (allow_nan=False).
        json.dumps(parsed, allow_nan=False)

    @pytest.mark.parametrize(
        ("mutator", "has_previous"),
        [
            (lambda a: a.pop("task_type"), False),
            (lambda a: a.pop("open_endedness"), False),
            (lambda a: a.pop("task_shift"), True),
            (lambda a: a["task_type"].__setitem__("choice", "unknown_kind"), False),
            (lambda a: a["task_type"]["probabilities"].__setitem__("lookup", True), False),
            (lambda a: a["task_type"]["probabilities"].__setitem__("lookup", float("nan")), False),
            (lambda a: a["task_type"]["probabilities"].__setitem__("lookup", float("inf")), False),
            (lambda a: a["task_type"]["probabilities"].__setitem__("extra", 0.0), False),
            (lambda a: a["task_type"].__setitem__("probabilities", {"lookup": 0.5, "design": 0.1}), False),
            (lambda a: a["open_endedness"].__setitem__("score", True), False),
            (lambda a: a["open_endedness"].__setitem__("score", float("nan")), False),
            (lambda a: a["open_endedness"].__setitem__("score", float("inf")), False),
            (lambda a: a["open_endedness"].__setitem__("score", 3.5), False),
            (lambda a: a["open_endedness"].__setitem__("score", -0.1), False),
            (lambda a: a["open_endedness"].__setitem__("confidence", True), False),
            (lambda a: a["task_shift"].__setitem__("score", math.nan), True),
        ],
    )
    def test_invalid_answers_raise_value_error(self, mutator: Any, has_previous: bool) -> None:
        answers = _valid_answers(has_previous=has_previous)
        mutator(answers)
        with pytest.raises(ValueError):
            mr.parse_answers(answers, has_previous=has_previous)


class TestPurePolicy:
    """Pure recommend_model_routing policy rules across providers and shifts."""

    @pytest.mark.parametrize(
        ("provider", "expected_low", "expected_std"),
        [
            ("anthropic", ("haiku", "low"), ("opus", "medium")),
            ("google", ("gemini-4-neon-low", "low"), ("gemini-4-neon-medium", "medium")),
            ("antigravity", ("gemini-4-neon-low", "low"), ("gemini-4-neon-medium", "medium")),
            ("openai", ("gpt-5.6-terra", "high"), ("gpt-5.6-sol", "high")),
        ],
    )
    def test_providers_low_risk_and_standard(
        self,
        provider: str,
        expected_low: tuple[str, str],
        expected_std: tuple[str, str],
    ) -> None:
        lookup_ok = {
            "status": "ok",
            "task_type": {"choice": "lookup", "settled": True},
            "open_endedness": {"score": 0.8},
            "task_shift": None,
        }
        rec_low = mr.recommend_model_routing(lookup_ok, provider=provider)
        assert rec_low["recommended_policy"] == "low-risk"
        assert (rec_low["recommended_model"], rec_low["recommended_effort"]) == expected_low
        assert rec_low["recommended_model"] != "sonnet"

        bugfix_ok = {
            "status": "ok",
            "task_type": {"choice": "bugfix", "settled": True},
            "open_endedness": {"score": 0.5},
            "task_shift": None,
        }
        rec_std = mr.recommend_model_routing(bugfix_ok, provider=provider)
        assert rec_std["recommended_policy"] == "standard"
        assert (rec_std["recommended_model"], rec_std["recommended_effort"]) == expected_std
        assert rec_std["recommended_model"] != "sonnet"

    def test_lookup_requires_settled_and_low_open_endedness(self) -> None:
        unsettled = {
            "status": "ok",
            "task_type": {"choice": "lookup", "settled": False},
            "open_endedness": {"score": 0.2},
        }
        assert mr.recommend_model_routing(unsettled)["recommended_policy"] == "standard"

        too_open = {
            "status": "ok",
            "task_type": {"choice": "lookup", "settled": True},
            "open_endedness": {"score": 1.05},
        }
        assert mr.recommend_model_routing(too_open)["recommended_policy"] == "standard"

        at_boundary = {
            "status": "ok",
            "task_type": {"choice": "lookup", "settled": True},
            "open_endedness": {"score": mr.LOOKUP_MAX_OPEN_ENDEDNESS},
        }
        assert mr.recommend_model_routing(at_boundary)["recommended_policy"] == "low-risk"

    def test_design_high_open_endedness_sets_fable_advisory_never_auto_max_power(self) -> None:
        high_design = {
            "status": "ok",
            "task_type": {"choice": "design", "settled": True},
            "open_endedness": {"score": 2.3},
        }
        rec = mr.recommend_model_routing(high_design, provider="anthropic")
        assert rec["recommended_policy"] == "standard"
        assert rec["recommended_model"] == "opus"
        assert rec["recommended_effort"] == "medium"
        assert rec["advisory_tier"] == "fable_candidate"

        low_design = {
            "status": "ok",
            "task_type": {"choice": "design", "settled": True},
            "open_endedness": {"score": 2.1},
        }
        assert mr.recommend_model_routing(low_design)["advisory_tier"] is None

    @pytest.mark.parametrize(
        "bad_assessment",
        [
            {"status": "unavailable"},
            {"status": "error"},
            {"status": "skipped"},
            {"status": "ok", "task_type": None, "open_endedness": {"score": 0.1}},
            {"status": "ok", "task_type": {"choice": "lookup", "settled": True}, "open_endedness": None},
        ],
    )
    def test_unknown_branch(self, bad_assessment: dict[str, Any]) -> None:
        rec = mr.recommend_model_routing(bad_assessment)
        assert rec == {
            "recommended_policy": None,
            "recommended_model": None,
            "recommended_effort": None,
            "advisory_tier": None,
            "shift_detected": False,
            "suggest_reroute": False,
            "reroute_reason": None,
            "reason": "jev_unavailable_or_unknown",
        }

    def test_mid_thread_shift_and_reroute_rules(self) -> None:
        prev = {"task_type": "lookup", "open_endedness_label": "closed_specified", "recommended_policy": "low-risk"}

        # Below shift threshold -> no shift, no reroute
        no_shift = {
            "status": "ok",
            "task_type": {"choice": "bugfix", "settled": True},
            "open_endedness": {"score": 1.2},
            "task_shift": {"score": 1.2},
        }
        rec0 = mr.recommend_model_routing(no_shift, previous_routing=prev)
        assert rec0["shift_detected"] is False
        assert rec0["suggest_reroute"] is False

        # Policy changed + shift_detected -> reroute with cache-write note
        policy_shift = {
            "status": "ok",
            "task_type": {"choice": "feature_implementation", "settled": False},
            "open_endedness": {"score": 1.8},
            "task_shift": {"score": 1.6},
        }
        rec1 = mr.recommend_model_routing(policy_shift, previous_routing=prev)
        assert rec1["shift_detected"] is True
        assert rec1["suggest_reroute"] is True
        assert "natural break" in (rec1["reroute_reason"] or "")
        assert "cache write" in (rec1["reroute_reason"] or "")

        # Same policy, settled task_type change + shift_detected -> reroute
        prev_std = {
            "task_type": "bugfix",
            "open_endedness_label": "scoped_implementation",
            "recommended_policy": "standard",
        }
        type_shift = {
            "status": "ok",
            "task_type": {"choice": "design", "settled": True},
            "open_endedness": {"score": 2.0},
            "task_shift": {"score": 1.7},
        }
        rec2 = mr.recommend_model_routing(type_shift, previous_routing=prev_std)
        assert rec2["shift_detected"] is True
        assert rec2["suggest_reroute"] is True

        # Same policy, UNSETTLED task_type change, score < pivot -> shift_detected but NO reroute
        unsettled_shift = {
            "status": "ok",
            "task_type": {"choice": "design", "settled": False},
            "open_endedness": {"score": 2.0},
            "task_shift": {"score": 1.7},
        }
        rec3 = mr.recommend_model_routing(unsettled_shift, previous_routing=prev_std)
        assert rec3["shift_detected"] is True
        assert rec3["suggest_reroute"] is False

        # Unrelated pivot (>= 2.3) -> reroute even with same policy and task_type
        pivot = {
            "status": "ok",
            "task_type": {"choice": "bugfix", "settled": False},
            "open_endedness": {"score": 1.1},
            "task_shift": {"score": 2.4},
        }
        rec4 = mr.recommend_model_routing(pivot, previous_routing=prev_std)
        assert rec4["shift_detected"] is True
        assert rec4["suggest_reroute"] is True
        assert "unrelated_pivot" in (rec4["reroute_reason"] or "")


class TestClassifyTurnAndCLI:
    """End-to-end classify_turn (mocked transport) and CLI behavior."""

    def test_skipped_turn_never_touches_transport(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(jev_transport, "select", lambda: (_ for _ in ()).throw(AssertionError("should not call")))
        res = mr.classify_turn("/status", persist=False)
        assert res["status"] == "skipped"
        assert res["recommendation"]["reason"] == "jev_unavailable_or_unknown"

    def test_unavailable_transport_fails_open(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(jev_transport, "select", lambda: (None, "no keys configured"))
        res = mr.classify_turn("Find auth.py", persist=False)
        assert res["status"] == "unavailable"
        assert res["available"] is False
        assert res["recommendation"]["recommended_policy"] is None

    def test_transport_error_fails_open(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(jev_transport, "select", lambda: (jev_transport.VERCEL, "ok"))

        def boom(*_a: Any, **_kw: Any) -> dict[str, Any]:
            raise jev_transport.JevTransportError("HTTP 503", source=jev_transport.VERCEL, telemetry={"retries": 2})

        monkeypatch.setattr(jev_transport, "evaluate_packed", boom)
        res = mr.classify_turn("Fix crash in parser", persist=False)
        assert res["status"] == "error"
        assert res["available"] is True
        assert res["transport_retry"] == {"retries": 2}
        assert res["recommendation"]["reason"] == "jev_unavailable_or_unknown"

    def test_order_stability_in_single_packed_call(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(jev_transport, "select", lambda: (jev_transport.VERCEL, "ok"))
        seen_questions: list[dict[str, Any]] = []

        def fake_eval(_state: Any, questions: dict[str, Any], *, timeout: float) -> dict[str, Any]:
            seen_questions.append(questions)
            ans = _valid_answers(has_previous=False)
            ans["task_type_reversed"] = {
                "choice": "lookup",
                "probabilities": {
                    "investigation": 0.05,
                    "bugfix": 0.05,
                    "feature_implementation": 0.06,
                    "lookup": 0.80,
                    "design": 0.04,
                },
                "confidence": 0.86,
            }
            return {"answers": ans, "model": "typesafe-ai/jev-1.14.0"}

        monkeypatch.setattr(jev_transport, "evaluate_packed", fake_eval)
        res = mr.classify_turn("Where is foo defined?", persist=False, check_order_stability=True)
        assert res["status"] == "ok"
        assert len(seen_questions) == 1
        assert list(seen_questions[0]["task_type_reversed"]["criteria"].keys()) == list(reversed(mr.TASK_TYPES))
        assert res["order_stability"]["agreed"] is True
        assert res["order_stability"]["order_averaged_margin"] > 10.0

    def test_persist_passes_only_hashes_never_raw_prompts(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(jev_transport, "select", lambda: (jev_transport.VERCEL, "ok"))
        monkeypatch.setattr(
            jev_transport,
            "evaluate_packed",
            lambda *_args, **_kwargs: {"answers": _valid_answers(has_previous=True)},
        )
        captured: list[dict[str, Any]] = []

        class FakeLearningDB:
            @staticmethod
            def record_jev_model_routing_signal(**kwargs: Any) -> bool:
                captured.append(kwargs)
                return True

        monkeypatch.setitem(sys.modules, "learning_db_v2", FakeLearningDB)
        secret_prompt = "UNIQUE_RAW_CURRENT_PROMPT_TOKEN_12345"
        secret_prev = "UNIQUE_RAW_PREVIOUS_PROMPT_TOKEN_67890"
        res = mr.classify_turn(secret_prompt, previous_message=secret_prev, persist=True)
        assert res["status"] == "ok"
        assert len(captured) == 1
        serialized = json.dumps(captured[0])
        assert secret_prompt not in serialized
        assert secret_prev not in serialized
        assert len(captured[0]["request_hash"]) == 16
        assert len(captured[0]["prev_request_hash"]) == 16
        assert "task_type" in captured[0]["scores"]
        assert "open_endedness" in captured[0]["scores"]
        assert "task_shift" in captured[0]["scores"]

    def test_cli_help_exits_zero(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "jev_model_routing.py"), "--help"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert proc.returncode == 0
        assert "--check-order-stability" in proc.stdout

    def test_cli_main_normal_run_with_mocked_transport(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setattr(jev_transport, "select", lambda: (jev_transport.VERCEL, "ok"))
        monkeypatch.setattr(
            jev_transport,
            "evaluate_packed",
            lambda *_args, **_kwargs: {"answers": _valid_answers(has_previous=False)},
        )
        rc = mr.main(["--message", "Where is score_level defined?", "--no-persist", "--json-compact"])
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert out["status"] == "ok"
        assert out["recommendation"]["recommended_policy"] == "low-risk"


def test_classify_turn_runs_on_a_gemini_key_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """Gemini first: no Jev key, a Gemini key; the receipt names the Gemini transport."""
    monkeypatch.setenv("DECISIONS_GEMINI_API_KEY", "k")
    monkeypatch.setattr(jev_transport, "select", lambda: (None, "no Jev key"))

    def fake_eval(_state: Any, questions: dict[str, Any], *, timeout: float) -> dict[str, Any]:
        return {
            "answers": _valid_answers(has_previous=False),
            "model": "gemini-decision-1",
            "_meta": {"provider": "gemini", "transport": "gemini-decisions-api"},
        }

    monkeypatch.setattr(jev_transport, "evaluate_packed", fake_eval)
    res = mr.classify_turn("Fix crash in parser", persist=False)
    assert res["available"] is True and res["status"] == "ok", res
    assert res["source"] == "gemini-decisions-api"
    assert res["model"] == "gemini-decision-1"
