"""Tests for skills/process/workflow/references/fan-out-workflow.py."""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "skills" / "process" / "workflow" / "references" / "fan-out-workflow.py"
_SPEC = importlib.util.spec_from_file_location("fan_out_workflow", SCRIPT)
fow = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(fow)


def test_validate_roster_defaults_type_name_workspace_and_model():
    roster = fow.validate_roster(
        [
            {"skills": ["review", "testing"], "lens": "security"},
            {"skills": ["programming"], "model": "gemini-4-hydrogen-medium"},
        ]
    )
    assert roster[0]["type_name"] == "research"
    assert roster[0]["workspace"] == "inherit"
    assert roster[0]["model"] == "inherit"

    assert roster[1]["type_name"] == "self"
    assert roster[1]["workspace"] == "branch"
    assert roster[1]["model"] == "flash"
    assert roster[1]["marker_model"] == "gemini-4-hydrogen-medium"


def test_coerce_workflow_model_tier_rejects_unknown():
    assert fow.coerce_workflow_model_tier("gemini-4-neon-high") == "inherit"
    assert fow.coerce_workflow_model_tier("flash_lite") == "flash_lite"
    assert fow.coerce_workflow_model_tier("pro") == "pro"
    with pytest.raises(ValueError, match="Invalid run_workflow model tier"):
        fow.coerce_workflow_model_tier("unknown-model-99")


def test_build_worker_prompt_uses_config_skills_and_marker():
    entry = fow.validate_roster([{"skills": ["review"], "lens": "correctness", "model": "inherit"}])[0]
    prompt = fow.build_worker_prompt(entry, {"request_verbatim": "check auth", "intent": "audit auth"})
    assert prompt.startswith("[do-route] agent=general-purpose skill=review complexity=complex model=inherit")
    assert "Read and follow ~/.gemini/config/skills/review/SKILL.md before starting work." in prompt
    assert "**Request (verbatim):** check auth" in prompt


def test_run_fan_out_workflow_uses_two_arg_parallel_and_synthesizes():
    phases: list[str] = []
    logs: list[str] = []
    calls: list[dict] = []

    async def fake_agent(prompt, *, schema=None, role=None, type_name="self", workspace="inherit", model="inherit"):
        calls.append({"role": role, "type_name": type_name, "workspace": workspace, "model": model, "schema": schema})
        if role and role.startswith("Synthesizer"):
            return {"verdict": "PASS", "summary": "all good", "key_findings": [], "recommendations": []}
        return {"verdict": "PASS", "summary": f"checked {role}", "findings": []}

    async def fake_parallel(items, fn):
        return await asyncio.gather(*(fn(item) for item in items))

    out = asyncio.run(
        fow.run_fan_out_workflow(
            scope={"request_verbatim": "audit repo", "intent": "audit"},
            roster=[
                {"skills": ["review"], "lens": "security"},
                {"skills": ["testing"], "lens": "coverage"},
            ],
            tier=1,
            phase_fn=phases.append,
            agent_fn=fake_agent,
            parallel_fn=fake_parallel,
            log_fn=logs.append,
        )
    )
    assert phases == ["fan-out", "synthesize"]
    assert out["workers_ran"] == 2
    assert out["synthesis"]["verdict"] == "PASS"
    assert calls[0]["type_name"] == "research"
    assert calls[1]["type_name"] == "self"
    assert all(c["model"] in fow.AGY_WORKFLOW_MODEL_TIERS for c in calls)
    assert any("2/2" in line for line in logs)


def test_run_from_args_executes_with_args_dict():
    out = fow._run_from_args(
        {
            "scope": {"request_verbatim": "check", "intent": "verify"},
            "roster": [{"skills": ["review"], "lens": "security"}],
            "tier": 2,
        }
    )
    assert out["tier"] == 2
    assert out["workers_ran"] == 0
    assert len(out["roster"]) == 1
