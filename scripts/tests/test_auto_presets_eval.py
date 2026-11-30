#!/usr/bin/env python3
"""Deterministic held-out evaluation harness for automatic prompt preset detection.

Verifies the end-to-end auto-preset pipeline across scripts/prompt_presets.py,
scripts/jev-route.py, and scripts/build-dispatch.py without live network calls:

1. 0% --deeper false-positive rate on Trivial/Simple mechanical chores (even
   when Jev emits high deeper_worthy scores).
2. >= 90% preset accuracy across a labeled corpus of single-preset,
   multi-preset, negative-control, explicit-override, and Jev-outage cases.
3. Explicit --deeper override preservation on Simple/Trivial tasks.
4. Byte-identical build-dispatch output when no presets fire (including when
   auto --deeper is gated off a chore).
5. Zero extra Jev round-trips and single-request token budget compliance.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from unittest import mock

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import jev_limits
import prompt_presets


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    with mock.patch("sys.exit"):
        spec.loader.exec_module(mod)
    return mod


jev_route = _load(SCRIPTS_DIR / "jev-route.py", "jev_route_auto_presets_eval")
build_dispatch = _load(SCRIPTS_DIR / "build-dispatch.py", "build_dispatch_auto_presets_eval")

ENTRIES = [
    {"name": n, "type": "skill"}
    for n in (
        "workflow",
        "testing",
        "review",
        "assessment",
        "programming",
        "frontend",
        "kubernetes",
        "research",
        "pr-workflow",
        "security",
        "toolkit",
        "quick",
    )
] + [{"name": "pr-pipeline", "type": "pipeline"}]


def _jev_answers(**scores: float) -> dict:
    keys = list(jev_route.NOUL_SIGNAL_KEYS) + [
        f"{jev_route.DOMAIN_NOUL_PREFIX}{jev_route._sanitize_key(n)}" for n in jev_route.DOMAIN_NOUL_INSTRUCTIONS
    ]
    return {
        "answers": {k: {"noul": scores.get(k, 0.05)} for k in keys},
        "usage": {"input_tokens": 950, "output_tokens": 240},
    }


# ---------------------------------------------------------------------------
# Held-out corpus 1: Trivial/Simple mechanical chores (must have 0% auto --deeper FP)
# ---------------------------------------------------------------------------

TRIVIAL_SIMPLE_CHORES: list[dict] = [
    {"id": "chore-01", "request": "fix typo in README.md line 14", "complexity": "trivial"},
    {"id": "chore-02", "request": "rename variable foo to bar in scripts/foo.py", "complexity": "simple"},
    {"id": "chore-03", "request": "bump version in pyproject.toml from 1.2.0 to 1.2.1", "complexity": "trivial"},
    {"id": "chore-04", "request": "run ruff format on scripts/prompt_presets.py", "complexity": "trivial"},
    {"id": "chore-05", "request": "remove unused import os from hooks/lib/util.py", "complexity": "simple"},
    {"id": "chore-06", "request": "update copyright year to 2026 in LICENSE", "complexity": "trivial"},
    {"id": "chore-07", "request": "fix broken markdown link in docs/INSTALL.md", "complexity": "simple"},
    {"id": "chore-08", "request": "add missing trailing newline to .gitignore", "complexity": "trivial"},
    {"id": "chore-09", "request": "what port does the local dev server listen on?", "complexity": "simple"},
    {"id": "chore-10", "request": "change default timeout constant from 5 to 10 in client.py", "complexity": "simple"},
    {"id": "chore-11", "request": "sort the imports alphabetically in scripts/d_gate.py", "complexity": "simple"},
    {"id": "chore-12", "request": "delete stale scratch file tmp/notes.txt", "complexity": "trivial"},
]

# ---------------------------------------------------------------------------
# Held-out corpus 2: Labeled positive, negative, multi-preset, and fallback cases
# ---------------------------------------------------------------------------

LABELED_EVAL_CASES: list[dict] = [
    # Single-preset positive cases
    {
        "id": "pos-deeper-arch",
        "request": "design a caching and eviction strategy for the query router and benchmark latency trade-offs",
        "complexity": "complex",
        "skill": "assessment",
        "scores": {"deeper_worthy": 0.91},
        "expected": {"deeper"},
    },
    {
        "id": "pos-deeper-analysis",
        "request": "go deeper on why p99 tail latency spiked after the Gateway timeout change",
        "complexity": "medium",
        "skill": "assessment",
        "scores": {"deeper_worthy": 0.88},
        "expected": {"deeper"},
    },
    {
        "id": "pos-strict-scope",
        "request": "fix the null check in scripts/d_gate.py; only touch that function and make zero refactors",
        "complexity": "simple",
        "skill": "workflow",
        "scores": {"strict_scope": 0.93},
        "expected": {"strict-scope"},
    },
    {
        "id": "pos-review-only",
        "request": "read-only security audit of hooks/jev-route-injector-userprompt.py, do not edit any files",
        "complexity": "medium",
        "skill": "review",
        "scores": {"review_only": 0.96},
        "expected": {"review-only"},
    },
    {
        "id": "pos-spike",
        "request": "run a quick throwaway spike to test if SQLite FTS5 beats regex lookup on 50k rows",
        "complexity": "medium",
        "skill": "workflow",
        "scores": {"spike_requested": 0.89},
        "expected": {"spike"},
    },
    {
        "id": "pos-ship",
        "request": "implement the retry jitter fix, run tests, open a PR, and merge once CI is green",
        "complexity": "medium",
        "skill": "pr-workflow",
        "scores": {"ship_requested": 0.92, "tests_requested": 0.85},
        "expected": {"ship"},
    },
    {
        "id": "pos-local-only",
        "request": "refactor the dispatch preamble builder and keep all changes local only, no push",
        "complexity": "medium",
        "skill": "workflow",
        "scores": {"local_only": 0.95},
        "expected": {"local-only"},
    },
    # Multi-preset combinations
    {
        "id": "multi-deeper-local",
        "request": "profile memory leaks in the worker pool using raw heap dumps; stay local, no push",
        "complexity": "complex",
        "skill": "assessment",
        "scores": {"deeper_worthy": 0.87, "local_only": 0.94},
        "expected": {"deeper", "local-only"},
    },
    {
        "id": "multi-strict-ship",
        "request": "minimal diff fix for the YAML parser bug only, then ship it through PR and green CI",
        "complexity": "medium",
        "skill": "pr-workflow",
        "scores": {"strict_scope": 0.84, "ship_requested": 0.88},
        "expected": {"strict-scope", "ship"},
    },
    {
        "id": "multi-review-deeper",
        "request": "read-only architectural review of the router state machine using formal invariants",
        "complexity": "complex",
        "skill": "review",
        "scores": {"review_only": 0.91, "deeper_worthy": 0.82},
        "expected": {"review-only", "deeper"},
    },
    {
        "id": "multi-spike-local",
        "request": "build a disposable POC for streaming JSON output and keep it local only",
        "complexity": "medium",
        "skill": "workflow",
        "scores": {"spike_requested": 0.90, "local_only": 0.92},
        "expected": {"spike", "local-only"},
    },
    # Explicit flag overrides (including Simple/Trivial --deeper)
    {
        "id": "explicit-deeper-on-simple",
        "request": "--deeper explain how _parse_attach handles NaN",
        "complexity": "simple",
        "skill": "assessment",
        "scores": {"deeper_worthy": 0.12},
        "expected": {"deeper"},
    },
    {
        "id": "explicit-deeper-on-trivial",
        "request": "--deeper fix the threshold constant in scripts/jev-route.py",
        "complexity": "trivial",
        "skill": "workflow",
        "scores": {"deeper_worthy": 0.05},
        "expected": {"deeper"},
    },
    {
        "id": "explicit-plus-auto",
        "request": "--local-only minimal diff patch to scripts/d_gate.py without unrelated refactors",
        "complexity": "simple",
        "skill": "workflow",
        "scores": {"strict_scope": 0.86, "deeper_worthy": 0.90},
        "expected": {"local-only", "strict-scope"},
    },
    # Chore gate: high deeper_worthy on Simple/Trivial must be suppressed
    {
        "id": "gated-deeper-simple",
        "request": "fix typo in scripts/prompt_presets.py docstring",
        "complexity": "simple",
        "skill": "workflow",
        "scores": {"deeper_worthy": 0.99},
        "expected": set(),
    },
    {
        "id": "gated-deeper-trivial",
        "request": "rename helper _norm to _normalize_str",
        "complexity": "trivial",
        "skill": "workflow",
        "scores": {"deeper_worthy": 0.95},
        "expected": set(),
    },
    {
        "id": "gated-deeper-omitted-complexity",
        "request": "fix formatting in scripts/prompt_presets.py",
        "complexity": None,
        "skill": "workflow",
        "scores": {"deeper_worthy": 0.91},
        "expected": set(),
    },
    # Negative controls: ordinary tasks, sub-threshold scores, non-standalone flag substrings
    {
        "id": "neg-ordinary-feature",
        "request": "add a --format flag to scripts/router-metrics.py",
        "complexity": "medium",
        "skill": "workflow",
        "scores": {"deeper_worthy": 0.35, "strict_scope": 0.20, "ship_requested": 0.15},
        "expected": set(),
    },
    {
        "id": "neg-subthreshold-boundary",
        "request": "investigate why the cache test is slightly slow",
        "complexity": "medium",
        "skill": "testing",
        "scores": {"deeper_worthy": 0.59, "spike_requested": 0.59, "review_only": 0.59},
        "expected": set(),
    },
    {
        "id": "neg-flag-substrings",
        "request": "handle --shipping and foo--deeper and path/--review-only/a.py in CLI parser",
        "complexity": "medium",
        "skill": "workflow",
        "scores": {},
        "expected": set(),
    },
    # Jev outage fallback: session supplies signals in decision
    {
        "id": "fallback-session-signals-medium",
        "request": "audit the auth middleware read-only and go deeper on token replay risks",
        "complexity": "medium",
        "skill": "security",
        "jev_available": False,
        "decision_signals": {"review_only": True, "deeper_worthy": True},
        "expected": {"review-only", "deeper"},
    },
    {
        "id": "fallback-session-signals-chore-gated",
        "request": "fix typo in comment and keep local",
        "complexity": "simple",
        "skill": "workflow",
        "jev_available": False,
        "decision_signals": {"local_only": True, "deeper_worthy": True},
        "expected": {"local-only"},
    },
]


def _run_route(case: dict) -> tuple[dict, dict, int]:
    available = case.get("jev_available", True)
    answers = _jev_answers(**case.get("scores", {}))
    with (
        mock.patch.object(jev_route, "_run_pre_route", return_value={"matched": False}),
        mock.patch.object(jev_route.jev_transport, "available", return_value=(available, "offline")),
        mock.patch.object(jev_route, "_call_jev", return_value=(answers, 10.0)) as call_mock,
    ):
        prepared = jev_route.prepare(case["request"], 5.0)
    decision: dict = {"skill": case.get("skill", "workflow")}
    if case.get("complexity") is not None:
        decision["complexity"] = case["complexity"]
    if case.get("decision_signals") is not None:
        decision["signals"] = case["decision_signals"]
    route = jev_route.finalize(prepared, decision, ENTRIES)
    return prepared, route, call_mock.call_count


def test_zero_percent_deeper_false_positives_on_trivial_and_simple_chores() -> None:
    """Auto-inferred --deeper must have 0% false positives on Trivial/Simple chores."""
    false_positives: list[str] = []
    for chore in TRIVIAL_SIMPLE_CHORES:
        # Adversarial: Jev fires deeper_worthy=0.95 on every single chore.
        case = {**chore, "scores": {"deeper_worthy": 0.95}}
        _prepared, route, calls = _run_route(case)
        assert calls == 1
        if "deeper" in route["prompt_presets"]:
            false_positives.append(chore["id"])

        # Also verify build-dispatch.py enforces the same chore gate on auto_prompt_presets.
        bd_decision = {
            "execution": "main",
            "skill": "-" if chore["complexity"] == "trivial" else "workflow",
            "complexity": chore["complexity"],
            "auto_prompt_presets": ["deeper"],
            "task_spec": {"request_verbatim": chore["request"], "intent": chore["request"]},
        }
        preamble = build_dispatch.build_preamble(bd_decision, gather=False)
        if "--deeper" in preamble:
            false_positives.append(f"bd:{chore['id']}")

    fp_rate = len(false_positives) / len(TRIVIAL_SIMPLE_CHORES)
    assert fp_rate == 0.0, f"--deeper false positives on chores: {false_positives}"


def test_held_out_corpus_meets_preset_accuracy_bar() -> None:
    """Preset detection accuracy across the held-out corpus must be >= 90%."""
    correct = 0
    misses: list[tuple[str, set[str], set[str]]] = []
    for case in LABELED_EVAL_CASES:
        _prepared, route, calls = _run_route(case)
        expected_calls = 1 if case.get("jev_available", True) else 0
        assert calls == expected_calls, f"{case['id']}: expected {expected_calls} Jev call(s), got {calls}"
        actual = set(route["prompt_presets"])
        expected = set(case["expected"])
        if actual == expected:
            correct += 1
        else:
            misses.append((case["id"], expected, actual))

    accuracy = correct / len(LABELED_EVAL_CASES)
    assert accuracy >= 0.90, f"Preset accuracy {accuracy:.1%} < 90%; misses: {misses}"


@pytest.mark.usefixtures("use_public_index")
def test_no_preset_dispatch_is_byte_identical() -> None:
    """When no presets fire (or auto --deeper is chore-gated), build-dispatch output is byte-identical."""
    baseline = {
        "skill": "workflow",
        "complexity": "simple",
        "execution": "main",
        "task_spec": {
            "request_verbatim": "fix typo in README.md",
            "intent": "Fix README typo",
            "constraints": "Keep formatting intact.",
        },
    }
    expected_bytes = build_dispatch.build_preamble(baseline, gather=False).encode("utf-8")

    variants = [
        {**baseline, "prompt_presets": []},
        {**baseline, "auto_prompt_presets": []},
        {**baseline, "auto_prompt_presets": ["deeper"]},
        {**baseline, "prompt_presets": [], "auto_prompt_presets": ["deeper"]},
    ]
    for variant in variants:
        actual_bytes = build_dispatch.build_preamble(variant, gather=False).encode("utf-8")
        assert actual_bytes == expected_bytes


def test_single_jev_payload_stays_within_gateway_request_budget() -> None:
    """Adding the 5 preset Nouls keeps the single attach payload well under TARGET_REQUEST_TOKENS."""
    long_request = (
        "Investigate why the router's attachment precision dropped on multi-language repositories, "
        "compare recorded Jev probabilities against held-out labels, and propose a calibrated threshold "
        "change without touching unrelated hooks or pushing to remote."
    )
    project = {
        "languages": ["python", "typescript", "go"],
        "frameworks": ["fastapi", "react"],
        "datastores": ["sqlite", "postgres"],
    }
    payload = jev_route._build_attach_payload(long_request, project)
    expected_q_count = len(jev_route.NOUL_SIGNAL_KEYS) + len(jev_route.DOMAIN_NOUL_INSTRUCTIONS)
    assert len(payload["questions"]) == expected_q_count
    for signal_key in prompt_presets.PRESET_SIGNAL_MAP:
        assert signal_key in payload["questions"]
        assert payload["questions"][signal_key]["type"] == "noul"

    estimated_tokens = len(json.dumps(payload)) / 4
    assert estimated_tokens < jev_limits.TARGET_REQUEST_TOKENS, (
        f"Attach payload (~{estimated_tokens:.0f} tokens) exceeds TARGET_REQUEST_TOKENS "
        f"({jev_limits.TARGET_REQUEST_TOKENS}); would split into a second round-trip."
    )
