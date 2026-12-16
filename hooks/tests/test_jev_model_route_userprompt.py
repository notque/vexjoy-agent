"""Subprocess and unit tests for hooks/jev-model-route-userprompt.py."""

from __future__ import annotations

import importlib.util
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOK_PATH = REPO_ROOT / "hooks" / "jev-model-route-userprompt.py"
HOOKS_TESTS = REPO_ROOT / "hooks" / "tests"
if str(HOOKS_TESTS) not in sys.path:
    sys.path.insert(0, str(HOOKS_TESTS))

from test_hook_output_contract import contract_violations


def _load_hook_module():
    spec = importlib.util.spec_from_file_location("jev_model_route_userprompt", HOOK_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    mod.__name__ = "jev_model_route_userprompt"
    spec.loader.exec_module(mod)
    return mod


hook = _load_hook_module()


def _isolated_env(tmp_path: Path, **extra: str) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in {
            "AI_GATEWAY_API_KEY",
            "TYPESAFE_API_KEY",
            "JEV_TRANSPORT",
            "JEV_MODEL_ROUTE_USERPROMPT_BYPASS",
            "JEV_ROUTE_INJECTOR_USERPROMPT_BYPASS",
            "VEXJOY_MODEL_ROUTING_MODE",
            "VEXJOY_MODEL_ROUTING_SYNC",
        }
    }
    env["HOME"] = str(tmp_path / "home")
    env["VEXJOY_MODEL_ROUTING_STATE_DIR"] = str(tmp_path / "state")
    env["CLAUDE_LEARNING_DIR"] = str(tmp_path / "learning")
    env["JEV_STATE_DIR"] = str(tmp_path / "jev_state")
    Path(env["HOME"]).mkdir(parents=True, exist_ok=True)
    env.update(extra)
    return env


def _run_hook(payload: dict[str, Any] | str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    stdin_text = payload if isinstance(payload, str) else json.dumps(payload)
    return subprocess.run(
        [sys.executable, str(HOOK_PATH)],
        input=stdin_text,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
        env=env,
    )


def _ok_classification(
    *,
    choice: str = "lookup",
    settled: bool = True,
    margin: float = 22.0,
    oe_score: float = 0.2,
    oe_label: str = "closed_specified",
    policy: str = "low-risk",
    model: str = "haiku",
    effort: str = "low",
    task_shift: dict[str, Any] | None = None,
    suggest_reroute: bool = False,
    reroute_reason: str | None = None,
    advisory_tier: str | None = None,
) -> dict[str, Any]:
    return {
        "status": "ok",
        "available": True,
        "source": "vercel-ai-gateway",
        "model": "typesafe-ai/jev-1.14.0",
        "questions_version": "model-routing-v1",
        "provider": "anthropic",
        "session_id": "sess-1",
        "turn_index": 1,
        "request_hash": "1234567890abcdef",
        "prev_request_hash": None,
        "task_type": {
            "choice": choice,
            "probabilities": {choice: 0.9, "bugfix": 0.1},
            "confidence": 0.92,
            "margin": margin,
            "settled": settled,
        },
        "open_endedness": {
            "score": oe_score,
            "level": 0,
            "label": oe_label,
            "probabilities": {"0": 0.9, "1": 0.1},
            "confidence": 0.9,
        },
        "task_shift": task_shift,
        "recommendation": {
            "recommended_policy": policy,
            "recommended_model": model,
            "recommended_effort": effort,
            "advisory_tier": advisory_tier,
            "shift_detected": task_shift is not None and task_shift.get("score", 0) >= 1.5,
            "suggest_reroute": suggest_reroute,
            "reroute_reason": reroute_reason,
            "reason": "settled_closed_lookup",
        },
        "latency_ms": 12.5,
        "usage": None,
        "transport_retry": None,
        "reason": None,
    }


class TestSubprocessModesAndFailOpen:
    """Subprocess tests with isolated state, learning, and Jev dirs."""

    def test_bypass_exits_silently(self, tmp_path: Path) -> None:
        env = _isolated_env(tmp_path, JEV_MODEL_ROUTE_USERPROMPT_BYPASS="1")
        proc = _run_hook({"prompt": "Fix the bug", "session_id": "s1"}, env)
        assert proc.returncode == 0
        assert proc.stdout == ""
        assert not (tmp_path / "state").exists()
        assert contract_violations("UserPromptSubmit", proc.stdout) == []

    def test_off_mode_exits_silently(self, tmp_path: Path) -> None:
        env = _isolated_env(tmp_path, VEXJOY_MODEL_ROUTING_MODE="off")
        proc = _run_hook({"prompt": "Fix the bug", "session_id": "s1"}, env)
        assert proc.returncode == 0
        assert proc.stdout == ""
        assert not (tmp_path / "state").exists()
        assert contract_violations("UserPromptSubmit", proc.stdout) == []

    def test_unset_mode_defaults_to_off(self, tmp_path: Path) -> None:
        env = _isolated_env(tmp_path)
        proc = _run_hook({"prompt": "Fix the bug", "session_id": "s1"}, env)
        assert proc.returncode == 0
        assert proc.stdout == ""
        assert not (tmp_path / "state").exists()

    def test_jev_unavailable_fast_fail_open_updates_state_and_redacts_secrets(self, tmp_path: Path) -> None:
        env = _isolated_env(tmp_path, VEXJOY_MODEL_ROUTING_MODE="observe")
        secret_tok = "ghp_" + "a1b2c3d4" * 4 + "6789"
        prompt1 = f"Debug auth with token {secret_tok} in login.py"
        proc1 = _run_hook({"prompt": prompt1, "session_id": "sess-sec"}, env)
        assert proc1.returncode == 0
        assert contract_violations("UserPromptSubmit", proc1.stdout) == []
        out1 = json.loads(proc1.stdout)
        assert "additionalContext" not in out1["hookSpecificOutput"]

        state_file = tmp_path / "state" / "turn-state-sess-sec.json"
        assert state_file.is_file()
        assert stat.S_IMODE(state_file.stat().st_mode) == 0o600
        state1 = json.loads(state_file.read_text(encoding="utf-8"))
        assert state1["turn_index"] == 1
        assert secret_tok not in state1["last_human_message"]
        assert "<redacted:github:" in state1["last_human_message"]

        # Turn 2 advances turn_index and updates last_human_message even while Jev is unavailable.
        proc2 = _run_hook({"prompt": "Now design the full RBAC overhaul", "session_id": "sess-sec"}, env)
        assert proc2.returncode == 0
        state2 = json.loads(state_file.read_text(encoding="utf-8"))
        assert state2["turn_index"] == 2
        assert state2["last_human_message"] == "Now design the full RBAC overhaul"

        # Privacy-bounded JSONL telemetry exists, is 0600, and contains zero raw prompts or secrets.
        telem = tmp_path / "learning" / "model-routing-signals.jsonl"
        assert telem.is_file()
        assert stat.S_IMODE(telem.stat().st_mode) == 0o600
        raw_telem = telem.read_text(encoding="utf-8")
        assert secret_tok not in raw_telem
        assert "Now design the full RBAC overhaul" not in raw_telem
        lines = [json.loads(line) for line in raw_telem.splitlines() if line.strip()]
        assert len(lines) == 2
        assert lines[0]["status"] == "unavailable"
        assert lines[0]["turn_index"] == 1
        assert lines[1]["turn_index"] == 2
        assert len(lines[1]["request_hash"]) == 16
        assert len(lines[1]["prev_request_hash"]) == 16

    def test_trivially_skippable_prompt_preserves_prior_state(self, tmp_path: Path) -> None:
        env = _isolated_env(tmp_path, VEXJOY_MODEL_ROUTING_MODE="observe")
        _run_hook({"prompt": "Investigate cache misses", "session_id": "sess-skip"}, env)
        proc_skip = _run_hook({"prompt": "/status", "session_id": "sess-skip"}, env)
        assert proc_skip.returncode == 0
        assert contract_violations("UserPromptSubmit", proc_skip.stdout) == []

        state_file = tmp_path / "state" / "turn-state-sess-skip.json"
        state = json.loads(state_file.read_text(encoding="utf-8"))
        assert state["turn_index"] == 1
        assert state["last_human_message"] == "Investigate cache misses"

    def test_malformed_stdin_fails_open_with_valid_contract(self, tmp_path: Path) -> None:
        env = _isolated_env(tmp_path)
        proc = _run_hook("{not-json", env)
        assert proc.returncode == 0
        assert contract_violations("UserPromptSubmit", proc.stdout) == []


class TestObserveAndInjectModes:
    """In-process tests mocking classify_turn to verify observe vs inject and multi-turn tracking."""

    def test_observe_mode_emits_empty_output_and_logs_telemetry(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_MODE", "observe")
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_SYNC", "1")
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_STATE_DIR", str(tmp_path / "state"))
        monkeypatch.setenv("CLAUDE_LEARNING_DIR", str(tmp_path / "learning"))
        monkeypatch.delenv("JEV_MODEL_ROUTE_USERPROMPT_BYPASS", raising=False)

        with (
            patch.object(hook, "read_stdin", return_value=json.dumps({"prompt": "Find auth.py", "session_id": "obs1"})),
            patch("jev_model_routing.classify_turn", return_value=_ok_classification()) as mock_classify,
            pytest.raises(SystemExit) as exc,
        ):
            hook.main()
        assert exc.value.code == 0
        mock_classify.assert_called_once()
        stdout = capsys.readouterr().out
        assert contract_violations("UserPromptSubmit", stdout) == []
        parsed = json.loads(stdout)
        assert "additionalContext" not in parsed["hookSpecificOutput"]
        telem = tmp_path / "learning" / "model-routing-signals.jsonl"
        assert telem.is_file()
        rows = [json.loads(line) for line in telem.read_text(encoding="utf-8").splitlines() if line.strip()]
        assert len(rows) == 1
        assert rows[0]["status"] == "ok"

    def test_inject_mode_emits_compact_context_and_threads_previous_turn(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_MODE", "inject")
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_STATE_DIR", str(tmp_path / "state"))
        monkeypatch.setenv("CLAUDE_LEARNING_DIR", str(tmp_path / "learning"))
        monkeypatch.delenv("JEV_MODEL_ROUTE_USERPROMPT_BYPASS", raising=False)

        calls: list[dict[str, Any]] = []

        def fake_classify(current_message: str, **kwargs: Any) -> dict[str, Any]:
            calls.append({"current_message": current_message, **kwargs})
            if len(calls) == 1:
                return _ok_classification()
            return _ok_classification(
                choice="design",
                oe_score=2.6,
                oe_label="highly_open_ended",
                policy="standard",
                model="opus",
                effort="medium",
                task_shift={"score": 2.2, "level": 2, "label": "phase_shift", "confidence": 0.85},
                suggest_reroute=True,
                reroute_reason="mid-thread shift (policy:low-risk->standard); prefer natural break",
                advisory_tier="fable_candidate",
            )

        # Turn 1
        with (
            patch.object(
                hook,
                "read_stdin",
                return_value=json.dumps({"prompt": "Where is score_level defined?", "session_id": "inj1"}),
            ),
            patch("jev_model_routing.classify_turn", side_effect=fake_classify),
            pytest.raises(SystemExit) as exc1,
        ):
            hook.main()
        assert exc1.value.code == 0
        out1 = capsys.readouterr().out
        assert contract_violations("UserPromptSubmit", out1) == []
        ctx1 = json.loads(out1)["hookSpecificOutput"]["additionalContext"]
        assert "[jev-model-routing]" in ctx1
        assert "task_type=lookup(" in ctx1
        assert "recommended_policy=low-risk(haiku/low)" in ctx1
        assert "suggest_reroute=false" in ctx1

        # Turn 2 receives turn 1's message and compact routing summary
        with (
            patch.object(
                hook,
                "read_stdin",
                return_value=json.dumps({"prompt": "Now architect a new routing layer", "session_id": "inj1"}),
            ),
            patch("jev_model_routing.classify_turn", side_effect=fake_classify),
            pytest.raises(SystemExit) as exc2,
        ):
            hook.main()
        assert exc2.value.code == 0
        out2 = capsys.readouterr().out
        assert contract_violations("UserPromptSubmit", out2) == []
        ctx2 = json.loads(out2)["hookSpecificOutput"]["additionalContext"]
        assert "task_type=design(" in ctx2
        assert "task_shift=phase_shift(2.2)" in ctx2
        assert "suggest_reroute=true" in ctx2
        assert "advisory_tier=fable_candidate" in ctx2

        assert calls[1]["previous_message"] == "Where is score_level defined?"
        assert calls[1]["previous_routing"] == {
            "task_type": "lookup",
            "open_endedness_label": "closed_specified",
            "recommended_policy": "low-risk",
        }
        assert calls[1]["turn_index"] == 2

    def test_inject_mode_suppresses_injection_when_jev_unavailable(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_MODE", "inject")
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_STATE_DIR", str(tmp_path / "state"))
        monkeypatch.setenv("CLAUDE_LEARNING_DIR", str(tmp_path / "learning"))
        monkeypatch.delenv("JEV_MODEL_ROUTE_USERPROMPT_BYPASS", raising=False)

        unavail = _ok_classification()
        unavail["status"] = "unavailable"
        unavail["available"] = False

        with (
            patch.object(hook, "read_stdin", return_value=json.dumps({"prompt": "Fix crash", "session_id": "inj2"})),
            patch("jev_model_routing.classify_turn", return_value=unavail),
            pytest.raises(SystemExit) as exc,
        ):
            hook.main()
        assert exc.value.code == 0
        out = capsys.readouterr().out
        assert contract_violations("UserPromptSubmit", out) == []
        assert "additionalContext" not in json.loads(out)["hookSpecificOutput"]


class TestWakeupDedupAsyncAndSlashDDedup:
    """Tests for duplicate-prompt dedup, wakeup filtering, async observe, sync override, and /d dedup."""

    def test_duplicate_prompt_dedup_preserves_state_and_skips_jev(self, tmp_path: Path) -> None:
        env = _isolated_env(tmp_path, VEXJOY_MODEL_ROUTING_MODE="observe")
        proc1 = _run_hook({"prompt": "Inspect auth.py", "session_id": "sess-dup"}, env)
        assert proc1.returncode == 0
        proc2 = _run_hook({"prompt": "Refactor auth.py", "session_id": "sess-dup"}, env)
        assert proc2.returncode == 0
        # Re-delivering the exact same prompt (Antigravity wakeup) must be a no-op.
        proc3 = _run_hook({"prompt": "Refactor auth.py", "session_id": "sess-dup"}, env)
        assert proc3.returncode == 0
        assert contract_violations("UserPromptSubmit", proc3.stdout) == []

        state_file = tmp_path / "state" / "turn-state-sess-dup.json"
        state = json.loads(state_file.read_text(encoding="utf-8"))
        assert state["turn_index"] == 2
        assert state["last_human_message"] == "Refactor auth.py"
        assert state["previous_human_message"] == "Inspect auth.py"
        assert state["last_request_hash"] == hook._request_hash("Refactor auth.py")

        telem = tmp_path / "learning" / "model-routing-signals.jsonl"
        rows = [json.loads(line) for line in telem.read_text(encoding="utf-8").splitlines() if line.strip()]
        assert len(rows) == 2

    def test_duplicate_prompt_dedup_in_inject_mode_skips_classify(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_MODE", "inject")
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_STATE_DIR", str(tmp_path / "state"))
        monkeypatch.setenv("CLAUDE_LEARNING_DIR", str(tmp_path / "learning"))
        monkeypatch.delenv("JEV_MODEL_ROUTE_USERPROMPT_BYPASS", raising=False)

        with (
            patch.object(
                hook, "read_stdin", return_value=json.dumps({"prompt": "Find login.py", "session_id": "dup-i"})
            ),
            patch("jev_model_routing.classify_turn", return_value=_ok_classification()) as mock_classify,
            pytest.raises(SystemExit),
        ):
            hook.main()
        assert mock_classify.call_count == 1
        capsys.readouterr()

        # Second identical delivery does not invoke classify_turn again and emits empty output.
        with (
            patch.object(
                hook, "read_stdin", return_value=json.dumps({"prompt": "Find login.py", "session_id": "dup-i"})
            ),
            patch("jev_model_routing.classify_turn", return_value=_ok_classification()) as mock_classify2,
            pytest.raises(SystemExit) as exc2,
        ):
            hook.main()
        assert exc2.value.code == 0
        mock_classify2.assert_not_called()
        out2 = capsys.readouterr().out
        assert contract_violations("UserPromptSubmit", out2) == []
        assert "additionalContext" not in json.loads(out2)["hookSpecificOutput"]

    @pytest.mark.parametrize(
        "payload",
        [
            {"prompt": "[Message] timestamp=2026-12-01T08:42:46Z sender=abc content=done", "session_id": "wk1"},
            {"prompt": "[Task completed] background worker exited 0", "session_id": "wk1"},
            {"prompt": "<SYSTEM_MESSAGE>\nHook output\n</SYSTEM_MESSAGE>", "session_id": "wk1"},
            {"prompt": "Real prompt text", "is_wakeup": True, "session_id": "wk1"},
            {"prompt": "Real prompt text", "invocationReason": "background_task", "session_id": "wk1"},
        ],
    )
    def test_non_human_wakeup_is_skipped_without_touching_state(
        self,
        tmp_path: Path,
        payload: dict[str, Any],
    ) -> None:
        env = _isolated_env(tmp_path, VEXJOY_MODEL_ROUTING_MODE="observe")
        proc = _run_hook(payload, env)
        assert proc.returncode == 0
        assert contract_violations("UserPromptSubmit", proc.stdout) == []
        assert not (tmp_path / "state" / "turn-state-wk1.json").exists()
        assert not (tmp_path / "learning" / "model-routing-signals.jsonl").exists()

    def test_async_observe_spawns_bg_worker_and_returns_immediately(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_MODE", "observe")
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_STATE_DIR", str(tmp_path / "state"))
        monkeypatch.setenv("CLAUDE_LEARNING_DIR", str(tmp_path / "learning"))
        monkeypatch.delenv("VEXJOY_MODEL_ROUTING_SYNC", raising=False)
        monkeypatch.delenv("JEV_MODEL_ROUTE_USERPROMPT_BYPASS", raising=False)

        captured_popen: dict[str, Any] = {}

        def fake_popen(argv: list[str], **kwargs: Any) -> Any:
            captured_popen["argv"] = argv
            captured_popen["kwargs"] = kwargs
            payload_path = Path(argv[argv.index("--bg-classify") + 1])
            captured_popen["payload_path"] = payload_path
            captured_popen["payload_mode"] = stat.S_IMODE(payload_path.stat().st_mode)
            captured_popen["payload"] = json.loads(payload_path.read_text(encoding="utf-8"))
            return object()

        with (
            patch.object(
                hook, "read_stdin", return_value=json.dumps({"prompt": "Inspect cache.py", "session_id": "bg1"})
            ),
            patch.object(hook, "_is_jev_available", return_value=True),
            patch.object(hook.subprocess, "Popen", side_effect=fake_popen),
            patch("jev_model_routing.classify_turn") as mock_classify,
            pytest.raises(SystemExit) as exc,
        ):
            hook.main()

        assert exc.value.code == 0
        mock_classify.assert_not_called()
        out = capsys.readouterr().out
        assert contract_violations("UserPromptSubmit", out) == []
        assert "additionalContext" not in json.loads(out)["hookSpecificOutput"]

        # State was updated synchronously before spawning the background worker.
        state = json.loads((tmp_path / "state" / "turn-state-bg1.json").read_text(encoding="utf-8"))
        assert state["turn_index"] == 1
        assert state["last_human_message"] == "Inspect cache.py"
        assert state["last_request_hash"] == hook._request_hash("Inspect cache.py")
        assert state["last_routing"] is None

        # Verify detached Popen invocation and private 0600 payload file.
        assert "--bg-classify" in captured_popen["argv"]
        assert captured_popen["kwargs"]["start_new_session"] is True
        assert captured_popen["kwargs"]["stdin"] is subprocess.DEVNULL
        assert captured_popen["kwargs"]["stdout"] is subprocess.DEVNULL
        assert captured_popen["kwargs"]["stderr"] is subprocess.DEVNULL
        assert captured_popen["payload_mode"] == 0o600
        assert captured_popen["payload"]["prompt"] == "Inspect cache.py"
        assert captured_popen["payload"]["turn_index"] == 1
        assert captured_popen["payload"]["session_id"] == "bg1"

        # Now execute the background worker and verify cleanup, telemetry, and last_routing update.
        with patch("jev_model_routing.classify_turn", return_value=_ok_classification()) as mock_bg_classify:
            hook._run_bg_classify(str(captured_popen["payload_path"]))

        mock_bg_classify.assert_called_once()
        assert not captured_popen["payload_path"].exists()
        updated_state = json.loads((tmp_path / "state" / "turn-state-bg1.json").read_text(encoding="utf-8"))
        assert updated_state["last_routing"] == {
            "task_type": "lookup",
            "open_endedness_label": "closed_specified",
            "recommended_policy": "low-risk",
        }
        rows = [
            json.loads(line)
            for line in (tmp_path / "learning" / "model-routing-signals.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert len(rows) == 1
        assert rows[0]["turn_index"] == 1
        assert rows[0]["status"] == "ok"

    def test_bg_classify_does_not_clobber_newer_turn_routing(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_STATE_DIR", str(tmp_path / "state"))
        monkeypatch.setenv("CLAUDE_LEARNING_DIR", str(tmp_path / "learning"))
        monkeypatch.delenv("JEV_MODEL_ROUTE_USERPROMPT_BYPASS", raising=False)

        # Advance state to turn 2 before turn 1's background worker finishes.
        hook._claim_turn_state("race1", "Turn 1", hook._request_hash("Turn 1"))
        hook._claim_turn_state("race1", "Turn 2", hook._request_hash("Turn 2"))
        hook.update_last_routing(
            "race1",
            turn_index=2,
            routing_summary={
                "task_type": "design",
                "open_endedness_label": "highly_open_ended",
                "recommended_policy": "standard",
            },
        )

        payload_file = tmp_path / "state" / "bg-stale.json"
        payload_file.write_text(
            json.dumps(
                {
                    "prompt": "Turn 1",
                    "previous_message": None,
                    "previous_routing": None,
                    "cwd": None,
                    "provider": "anthropic",
                    "session_id": "race1",
                    "turn_index": 1,
                    "mode": "observe",
                }
            ),
            encoding="utf-8",
        )
        with patch("jev_model_routing.classify_turn", return_value=_ok_classification()):
            hook._run_bg_classify(str(payload_file))

        assert not payload_file.exists()
        state = json.loads((tmp_path / "state" / "turn-state-race1.json").read_text(encoding="utf-8"))
        assert state["turn_index"] == 2
        assert state["last_routing"]["task_type"] == "design"

    def test_bg_classify_cli_subprocess_deletes_temp_file(self, tmp_path: Path) -> None:
        env = _isolated_env(tmp_path, VEXJOY_MODEL_ROUTING_MODE="observe")
        state_dir = tmp_path / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        payload_file = state_dir / "bg-cli.json"
        payload_file.write_text(
            json.dumps(
                {
                    "prompt": "Check logging.py",
                    "previous_message": None,
                    "previous_routing": None,
                    "cwd": str(tmp_path),
                    "provider": "anthropic",
                    "session_id": "bg-cli",
                    "turn_index": 1,
                    "mode": "observe",
                }
            ),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [sys.executable, str(HOOK_PATH), "--bg-classify", str(payload_file)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            env=env,
        )
        assert proc.returncode == 0
        assert proc.stdout == ""
        assert not payload_file.exists()
        telem = tmp_path / "learning" / "model-routing-signals.jsonl"
        assert telem.is_file()

    def test_observe_does_not_spawn_bg_worker_when_jev_unavailable(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_MODE", "observe")
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_STATE_DIR", str(tmp_path / "state"))
        monkeypatch.setenv("CLAUDE_LEARNING_DIR", str(tmp_path / "learning"))
        monkeypatch.delenv("VEXJOY_MODEL_ROUTING_SYNC", raising=False)
        monkeypatch.delenv("JEV_MODEL_ROUTE_USERPROMPT_BYPASS", raising=False)

        with (
            patch.object(
                hook, "read_stdin", return_value=json.dumps({"prompt": "Inspect app.py", "session_id": "no-bg"})
            ),
            patch.object(hook, "_is_jev_available", return_value=False),
            patch.object(hook.subprocess, "Popen") as mock_popen,
            patch("jev_model_routing.classify_turn", return_value={"status": "unavailable", "available": False}),
            pytest.raises(SystemExit) as exc,
        ):
            hook.main()
        assert exc.value.code == 0
        mock_popen.assert_not_called()

    def test_slash_d_dedup_updates_state_without_calling_jev_in_observe_mode(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_MODE", "observe")
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_STATE_DIR", str(tmp_path / "state"))
        monkeypatch.setenv("CLAUDE_LEARNING_DIR", str(tmp_path / "learning"))
        monkeypatch.delenv("JEV_ROUTE_INJECTOR_USERPROMPT_BYPASS", raising=False)
        monkeypatch.delenv("JEV_MODEL_ROUTE_USERPROMPT_BYPASS", raising=False)
        monkeypatch.delenv("VEXJOY_MODEL_ROUTING_SYNC", raising=False)

        # Seed turn 1
        hook._claim_turn_state("d-sess", "Investigate auth.py", hook._request_hash("Investigate auth.py"))

        with (
            patch.object(
                hook, "read_stdin", return_value=json.dumps({"prompt": "/d fix login race", "session_id": "d-sess"})
            ),
            patch.object(hook, "_is_jev_available", return_value=True),
            patch.object(hook.subprocess, "Popen") as mock_popen,
            patch("jev_model_routing.classify_turn") as mock_classify,
            pytest.raises(SystemExit) as exc,
        ):
            hook.main()

        assert exc.value.code == 0
        mock_popen.assert_not_called()
        mock_classify.assert_not_called()
        out = capsys.readouterr().out
        assert contract_violations("UserPromptSubmit", out) == []
        assert "additionalContext" not in json.loads(out)["hookSpecificOutput"]

        state = json.loads((tmp_path / "state" / "turn-state-d-sess.json").read_text(encoding="utf-8"))
        assert state["turn_index"] == 2
        assert state["last_human_message"] == "/d fix login race"
        assert state["previous_human_message"] == "Investigate auth.py"
        assert state["last_request_hash"] == hook._request_hash("/d fix login race")

    def test_slash_d_not_deduped_when_injector_bypassed(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_MODE", "observe")
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_SYNC", "1")
        monkeypatch.setenv("JEV_ROUTE_INJECTOR_USERPROMPT_BYPASS", "1")
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_STATE_DIR", str(tmp_path / "state"))
        monkeypatch.setenv("CLAUDE_LEARNING_DIR", str(tmp_path / "learning"))
        monkeypatch.delenv("JEV_MODEL_ROUTE_USERPROMPT_BYPASS", raising=False)

        with (
            patch.object(
                hook, "read_stdin", return_value=json.dumps({"prompt": "/d fix login race", "session_id": "d-byp"})
            ),
            patch("jev_model_routing.classify_turn", return_value=_ok_classification()) as mock_classify,
            pytest.raises(SystemExit) as exc,
        ):
            hook.main()
        assert exc.value.code == 0
        mock_classify.assert_called_once()

    def test_slash_d_not_deduped_in_inject_mode(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_MODE", "inject")
        monkeypatch.setenv("VEXJOY_MODEL_ROUTING_STATE_DIR", str(tmp_path / "state"))
        monkeypatch.setenv("CLAUDE_LEARNING_DIR", str(tmp_path / "learning"))
        monkeypatch.delenv("JEV_ROUTE_INJECTOR_USERPROMPT_BYPASS", raising=False)
        monkeypatch.delenv("JEV_MODEL_ROUTE_USERPROMPT_BYPASS", raising=False)

        with (
            patch.object(
                hook, "read_stdin", return_value=json.dumps({"prompt": "/d find auth.py", "session_id": "d-inj"})
            ),
            patch("jev_model_routing.classify_turn", return_value=_ok_classification()) as mock_classify,
            pytest.raises(SystemExit) as exc,
        ):
            hook.main()
        assert exc.value.code == 0
        mock_classify.assert_called_once()
        out = capsys.readouterr().out
        assert "[jev-model-routing]" in json.loads(out)["hookSpecificOutput"]["additionalContext"]
