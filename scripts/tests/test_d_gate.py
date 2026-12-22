"""Tests for /d's one rule: scripts/d_gate.py and build-dispatch.py's /d mode.

Covers the intent receipt (written by jev_intent_align on every path, read by
build-dispatch with "router": "d"), that /d output is /do output plus the
router token, and the recorder's reading of current and historical markers.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
sys.path.insert(0, str(SCRIPTS))

import d_gate
import jev_intent_align

pytestmark = pytest.mark.usefixtures("use_public_index")


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    with patch("sys.exit"):
        spec.loader.exec_module(mod)
    return mod


bd = _load(SCRIPTS / "build-dispatch.py", "build_dispatch_d")
recorder = _load(REPO / "hooks" / "routing-decision-recorder.py", "routing_decision_recorder_d")

REQUEST = "fix the flaky test in pkg/api and nothing else"
INTENT = "Fix the flaky test in pkg/api; change nothing else."
ACCEPTANCE = "go test ./pkg/api -count=20 passes"


def _receipt(alignment: str = "aligned", *, request: str = REQUEST, intent: str = INTENT, phase="proposed", **extra):
    result = {"alignment": alignment, "issues": extra.pop("issues", []), **extra}
    return d_gate.write_receipt(request, intent, result, phase)


def _decision(**overrides) -> dict:
    decision = {
        "router": "d",
        "execution": "main",
        "skill": "programming",
        "complexity": "medium",
        "task_spec": {"request_verbatim": REQUEST, "intent": INTENT, "acceptance": ACCEPTANCE},
    }
    decision.update(overrides)
    return decision


def _preamble(decision: dict) -> str:
    return bd.build_preamble(decision, gather=False)


# ------------------------------------------------------------------ receipts


def test_receipt_holds_hashes_only_and_is_owner_only() -> None:
    path = _receipt()
    assert path is not None and path.is_file()
    body = path.read_text(encoding="utf-8")
    assert REQUEST not in body and INTENT not in body
    if os.name != "nt":
        assert oct(path.stat().st_mode & 0o777) == "0o600"


def test_missing_receipt_names_the_command_to_run() -> None:
    problem = d_gate.check_receipt({"request_verbatim": REQUEST, "intent": INTENT})
    assert problem and "jev-intent-align.py" in problem and "--proposed-intent-file" in problem


def test_trailing_newline_in_the_request_file_still_matches() -> None:
    _receipt(request=REQUEST + "\n")
    assert d_gate.check_receipt({"request_verbatim": REQUEST, "intent": INTENT}) is None


def test_receipt_for_another_intent_is_refused() -> None:
    _receipt(intent="Rewrite the whole api package.")
    problem = d_gate.check_receipt({"request_verbatim": REQUEST, "intent": INTENT})
    assert problem and "different intent" in problem


def test_baseline_receipt_is_refused() -> None:
    _receipt(phase="baseline")
    assert "proposed-intent-file" in d_gate.check_receipt({"request_verbatim": REQUEST, "intent": INTENT})


def test_stale_receipt_is_refused() -> None:
    _receipt()
    later = time.time() + d_gate.RECEIPT_MAX_AGE_S + 5
    assert "older than 6 hours" in d_gate.check_receipt({"request_verbatim": REQUEST, "intent": INTENT}, now=later)


@pytest.mark.parametrize("alignment", ["unavailable", "error", "aligned"])
def test_fail_open_and_aligned_receipts_allow_execution(alignment: str) -> None:
    _receipt(alignment)
    assert d_gate.check_receipt({"request_verbatim": REQUEST, "intent": INTENT}) is None


def test_clarification_stops_until_the_answer_is_recorded() -> None:
    _receipt("review", clarification_needed=True)
    spec = {"request_verbatim": REQUEST, "intent": INTENT}
    assert "Ask the user" in d_gate.check_receipt(spec)
    assert d_gate.check_receipt({**spec, "clarification": "only pkg/api"}) is None


def test_review_needs_the_issues_carried_into_gaps() -> None:
    _receipt("review", issues=["proposed intent drops material scope"])
    spec = {"request_verbatim": REQUEST, "intent": INTENT}
    problem = d_gate.check_receipt(spec)
    assert "task_spec.gaps" in problem and "drops material scope" in problem
    assert d_gate.check_receipt({**spec, "gaps": "scope: confirm pkg/api only"}) is None


def test_intent_align_writes_a_receipt_even_when_jev_is_unavailable() -> None:
    result = jev_intent_align.evaluate_alignment(REQUEST, {"skill": "programming"}, INTENT)
    assert result["alignment"] == "unavailable"
    assert d_gate.check_receipt({"request_verbatim": REQUEST, "intent": INTENT}) is None


def test_session_scoping_isolates_receipts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "session-a")
    monkeypatch.delenv("JEV_SESSION_ID", raising=False)
    _receipt()
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "session-b")
    assert d_gate.check_receipt({"request_verbatim": REQUEST, "intent": INTENT}) is not None


# ------------------------------------------------------------------ build-dispatch /d mode


def test_d_route_without_receipt_is_refused_with_the_command() -> None:
    with pytest.raises(bd.InputError, match=r"jev-intent-align\.py"):
        _preamble(_decision())


def test_d_trivial_goes_through_the_gate() -> None:
    _receipt()
    out = _preamble(_decision(skill="-", complexity="trivial"))
    assert out.startswith("[do-route] agent=main skill=- complexity=trivial") and "router=d exec=main" in out
    assert "intent=skipped" not in out


@pytest.mark.parametrize("request_text", ["what is 2+2", "thanks", "push my changes and open a PR", ""])
def test_d_trivial_never_skips_the_intent_validator(request_text: str) -> None:
    """Every /d route runs the intent check, Trivial included."""
    trivial = {"router": "d", "skill": "-", "complexity": "trivial", "task_spec": {"request_verbatim": request_text}}
    with pytest.raises(bd.InputError, match=r"jev-intent-align\.py|task_spec\.intent|request_verbatim"):
        _preamble(trivial)


_WORKER = {"execution": "dispatch", "model": "opus"}


@pytest.mark.parametrize(
    "overrides",
    [
        {"complexity": "trivial", "skill": "-"},
        {"complexity": "simple"},
        {"complexity": "medium"},
        {"complexity": "complex", "pipeline": "systematic-refactoring", "stack": ["testing"]},
        {"stack": ["local-only"]},
        {"verify_cmd": "true", "write_scope": ["scripts/**"]},
        _WORKER,
        {**_WORKER, "execution": None, "complexity": "simple"},
        {**_WORKER, "flags": {"worktree": True}},
    ],
)
def test_d_output_is_do_output_plus_the_router_token(overrides: dict) -> None:
    """After the receipt, /d is /do: no extra gate, default, or text."""
    _receipt()
    decision = {k: v for k, v in _decision(**overrides).items() if v is not None}
    do_decision = {k: v for k, v in decision.items() if k != "router"}
    out = _preamble(decision)
    assert " router=d" in out.splitlines()[0]
    assert out.replace(" router=d", "", 1) == _preamble(do_decision)


def test_clarification_answer_reaches_the_worker() -> None:
    _receipt("review", clarification_needed=True)
    spec = {"request_verbatim": REQUEST, "intent": INTENT, "clarification": "only pkg/api, not pkg/web"}
    assert "only pkg/api, not pkg/web" in _preamble(_decision(**_WORKER, task_spec=spec))


def test_do_output_carries_no_router_token() -> None:
    out = _preamble({"execution": "main", "skill": "programming", "complexity": "simple"})
    assert "router=" not in out and "reason=" not in out.splitlines()[0]


def test_unknown_router_is_an_input_error() -> None:
    with pytest.raises(bd.InputError, match="router"):
        _preamble(_decision(router="x"))


def test_cli_refusal_exits_2_with_the_instruction_on_stderr(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "build-dispatch.py"), "--json", json.dumps(_decision()), "--no-record"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 2 and proc.stdout == ""
    assert "jev-intent-align.py" in proc.stderr


# ------------------------------------------------------------------ recorder round trip


def test_recorder_reads_the_router_token() -> None:
    _receipt()
    marker = _preamble(_decision(**_WORKER)).splitlines()[0]
    assert recorder.parse_router(marker) == "d"
    assert recorder.parse_dispatch_reason(marker) is None
    assert recorder.parse_do_route_marker(marker) == ("general-purpose", "programming")
    do_marker = "[do-route] agent=main skill=programming complexity=simple model=inherit health=- exec=main"
    assert recorder.parse_router(do_marker) == "do"
    assert recorder.parse_router("[do-route] agent=main skill=x\nprose router=d") == "do"


def test_recorder_reads_historical_d_tokens() -> None:
    marker = "[do-route] agent=main skill=x complexity=medium verify=required router=d exec=main"
    assert recorder.parse_d_flags(marker) == ["verify=required"]
    assert recorder.parse_d_flags("[do-route] agent=main skill=x exec=main") is None
    assert recorder.parse_dispatch_reason("[do-route] agent=general-purpose reason=context-budget router=d") == (
        "context-budget"
    )


def test_router_metrics_counts_verifier_followthrough() -> None:
    metrics = _load(SCRIPTS / "router-metrics.py", "router_metrics_d")
    row = {"session": "s", "router": "d", "agent": "main", "skill": "x", "pipeline": None, "dispatch_reason": None}
    rows = [
        {**row, "ts": 1.0, "d_flags": ["verify=required"]},
        {**row, "ts": 2.0, "agent": "general-purpose", "dispatch_reason": "verifier", "d_flags": []},
        {**row, "ts": 3.0, "session": "t", "d_flags": ["verify=required"]},
    ]
    out = metrics.summarize(rows, {})["d"]
    assert out["verify"] == {"required": 2, "verified": 1, "rate": metrics._rate(1, 2)}
    assert "intent_skipped_rate" not in out


# ------------------------------------------------------------------ receipt edge cases


def test_record_main_thread_route_uses_jev_session_id_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    monkeypatch.delenv("CLAUDE_SESSION_ID", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_SESSION_ID", raising=False)
    monkeypatch.setenv("JEV_SESSION_ID", "jev-fallback-sess")
    captured: dict[str, object] = {}

    def fake_run(_cmd, **kwargs):
        captured["event"] = json.loads(kwargs["input"])

    monkeypatch.setattr(bd.subprocess, "run", fake_run)
    ok = bd.record_main_thread_route("[do-route] agent=main skill=programming exec=main", _decision())
    assert ok is True
    assert captured["event"]["session_id"] == "jev-fallback-sess"


def test_receipt_dir_falls_back_when_os_getuid_is_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(d_gate.RECEIPT_DIR_ENV, raising=False)
    monkeypatch.delattr(d_gate.os, "getuid", raising=False)
    monkeypatch.setenv("USERNAME", "win dev")
    p = d_gate.receipt_dir()
    assert "vexjoy-d-receipts-win_dev" in p.parts

    monkeypatch.delenv("USERNAME", raising=False)
    monkeypatch.delenv("USER", raising=False)
    p_default = d_gate.receipt_dir()
    assert "vexjoy-d-receipts-user" in p_default.parts


def test_check_receipt_handles_corrupt_timestamp(tmp_path: Path) -> None:
    path = d_gate.receipt_path(REQUEST)
    path.parent.mkdir(parents=True, exist_ok=True)
    for bad_ts in ("not-a-float", ["bad"], {"ts": 1}):
        path.write_text(json.dumps({"ts": bad_ts, "phase": "proposed"}), encoding="utf-8")
        err = d_gate.check_receipt({"request_verbatim": REQUEST, "intent": INTENT})
        assert err is not None
        assert "unreadable" in err


def test_write_receipt_atomic_mkstemp_leaves_no_tmp() -> None:
    p = d_gate.write_receipt(REQUEST, INTENT, {"alignment": "pass"}, "proposed")
    assert p is not None and p.is_file()
    assert list(p.parent.glob("*.tmp")) == []


def test_antigravity_conversation_id_isolates_receipts(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("JEV_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID", "ANTIGRAVITY_SESSION_ID"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "conv-agy-1")
    _receipt()
    assert d_gate.check_receipt({"request_verbatim": REQUEST, "intent": INTENT}) is None
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "conv-agy-2")
    assert d_gate.check_receipt({"request_verbatim": REQUEST, "intent": INTENT}) is not None
