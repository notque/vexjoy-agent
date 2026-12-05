"""Antigravity CLI (agy) Python run_workflow template for parallel fan-out and synthesis.

Counterpart to skills/process/workflow/references/fan-out-workflow.js for the
Antigravity `run_workflow` tool (Python async orchestration).

Runtime globals provided by Antigravity's `run_workflow` harness:
  - phase(title: str) -> None
  - await agent(prompt: str, *, schema: dict | type | None = None,
                role: str | None = None, type_name: str = "self",
                workspace: str = "inherit", model: str = "inherit")
  - await parallel(coroutines_or_callables)
  - trajectory(agent_result) -> list[dict]

Every worker prompt begins with a line-anchored `[do-route]` marker so
`hooks/agy-hook-adapter.py` + `hooks/routing-decision-recorder.py` record one
routing decision row per dispatched worker.

The repo's specialist agents are retired (plans/009). Each roster entry is a
general-purpose worker whose skills carry the domain: `{"skills": [...],
"lens": ..., "workspace": ..., "model": ...}`. The Antigravity `type_name`
defaults to `<primary-skill>-worker`, the persona
`scripts/build-subagent-spec.py --skill <primary-skill>` defines. A legacy
`agentType` other than general-purpose is coerced to general-purpose and the
marker carries `fallback=invalid-agent:<name>`, as `build-dispatch.py` does.
"""

from __future__ import annotations

import json
import re
from typing import Any

MAX_ROSTER_SIZE = 10
WORKER_AGENT = "general-purpose"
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
        ws = str(entry.get("workspace") or "").strip()
        if not ws:
            ws = default_workspace_for_skill(skills[0])
        type_name = str(entry.get("type_name") or f"{skills[0]}-worker").strip()
        validated.append(
            {
                "agentType": WORKER_AGENT,
                "fallback": fallback,
                "type_name": type_name,
                "skills": skills,
                "lens": str(entry.get("lens") or "").strip(),
                "workspace": ws,
                "model": str(entry.get("model") or "inherit").strip(),
            }
        )
    return validated


def build_worker_prompt(entry: dict[str, Any], scope: dict[str, Any], complexity: str = "complex") -> str:
    """Build a worker prompt with a line-start [do-route] marker and mandatory injections."""
    primary_skill = entry["skills"][0]
    stack = entry["skills"][1:]
    stack_token = f" stack={{{','.join(stack)}}}" if stack else ""
    model_token = entry.get("model") or "gemini-4-neon-medium"
    fallback_token = f" fallback={entry['fallback']}" if entry.get("fallback") else ""
    marker = (
        f"[do-route] agent={entry['agentType']} skill={primary_skill} "
        f"complexity={complexity} model={model_token} health=-{stack_token}{fallback_token}"
    )
    skill_calls = "\n".join(
        f"Read and follow ~/.gemini/skills/{s}/SKILL.md before starting work." for s in entry["skills"]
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
    trajectory_fn: Any = None,
) -> dict[str, Any]:
    """Execute parallel worker fan-out followed by typed in-memory synthesis."""
    workers = validate_roster(roster)
    synthesizer = validate_name(synth_agent_type, "synth_agent_type")

    _phase = phase_fn or globals().get("phase")
    _agent = agent_fn or globals().get("agent")
    _parallel = parallel_fn or globals().get("parallel")
    _trajectory = trajectory_fn or globals().get("trajectory")

    if callable(_phase):
        _phase("fan-out")

    async def _invoke_worker(w: dict[str, Any]) -> Any:
        prompt = build_worker_prompt(w, scope)
        try:
            return await _agent(
                prompt,
                schema=WORKER_SCHEMA,
                role=f"{w['skills'][0]} worker ({w['lens'] or w['skills'][0]})",
                type_name=w.get("type_name") or "self",
                workspace=w.get("workspace") or default_workspace_for_skill(w["skills"][0]),
                model=w.get("model", "inherit"),
            )
        except Exception as exc:
            return {
                "verdict": "BLOCK",
                "summary": f"Worker {w['type_name']} execution failed: {exc}",
                "findings": [
                    {
                        "title": f"Worker execution failure ({w['type_name']})",
                        "location": "run_workflow",
                        "severity": "critical",
                        "detail": str(exc),
                    }
                ],
                "lens": w.get("lens", ""),
                "error": str(exc),
            }

    if callable(_parallel):
        raw_results = await _parallel([_invoke_worker(w) for w in workers])
    else:
        raw_results = [await _invoke_worker(w) for w in workers]

    results = [r for r in raw_results if r is not None]
    trajectories = []
    if callable(_trajectory):
        for r in results:
            try:
                t = _trajectory(r)
                if t is not None:
                    trajectories.append(t)
            except Exception:
                pass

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
        "trajectory_steps": [len(t) for t in trajectories if isinstance(t, list)],
        "synthesis": synthesis,
    }
