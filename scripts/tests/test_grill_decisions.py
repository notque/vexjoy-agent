from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest


def _load_module():
    path = Path(__file__).resolve().parents[1] / "grill-decisions.py"
    spec = importlib.util.spec_from_file_location("grill_decisions", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_noul_reports_only_the_configured_negative_outcome() -> None:
    grill = _load_module()
    question = {"type": "noul", "report_when": "false"}

    assert not grill._is_high_signal(question, {"noul": 0.9}, 0.7)
    assert grill._is_high_signal(question, {"noul": 0.1}, 0.7)


def test_choice_reports_only_configured_concerning_choices() -> None:
    grill = _load_module()
    question = {"type": "choice", "report_choices": ["high", "critical"]}

    assert not grill._is_high_signal(question, {"choice": "low", "confidence": 0.95}, 0.7)
    assert grill._is_high_signal(question, {"choice": "high", "confidence": 0.95}, 0.7)


def _levels(n: int) -> dict:
    return {"type": "score", "criteria": [{"summary": f"level {i}"} for i in range(n)]}


@pytest.mark.parametrize(
    ("levels", "score", "weak"),
    [
        (2, 1.0, False),  # the best answer on a 2-level scale is not a finding
        (2, 0.0, True),
        (4, 1.0, True),  # the built-in 4-level questions keep their old cut-off
        (4, 2.0, False),
        (10, 3.0, True),  # the bottom third of a 10-level scale is a finding
        (10, 6.0, False),
    ],
)
def test_score_finding_uses_the_question_scale(levels: int, score: float, weak: bool) -> None:
    grill = _load_module()
    assert grill._is_high_signal(_levels(levels), {"score": score}, 0.7) is weak


def test_score_report_names_the_question_scale() -> None:
    grill = _load_module()
    action = grill._suggest_action("x_quality", "score", {"score": 3.0, "legend": {}}, "How good?", levels=10)
    assert "3.0/9" in action


def test_run_battery_stops_when_jev_goes_down_mid_run(monkeypatch) -> None:
    """An outage after the first probe must stop the run, not split and retry every batch."""
    grill = _load_module()
    calls = {"n": 0}
    down = {"now": False}

    def fake(_state, questions, **_kw):
        calls["n"] += 1
        if "probe" in questions:
            if down["now"]:
                raise grill.jev_transport.JevTransportError("HTTP 503", source="direct")
            down["now"] = True  # the outage starts right after the first probe passes
            return {"answers": {"probe": {"noul": 0.9}}}
        if down["now"] or "q00" in questions:
            raise grill.jev_transport.JevTransportError("HTTP 503" if down["now"] else "HTTP 400", source="direct")
        return {"answers": {k: {"noul": 0.1} for k in questions}}

    monkeypatch.setattr(grill.jev_transport, "evaluate", fake)
    questions = {f"q{i:02d}": _noul(f"Is item {i} ok?") for i in range(75)}
    with pytest.raises(grill.jev_transport.JevTransportError):
        grill._run_battery({"artifact": "x"}, questions, timeout=1)
    assert calls["n"] <= 15  # was 142 failed calls with no error raised


def test_load_questions_uses_a_runner_authored_battery(tmp_path: Path) -> None:
    grill = _load_module()
    battery = tmp_path / "questions.json"
    q = {"type": "noul", "report_when": "false", "instructions": {"question": "Are there tests?"}}
    battery.write_text(json.dumps({"questions": {"artifact_has_tests": q}}), encoding="utf-8")

    assert grill._load_questions(str(battery)) == {"artifact_has_tests": q}


def test_load_questions_rejects_score_levels_given_as_a_dict(tmp_path: Path) -> None:
    import pytest

    grill = _load_module()
    battery = tmp_path / "questions.json"
    bad = {"type": "score", "instructions": {"question": "How good?"}, "criteria": {"0": {"summary": "bad"}}}
    battery.write_text(json.dumps({"overall": bad}), encoding="utf-8")
    with pytest.raises(ValueError, match="overall: score criteria must be a list"):
        grill._load_questions(str(battery))


def _noul(text: str) -> dict:
    return {"type": "noul", "report_when": "true", "instructions": {"question": text}}


def test_run_battery_isolates_a_failing_question_and_keeps_the_rest(monkeypatch) -> None:
    grill = _load_module()
    calls: list[list[str]] = []

    def fake(_state, questions, **_kw):
        calls.append(list(questions))
        if "bad" in questions:
            raise grill.jev_transport.JevTransportError("Gateway 400", source="vercel")
        return {"answers": {qid: {"noul": 0.1} for qid in questions}}

    monkeypatch.setattr(grill.jev_transport, "evaluate", fake)
    questions = {"a": _noul("a?"), "bad": _noul("b?"), "c": _noul("c?"), "d": _noul("d?")}
    answers = grill._run_battery({"artifact": "x"}, questions, timeout=1)

    assert {k: v.get("noul") for k, v in answers.items() if "error" not in v} == {"a": 0.1, "c": 0.1, "d": 0.1}
    assert "Gateway 400" in answers["bad"]["error"]
    assert ["probe"] in calls  # a probe told a bad question apart from an outage


def _battery() -> dict:
    return {
        "n": _noul("n?"),
        "c": {
            "type": "choice",
            "report_choices": ["bad"],
            "instructions": {"question": "c?"},
            "criteria": {"ok": {"what": "fine"}, "bad": {"what": "not fine"}},
        },
        "s": {
            "type": "score",
            "instructions": {"question": "s?"},
            "criteria": [{"summary": "low", "signals": []}, {"summary": "high", "signals": []}],
        },
    }


def test_run_battery_marks_missing_and_malformed_answers_unanswered(monkeypatch, capsys) -> None:
    grill = _load_module()
    cases = {
        "missing": {},
        "noul_nan": {"n": {"noul": float("nan")}, "c": {"choice": "ok"}, "s": {"score": 0.5}},
        "noul_string": {"n": {"noul": "0.1"}, "c": {"choice": "ok"}, "s": {"score": 0.5}},
        "noul_out_of_range": {"n": {"noul": 4}, "c": {"choice": "ok"}, "s": {"score": 0.5}},
        "choice_not_offered": {"n": {"noul": 0.1}, "c": {"choice": "banana"}, "s": {"score": 0.5}},
        "score_off_scale": {"n": {"noul": 0.1}, "c": {"choice": "ok"}, "s": {"score": 9}},
        "answer_not_an_object": {"n": [0.1], "c": "ok", "s": 1},
    }
    for name, replied in cases.items():
        monkeypatch.setattr(
            grill.jev_transport, "evaluate", lambda _s, _q, replied=replied, **_kw: {"answers": replied}
        )
        answers = grill._run_battery({"artifact": "x"}, _battery(), timeout=1)
        unanswered = {qid for qid, a in answers.items() if "error" in a}
        assert unanswered, f"{name}: a bad reply was read as an answer"
        assert grill._print_report(answers, _battery(), "general", 0.7, True) == 2
    capsys.readouterr()
    clean = {"n": {"noul": 0.1}, "c": {"choice": "ok"}, "s": {"score": 0.5}}
    monkeypatch.setattr(grill.jev_transport, "evaluate", lambda _s, _q, **_kw: {"answers": clean})
    assert grill._run_battery({"artifact": "x"}, _battery(), timeout=1) == clean


def test_run_battery_ignores_answers_to_questions_it_did_not_ask(monkeypatch) -> None:
    grill = _load_module()
    reply = {"n": {"noul": 0.1}, "c": {"choice": "ok"}, "s": {"score": 0.5}, "extra": {"noul": 0.0}}
    monkeypatch.setattr(grill.jev_transport, "evaluate", lambda _s, _q, **_kw: {"answers": reply})
    answers = grill._run_battery({"artifact": "x"}, _battery(), timeout=1)
    assert set(answers) == {"n", "c", "s"}


def test_run_battery_raises_when_jev_is_down(monkeypatch) -> None:
    import pytest

    grill = _load_module()

    def down(_state, _questions, **_kw):
        raise grill.jev_transport.JevTransportError("Gateway 503", source="vercel")

    monkeypatch.setattr(grill.jev_transport, "evaluate", down)
    with pytest.raises(grill.jev_transport.JevTransportError):
        grill._run_battery({"artifact": "x"}, {"a": _noul("a?"), "b": _noul("b?")}, timeout=1)


def test_report_exits_2_and_lists_unanswered_questions(capsys) -> None:
    grill = _load_module()
    questions = {"a": _noul("a?"), "bad": _noul("b?")}
    answers = {"a": {"noul": 0.1}, "bad": {"type": "noul", "error": "Gateway 400"}}

    assert grill._print_report(answers, questions, "general", 0.7, True) == 2
    assert "UNANSWERED (1; unknown, not a pass)" in capsys.readouterr().out


def test_battery_batches_are_packed_by_tokens_not_count() -> None:
    grill = _load_module()
    state = {"artifact": "a" * 6000}  # ~1.5k tokens, resent with every batch
    questions = {f"risk_{i}": {"type": "noul", "instructions": "q" * 600} for i in range(30)}

    batches = grill._pack_batches(state, questions)

    assert [qid for batch in batches for qid in batch] == list(questions)
    for batch in batches:
        assert len(batch) <= grill.BATCH_SIZE
        assert grill._estimate_tokens(state, {q: questions[q] for q in batch}) <= grill.TARGET_REQUEST_TOKENS


def test_battery_refuses_artifact_too_large_for_one_question() -> None:
    import pytest

    grill = _load_module()
    state = {"artifact": "a" * (grill.TARGET_REQUEST_TOKENS * 4)}
    with pytest.raises(grill.RequestTooLarge):
        grill._pack_batches(state, {"risk_1": {"type": "noul", "instructions": "ok?"}})


def test_run_battery_sends_nothing_when_artifact_too_large(monkeypatch) -> None:
    import pytest

    grill = _load_module()
    sent: list[dict] = []
    monkeypatch.setattr(grill.jev_transport, "evaluate", lambda _s, q, **_kw: sent.append(q) or {"answers": {}})
    state = {"artifact": "a" * (grill.TARGET_REQUEST_TOKENS * 4)}
    with pytest.raises(grill.RequestTooLarge):
        grill._run_battery(state, {"risk_1": {"type": "noul", "instructions": "ok?"}}, timeout=1)
    assert sent == []


def test_load_questions_names_the_expected_shape_for_a_top_level_list(tmp_path: Path) -> None:
    grill = _load_module()
    battery = tmp_path / "questions.json"
    battery.write_text(json.dumps([{"type": "noul"}]), encoding="utf-8")

    with pytest.raises(ValueError, match=r"top level is a JSON list.*\{\"questions\": \{\"<id>\""):
        grill._load_questions(str(battery))


def test_report_header_labels_the_question_source(capsys: pytest.CaptureFixture[str]) -> None:
    grill = _load_module()
    q = {"type": "noul", "report_when": "false", "instructions": {"question": "Ok?"}}
    grill._print_report({"a": {"type": "noul", "noul": 0.9}}, {"a": q}, "plan", 0.7, True)
    grill._print_report({"a": {"type": "noul", "noul": 0.9}}, {"a": q}, "plan", 0.7, False)
    out = capsys.readouterr().out
    assert "(questions file)" in out and "(static fallback)" in out and "(generated)" not in out


def test_fallback_questions_pass_battery_validation_and_report_critical_blast_radius() -> None:
    grill = _load_module()
    assert grill._battery_problems(grill.FALLBACK_QUESTIONS) == []
    blast = grill.FALLBACK_QUESTIONS["r_blast_radius"]
    assert blast["report_choices"] == ["broad", "critical"]
    assert grill._is_high_signal(blast, {"choice": "critical", "confidence": 0.9}, 0.7) is True
    assert grill._is_high_signal(blast, {"choice": "isolated", "confidence": 0.95}, 0.7) is False


def test_battery_problems_rejects_report_choices_absent_from_criteria(tmp_path: Path) -> None:
    grill = _load_module()
    bad_choice = {
        "type": "choice",
        "report_choices": ["broad", "systemic"],
        "instructions": {"question": "What is the blast radius?"},
        "criteria": {
            "isolated": {"what": "one component"},
            "broad": {"what": "multiple services"},
            "critical": {"what": "platform outage"},
        },
    }
    problems = grill._battery_problems({"r_blast": bad_choice})
    assert len(problems) == 1
    assert "systemic" in problems[0] and "absent from criteria" in problems[0]

    battery = tmp_path / "bad_choice.json"
    battery.write_text(json.dumps({"questions": {"r_blast": bad_choice}}), encoding="utf-8")
    with pytest.raises(ValueError, match="systemic"):
        grill._load_questions(str(battery))

    good_choice = {**bad_choice, "report_choices": ["broad", "critical"]}
    assert grill._battery_problems({"r_blast": good_choice}) == []


def test_battery_problems_requires_report_choices_for_choice() -> None:
    grill = _load_module()
    missing_rc = {
        "type": "choice",
        "instructions": {"question": "Pick one?"},
        "criteria": {"a": {"what": "opt a"}, "b": {"what": "opt b"}},
    }
    problems = grill._battery_problems({"q_choice": missing_rc})
    assert len(problems) == 1
    assert "report_choices" in problems[0]


@pytest.mark.parametrize("source", ["unavailable", "run_budget"])
def test_run_battery_aborts_fatally_without_halving_or_probing(monkeypatch, source: str) -> None:
    grill = _load_module()
    calls: list[list[str]] = []

    def fail(_state, questions, **_kw):
        calls.append(list(questions))
        raise grill.jev_transport.JevTransportError(f"stopped ({source})", source=source)

    monkeypatch.setattr(grill.jev_transport, "evaluate", fail)
    questions = {"a": _noul("a?"), "b": _noul("b?"), "c": _noul("c?"), "d": _noul("d?")}
    answers = grill._run_battery({"artifact": "x"}, questions, timeout=1)

    assert len(calls) == 1  # no halving, no probe
    assert ["probe"] not in calls
    assert all("error" in answers[qid] for qid in questions)


def test_json_mode_exits_1_on_high_signal_findings_and_0_when_clean(monkeypatch, tmp_path: Path, capsys) -> None:
    import sys

    grill = _load_module()
    qfile = tmp_path / "qs.json"
    qfile.write_text(json.dumps({"questions": {"risk_1": _noul("Is there a risk?")}}), encoding="utf-8")

    monkeypatch.setattr(grill.jev_transport, "available", lambda: (True, "ok"))
    monkeypatch.setattr(grill.jev_transport, "evaluate", lambda _s, _q, **_kw: {"answers": {"risk_1": {"noul": 0.95}}})
    monkeypatch.setattr(sys, "argv", ["grill-decisions.py", "--text", "plan", "--questions-file", str(qfile), "--json"])
    with pytest.raises(SystemExit) as exc_info:
        grill.main()
    assert exc_info.value.code == 1
    capsys.readouterr()

    monkeypatch.setattr(grill.jev_transport, "evaluate", lambda _s, _q, **_kw: {"answers": {"risk_1": {"noul": 0.05}}})
    with pytest.raises(SystemExit) as exc_info2:
        grill.main()
    assert exc_info2.value.code == 0


def test_generation_prompt_targets_focused_clear_answer_slices() -> None:
    grill = _load_module()
    prompt = grill.GENERATION_SYSTEM_PROMPT
    lower = prompt.lower()
    assert "map, not the north star" in lower
    assert "90%" in prompt
    assert "5 to 12" in lower
    assert "clear-answer" in lower
    assert "between 20 and 50" not in lower


def test_report_frames_clean_and_completeness_as_map_signal(capsys: pytest.CaptureFixture[str]) -> None:
    grill = _load_module()
    questions = {
        "c_completeness": {
            "type": "score",
            "instructions": {"question": "How complete is the slice?"},
            "criteria": [
                {"summary": "Incomplete", "signals": ["missing steps"]},
                {"summary": "Partial", "signals": ["main path only"]},
                {"summary": "Mostly complete", "signals": ["minor gaps"]},
                {"summary": "Complete", "signals": ["all actionable"]},
            ],
        },
        "r_risk": _noul("Is there an unmitigated risk?"),
    }
    answers = {
        "c_completeness": {"score": 2.6, "legend": {"3": "Complete"}},
        "r_risk": {"noul": 0.1},
    }

    rc = grill._print_report(answers, questions, "plan", 0.7, True)
    out = capsys.readouterr().out
    assert rc == 0
    assert "map signal" in out.lower()
    assert "MAP SIGNAL (completeness): 2.6/3" in out
    assert "not ground truth" in out
    assert "OVERALL READINESS" not in out
    assert "artifact looks solid" not in out
