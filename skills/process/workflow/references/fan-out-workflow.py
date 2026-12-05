"""Antigravity CLI (agy) Python run_workflow script for parallel fan-out and synthesis.

Counterpart to skills/process/workflow/references/fan-out-workflow.js for the
Antigravity `run_workflow` tool (Python async orchestration).

Runtime globals provided by Antigravity's `run_workflow` harness:
  - phase(title: str) -> None
  - log(*args) -> None
  - await agent(prompt: str, *, schema: dict | type | None = None,
                role: str | None = None, type_name: str = "self",
                workspace: str = "inherit", model: str = "inherit")
  - await parallel(items, fn)
  - await pipeline(items, fn)
  - await trajectory(last=None, types=None, tools=None, min_index=None, max_index=None) -> list[Step]

Every worker prompt begins with a line-anchored `[do-route]` marker so
`hooks/agy-hook-adapter.py` + `hooks/routing-decision-recorder.py` record one
routing decision row per dispatched worker.

The repo's specialist agents are retired (plans/009). Each roster entry is a
worker whose skills carry the domain: `{"skills": [...], "lens": ...,
"workspace": ..., "model": ...}`. Antigravity's `type_name` defaults to
`"research"` for read-only skills and `"self"` for implementers unless an
explicit registered custom agent is supplied. `model` must be one of the
Antigravity workflow tier enums: `inherit`, `flash_lite`, `flash`, or `pro`.
"""

from __future__ import annotations

import json
import re
from typing import Any

MAX_ROSTER_SIZE = 10
WORKER_AGENT = "general-purpose"
AGY_WORKFLOW_MODEL_TIERS = frozenset({"inherit", "flash_lite", "flash", "pro"})
_READ_ONLY_SKILLS = frozenset({"review", "security", "research", "assessment", "code-quality"})
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")

FINDING_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["title"],
    "properties": {
        "title": {"type": "string"},
        "location": {"type": "string"},
        "severity": {"type": "string", "enum": ["critical", "high", "medium", "low", "info"]},
        "detail": {"type": "string"},
    },
}

WORKER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["verdict", "summary"],
    "properties": {
        "verdict": {"type": "string", "enum": ["PASS", "CONCERN", "BLOCK", "INFO"]},
        "summary": {"type": "string", "minLength": 1},
        "findings": {"type": "array", "items": FINDING_SCHEMA},
        "lens": {"type": "string"},
    },
}

SYNTH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["verdict", "summary"],
    "properties": {
        "verdict": {"type": "string", "enum": ["PASS", "CONCERN", "BLOCK", "INFO"]},
        "summary": {"type": "string", "minLength": 1},
        "key_findings": {"type": "array", "items": FINDING_SCHEMA},
        "recommendations": {"type": "array", "items": {"type": "string"}},
    },
}

MANDATORY_INJECTIONS = (
    "\n\nBefore starting work, consult the Reference Loading Table in each loaded skill's SKILL.md "
    "and read the references that match this task.\n\n"
    "Deliver the finished product. Ship the complete thing.\n\n"
    "Follow the Dense-Complete Writing rules in `skills/shared-patterns/base-instructions.md`.\n\n"
    "Follow its Google Developer Documentation Style rules and precedence.\n\n"
    "Before starting work, also load `skills/shared-patterns/base-instructions.md` for universal operational rules.\n\n"
    "End your reply with this exact final line, nothing after it: "
    "`route-fit: <ok|wrong-skill|needs-coordinator|underspecified>` — "
    "your honest read of whether this skill fits the task."
)


def validate_name(value: str, label: str) -> str:
    """Validate an agent or skill identifier against [a-z0-9][a-z0-9-]*."""
    cleaned = str(value or "").strip().lower()
    if not cleaned or not _NAME_RE.match(cleaned):
        raise ValueError(f"Invalid {label}: {value!r}")
    return cleaned


def default_workspace_for_skill(skill: str) -> str:
    """Default workspace to 'inherit' for review and research skills, and 'branch' for implementers."""
    cleaned = skill.strip().lower()
    if cleaned in _READ_ONLY_SKILLS or "review" in cleaned or "research" in cleaned:
        return "inherit"
    return "branch"


def default_type_name_for_skill(skill: str) -> str:
    """Default Antigravity `type_name` to 'research' for read-only skills and 'self' for implementers."""
    cleaned = skill.strip().lower()
    if cleaned in _READ_ONLY_SKILLS or "review" in cleaned or "research" in cleaned:
        return "research"
    return "self"


def coerce_workflow_model_tier(model: str | None) -> str:
    """Validate and coerce *model* to Antigravity's `run_workflow` tier enum."""
    cleaned = str(model or "inherit").strip().lower()
    if cleaned in AGY_WORKFLOW_MODEL_TIERS:
        return cleaned
    if cleaned.startswith(("gemini-4-hydrogen", "gemini-3.8-flash")) or cleaned == "haiku":
        return "flash"
    if cleaned in ("neon", "argon", "opus", "fable", "sonnet") or cleaned.startswith(
        ("gemini-4-neon", "gemini-4-carbon", "gemini-pro-orchestrator", "claude-")
    ):
        return "inherit"
    raise ValueError(f"Invalid run_workflow model tier {model!r}; expected one of {sorted(AGY_WORKFLOW_MODEL_TIERS)}")


def validate_roster(roster: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate the caller-supplied worker roster (1..MAX_ROSTER_SIZE)."""
    if not isinstance(roster, list) or not (1 <= len(roster) <= MAX_ROSTER_SIZE):
        raise ValueError(f"roster must be a non-empty list of at most {MAX_ROSTER_SIZE} entries")
    validated: list[dict[str, Any]] = []
    for i, entry in enumerate(roster):
        raw_skills = entry.get("skills") or []
        if not isinstance(raw_skills, list) or not raw_skills:
            raise ValueError(f"roster entry {i} requires at least one skill")
        skills = [validate_name(s, "skill") for s in raw_skills]
        legacy = str(entry.get("agentType") or "").strip().lower()
        fallback = f"invalid-agent:{validate_name(legacy, 'agentType')}" if legacy and legacy != WORKER_AGENT else ""
        ws = str(entry.get("workspace") or "").strip() or default_workspace_for_skill(skills[0])
        type_name = str(entry.get("type_name") or "").strip() or default_type_name_for_skill(skills[0])
        raw_model = entry.get("model")
        model_tier = coerce_workflow_model_tier(raw_model)
        marker_model = str(entry.get("marker_model") or raw_model or model_tier).strip().lower()
        validated.append(
            {
                "agentType": WORKER_AGENT,
                "fallback": fallback,
                "type_name": type_name,
                "skills": skills,
                "lens": str(entry.get("lens") or "").strip(),
                "workspace": ws,
                "model": model_tier,
                "marker_model": marker_model,
            }
        )
    return validated


def build_worker_prompt(entry: dict[str, Any], scope: dict[str, Any], complexity: str = "complex") -> str:
    """Build a worker prompt with a line-start [do-route] marker and mandatory injections."""
    primary_skill = entry["skills"][0]
    stack = entry["skills"][1:]
    stack_token = f" stack={{{','.join(stack)}}}" if stack else ""
    model_token = entry.get("marker_model") or entry.get("model") or "inherit"
    fallback_token = f" fallback={entry['fallback']}" if entry.get("fallback") else ""
    marker = (
        f"[do-route] agent={entry['agentType']} skill={primary_skill} "
        f"complexity={complexity} model={model_token} health=-{stack_token}{fallback_token}"
    )
    skill_calls = "\n".join(
        f"Read and follow ~/.gemini/config/skills/{s}/SKILL.md before starting work." for s in entry["skills"]
    )
    lens = f"Apply this lens: {entry['lens']}." if entry.get("lens") else "Apply the skill's lens."
    return (
        f"{marker}\n\n"
        f"You are a `{entry['agentType']}` worker for the `{primary_skill}` skill. {lens}\n"
        f"{skill_calls}\n\n"
        f"## Task Specification (auto-extracted)\n\n"
        f"**Request (verbatim):** {scope.get('request_verbatim', scope.get('intent', 'Execute assigned scope'))}\n"
        f"**Intent:** {scope.get('intent', 'Complete the analysis and implementation within the lens.')}\n"
        f"**Acceptance criteria:** Return schema-valid output with concrete file:line evidence.\n"
        f"**Relevant file locations:** {scope.get('files', '.')}\n"
        f"**Decisions:** {scope.get('decisions', 'Follow repository conventions.')}\n"
        f"**Prior results:** {scope.get('prior_results', 'None')}\n\n"
        f"## Repo state\n\n"
        f"Work this scope:\n{json.dumps(scope, indent=2)}"
        f"{MANDATORY_INJECTIONS}"
    )


async def run_fan_out_workflow(
    *,
    scope: dict[str, Any],
    roster: list[dict[str, Any]],
    synth_agent_type: str = "general-purpose",
    tier: int | None = None,
    phase_fn: Any = None,
    agent_fn: Any = None,
    parallel_fn: Any = None,
    log_fn: Any = None,
) -> dict[str, Any]:
    """Execute parallel worker fan-out followed by typed in-memory synthesis."""
    workers = validate_roster(roster)
    synthesizer = validate_name(synth_agent_type, "synth_agent_type")

    _phase = phase_fn or globals().get("phase")
    _agent = agent_fn or globals().get("agent")
    _parallel = parallel_fn or globals().get("parallel")
    _log = log_fn or globals().get("log")

    if callable(_phase):
        _phase("fan-out")

    def _build_worker_coro(w: dict[str, Any]) -> Any:
        prompt = build_worker_prompt(w, scope)
        return _agent(
            prompt,
            schema=WORKER_SCHEMA,
            role=f"{w['skills'][0]} worker ({w['lens'] or w['skills'][0]})",
            type_name=w.get("type_name") or default_type_name_for_skill(w["skills"][0]),
            workspace=w.get("workspace") or default_workspace_for_skill(w["skills"][0]),
            model=w.get("model", "inherit"),
        )

    if callable(_parallel):
        raw_results = await _parallel(workers, _build_worker_coro)
    elif callable(_agent):
        raw_results = [await _build_worker_coro(w) for w in workers]
    else:
        raw_results = []

    results = [r for r in raw_results if r is not None]
    if callable(_log):
        _log(f"fan-out completed with {len(results)}/{len(workers)} worker result(s)")

    if callable(_phase):
        _phase("synthesize")

    synthesis = None
    if results and callable(_agent):
        synth_prompt = (
            f"You are `{synthesizer}`. Synthesize these {len(results)} typed worker results "
            f"into one verdict + summary. Merge overlapping findings, preserve the highest severity, "
            f"and provide actionable recommendations.\n\n"
            f"Typed worker results:\n{json.dumps(results, indent=2)}"
            f"{MANDATORY_INJECTIONS}"
        )
        synthesis = await _agent(
            synth_prompt,
            schema=SYNTH_SCHEMA,
            role=f"Synthesizer ({synthesizer})",
            type_name="self",
            workspace="inherit",
            model="inherit",
        )

    return {
        "tier": tier,
        "workers_ran": len(results),
        "roster": workers,
        "results": results,
        "synthesis": synthesis,
    }


def _run_from_args(args_dict: dict[str, Any]) -> dict[str, Any]:
    """Run ``run_fan_out_workflow`` synchronously from a ``run_workflow`` Args dict."""
    import asyncio

    return asyncio.run(
        run_fan_out_workflow(
            scope=args_dict.get("scope") or {},
            roster=args_dict.get("roster") or [],
            synth_agent_type=args_dict.get("synth_agent_type", "general-purpose"),
            tier=args_dict.get("tier"),
        )
    )


if "args" in globals() and isinstance(globals().get("args"), dict):
    _workflow_result = _run_from_args(globals()["args"])
    print(json.dumps(_workflow_result, indent=2))
