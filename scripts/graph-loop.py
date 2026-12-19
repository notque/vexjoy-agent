#!/usr/bin/env python3
"""Deterministic task graph and bounded-loop state machine.

Models multi-step work as a graph of bounded loops with explicit verification
and capability-gap escalation to builder nodes:

    Prompt -> Agent -> Loop -> Graph -> Builder node (capability gap)

All control flow, iteration bounds, retry routing, barrier checks, and
telemetry live in this script rather than LLM prose. State persists to disk
so any run can pause, resume, inspect, or audit deterministically.

Usage:
    python3 scripts/graph-loop.py validate <graph.json>
    python3 scripts/graph-loop.py scaffold-default --goal "..." [--skill NAME] [--verify-cmd CMD] [--out PATH]
    python3 scripts/graph-loop.py compile-route --json-file <route.json> [--out PATH] [--init-dir .graph]
    python3 scripts/graph-loop.py init <graph.json> [--state-dir .graph] [--run-id ID]
    python3 scripts/graph-loop.py status <state.json> [--json]
    python3 scripts/graph-loop.py advance <state.json> --node ID --result pass|fail|gap [--evidence TEXT] [--reason TEXT]
    python3 scripts/graph-loop.py run-check <state.json> --node ID [--timeout SECONDS]

Exit codes:
    0 -- success (or check passed / graph valid)
    1 -- validation error, runtime error, or run-check failure
    2 -- invalid CLI usage or missing file
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

NODE_KINDS = frozenset({"task", "loop", "fanout", "verify", "builder"})
EDGE_WHEN = frozenset({"pass", "fail", "gap", "always"})
NODE_STATUSES = frozenset({"pending", "running", "done", "failed", "blocked", "escalated"})
RESULTS = frozenset({"pass", "fail", "gap"})

DEFAULT_MAX_TOTAL_ITERATIONS = 20
DEFAULT_MAX_NODE_ITERATIONS = {
    "task": 3,
    "loop": 5,
    "fanout": 2,
    "verify": 3,
    "builder": 1,
}
DEFAULT_CHECK_TIMEOUT_S = 120
MAX_OUTPUT_CHARS = 2000


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slug(text: str, max_len: int = 32) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if not cleaned:
        return "run"
    return cleaned[:max_len].strip("-") or "run"


def _load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: root must be a JSON object")
    return data


def _save_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _append_event(events_path: Path, event: dict[str, Any]) -> None:
    events_path.parent.mkdir(parents=True, exist_ok=True)
    with events_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, sort_keys=True) + "\n")


def validate_graph(graph: dict[str, Any]) -> list[str]:
    """Return a list of structural errors. Empty list means valid."""
    errors: list[str] = []

    goal = graph.get("goal")
    if not isinstance(goal, str) or not goal.strip():
        errors.append("graph.goal must be a non-empty string")

    max_total = graph.get("max_total_iterations", DEFAULT_MAX_TOTAL_ITERATIONS)
    if not isinstance(max_total, int) or isinstance(max_total, bool) or max_total < 1:
        errors.append("graph.max_total_iterations must be a positive integer")

    nodes = graph.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        errors.append("graph.nodes must be a non-empty list")
        return errors

    node_map: dict[str, dict[str, Any]] = {}
    for idx, node in enumerate(nodes):
        if not isinstance(node, dict):
            errors.append(f"nodes[{idx}] must be an object")
            continue
        node_id = node.get("id")
        if not isinstance(node_id, str) or not node_id.strip():
            errors.append(f"nodes[{idx}].id must be a non-empty string")
            continue
        if node_id in node_map:
            errors.append(f"duplicate node id: {node_id!r}")
            continue
        kind = node.get("kind")
        if kind not in NODE_KINDS:
            errors.append(f"node {node_id!r}: invalid kind {kind!r} (expected one of {sorted(NODE_KINDS)})")
            continue
        max_iter = node.get("max_iterations", DEFAULT_MAX_NODE_ITERATIONS[kind])
        if not isinstance(max_iter, int) or isinstance(max_iter, bool) or max_iter < 1:
            errors.append(f"node {node_id!r}: max_iterations must be a positive integer")
        on_fail = node.get("on_fail")
        if on_fail is not None and not isinstance(on_fail, str):
            errors.append(f"node {node_id!r}: on_fail must be a string or null")
        node_map[node_id] = node

    edges = graph.get("edges", [])
    if not isinstance(edges, list):
        errors.append("graph.edges must be a list")
        return errors

    outgoing: dict[str, list[tuple[str, str]]] = {nid: [] for nid in node_map}
    for idx, edge in enumerate(edges):
        if not isinstance(edge, dict):
            errors.append(f"edges[{idx}] must be an object")
            continue
        src = edge.get("from")
        dst = edge.get("to")
        when = edge.get("when", "pass")
        if src not in node_map:
            errors.append(f"edges[{idx}].from references unknown node {src!r}")
            continue
        if dst not in node_map:
            errors.append(f"edges[{idx}].to references unknown node {dst!r}")
            continue
        if when not in EDGE_WHEN:
            errors.append(f"edges[{idx}].when invalid value {when!r} (expected one of {sorted(EDGE_WHEN)})")
            continue
        outgoing[src].append((dst, when))

    # Validate on_fail targets
    for node_id, node in node_map.items():
        on_fail = node.get("on_fail")
        if on_fail in (None, "retry", "stop", "builder"):
            continue
        if on_fail not in node_map:
            errors.append(f"node {node_id!r}: on_fail references unknown node {on_fail!r}")

    # Hard-gate rule: every verify node must declare a deterministic verify_cmd
    # (exit code, byte/schema check, or unit test), unless it explicitly opts into
    # gate_kind="rubric" for subjective artifacts with no mechanical check.
    # Every loop node must either carry verify_cmd or route on pass to a verify node.
    for node_id, node in node_map.items():
        kind = node.get("kind")
        has_verify_cmd = _has_verify_cmd(node.get("verify_cmd"))
        gate_kind = node.get("gate_kind", "command")
        if gate_kind not in {"command", "rubric"}:
            errors.append(f"node {node_id!r}: invalid gate_kind {gate_kind!r} (expected 'command' or 'rubric')")
            continue
        if kind == "verify" and gate_kind == "command" and not has_verify_cmd:
            errors.append(
                f"verify node {node_id!r} must declare a deterministic verify_cmd (or explicit gate_kind='rubric')"
            )
        if kind == "loop":
            has_verify_edge = any(
                node_map[dst].get("kind") == "verify" for dst, when in outgoing[node_id] if when in {"pass", "always"}
            )
            if not has_verify_cmd and not has_verify_edge:
                errors.append(f"loop node {node_id!r} must declare verify_cmd or route to a verify node")
        if kind == "builder":
            has_verify_edge = any(
                node_map[dst].get("kind") == "verify" for dst, when in outgoing[node_id] if when in {"pass", "always"}
            )
            if not has_verify_cmd and not has_verify_edge:
                errors.append(f"builder node {node_id!r} must declare verify_cmd or route to a verify node")

    # Every directed cycle must contain at least one bounded node (all nodes have positive max_iterations,
    # so explicitly check for unbounded self/cycle pass-only loops that lack a finite guard).
    # Since every node enforces max_iterations >= 1 and graph enforces max_total_iterations >= 1,
    # cycles terminate deterministically; disallow pure `always` self-loops that add no work.
    for src, targets in outgoing.items():
        for dst, when in targets:
            if src == dst and when in {"pass", "always"}:
                errors.append(f"node {src!r}: self-loop on {when!r} is not allowed")

    return errors


def _has_verify_cmd(cmd: Any) -> bool:
    if isinstance(cmd, str):
        return bool(cmd.strip())
    if isinstance(cmd, list):
        return bool(cmd) and all(isinstance(part, str) and bool(part.strip()) for part in cmd)
    return False


def scaffold_default_graph(
    goal: str,
    skill: str = "workflow",
    verify_cmd: str | None = None,
    max_iterations: int = 3,
    gate_kind: str = "command",
) -> dict[str, Any]:
    """Build the canonical default 3-node graph: execute -> verify -> builder (on gap)."""
    execute_node: dict[str, Any] = {
        "id": "execute",
        "kind": "loop",
        "skill": skill,
        "description": f"Execute goal: {goal}",
        "max_iterations": max_iterations,
        "on_fail": "retry",
    }
    verify_node: dict[str, Any] = {
        "id": "verify",
        "kind": "verify",
        "skill": skill,
        "description": "Verify acceptance criteria against observed output",
        "gate_kind": gate_kind if not verify_cmd else "command",
        "max_iterations": max_iterations,
        "on_fail": "execute",
    }
    if verify_cmd:
        verify_node["verify_cmd"] = verify_cmd
    elif gate_kind == "command":
        verify_node["gate_kind"] = "rubric"

    builder_node: dict[str, Any] = {
        "id": "builder",
        "kind": "builder",
        "skill": "toolkit",
        "description": "Scaffold missing skill, reference, or workflow behind verification gate",
        "max_iterations": 1,
        "on_fail": "stop",
        "verify_cmd": "python3 scripts/validate-references.py --check-placeholders --check-size --check-skill-calls",
    }

    return {
        "goal": goal,
        "max_total_iterations": max(max_iterations * 4, DEFAULT_MAX_TOTAL_ITERATIONS),
        "nodes": [execute_node, verify_node, builder_node],
        "edges": [
            {"from": "execute", "to": "verify", "when": "pass"},
            {"from": "verify", "to": "execute", "when": "fail"},
            {"from": "execute", "to": "builder", "when": "gap"},
            {"from": "verify", "to": "builder", "when": "gap"},
            {"from": "builder", "to": "verify", "when": "pass"},
        ],
    }


def _extract_verify_cmd(decision: dict[str, Any]) -> str | None:
    """Extract an explicit command hard gate from a routing decision when present."""
    direct = decision.get("verify_cmd")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    spec = decision.get("task_spec")
    if isinstance(spec, dict):
        acc = spec.get("acceptance")
        if isinstance(acc, str) and acc.strip():
            # Acceptance strings often take "<cmd> -> <expected>".
            head = acc.split("->", 1)[0].strip()
            if head and (" " in head or head.endswith(".py") or head.endswith(".sh")):
                return head
    return None


def compile_route(decision: dict[str, Any]) -> dict[str, Any]:
    """Compile a /do or /d routing decision into a validated task graph.

    Connects the primary skill, attached stack, optional parallel workers,
    verify hard gate (command when available, explicit rubric otherwise),
    and a gated toolkit builder node for capability-gap escalation.
    """
    skill = decision.get("skill")
    if not isinstance(skill, str) or not skill.strip() or skill.strip() == "-":
        skill = "workflow"
    else:
        skill = skill.strip()

    raw_stack = decision.get("stack")
    stack: list[str] = []
    if isinstance(raw_stack, list):
        for item in raw_stack:
            if isinstance(item, str) and item.strip() and item.strip() not in stack and item.strip() != skill:
                stack.append(item.strip())

    spec = decision.get("task_spec") if isinstance(decision.get("task_spec"), dict) else {}
    goal = spec.get("intent") or spec.get("request_verbatim") or decision.get("goal") or f"Execute {skill} task"
    goal = str(goal).strip() or f"Execute {skill} task"

    complexity = str(decision.get("complexity") or "simple").strip().lower()
    max_iter = {"simple": 3, "medium": 4, "complex": 5}.get(complexity, 3)
    verify_cmd = _extract_verify_cmd(decision)

    raw_workers = decision.get("workers")
    workers = [w for w in raw_workers if isinstance(w, dict)] if isinstance(raw_workers, list) else []

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    if workers:
        for idx, worker in enumerate(workers, start=1):
            w_skill = worker.get("skill")
            if not isinstance(w_skill, str) or not w_skill.strip():
                w_skill = skill
            else:
                w_skill = w_skill.strip()
            raw_w_stack = worker.get("stack")
            w_stack: list[str] = []
            if isinstance(raw_w_stack, list):
                for item in raw_w_stack:
                    if (
                        isinstance(item, str)
                        and item.strip()
                        and item.strip() not in w_stack
                        and item.strip() != w_skill
                    ):
                        w_stack.append(item.strip())
            scope = str(worker.get("scope") or f"part {idx}").strip()
            nid = f"worker-{idx}"
            nodes.append(
                {
                    "id": nid,
                    "kind": "loop",
                    "skill": w_skill,
                    "stack": w_stack,
                    "description": f"Execute {scope}",
                    "max_iterations": max_iter,
                    "on_fail": "retry",
                }
            )
            edges.append({"from": nid, "to": "verify", "when": "pass"})
            edges.append({"from": nid, "to": "builder", "when": "gap"})
        back_target = "worker-1"
    else:
        nodes.append(
            {
                "id": "execute",
                "kind": "loop",
                "skill": skill,
                "stack": stack,
                "description": f"Execute goal: {goal}",
                "max_iterations": max_iter,
                "on_fail": "retry",
            }
        )
        edges.append({"from": "execute", "to": "verify", "when": "pass"})
        edges.append({"from": "execute", "to": "builder", "when": "gap"})
        back_target = "execute"

    verify_gate_kind = "command" if verify_cmd else "rubric"
    verify_node: dict[str, Any] = {
        "id": "verify",
        "kind": "verify",
        "skill": None if verify_gate_kind == "command" else skill,
        "stack": [] if verify_gate_kind == "command" else stack,
        "description": "Verify acceptance criteria against observed output",
        "gate_kind": verify_gate_kind,
        "max_iterations": max_iter,
        "on_fail": back_target,
    }
    if verify_cmd:
        verify_node["verify_cmd"] = verify_cmd
    nodes.append(verify_node)
    edges.append({"from": "verify", "to": back_target, "when": "fail"})
    edges.append({"from": "verify", "to": "builder", "when": "gap"})

    builder_node: dict[str, Any] = {
        "id": "builder",
        "kind": "builder",
        "skill": "toolkit",
        "stack": [],
        "description": "Scaffold missing skill, reference, or workflow behind verification gate",
        "max_iterations": 1,
        "on_fail": "stop",
        "verify_cmd": "python3 scripts/validate-references.py --check-placeholders --check-size --check-skill-calls",
    }
    nodes.append(builder_node)
    edges.append({"from": "builder", "to": "verify", "when": "pass"})

    graph: dict[str, Any] = {
        "goal": goal,
        "complexity": complexity,
        "max_total_iterations": max(max_iter * max(len(nodes), 3), DEFAULT_MAX_TOTAL_ITERATIONS),
        "nodes": nodes,
        "edges": edges,
    }
    errors = validate_graph(graph)
    if errors:
        raise ValueError("compiled graph failed validation: " + "; ".join(errors))
    return graph


def format_graph_summary(graph: dict[str, Any]) -> str:
    """Render a compact deterministic auto-graph block for dispatch preambles."""
    nodes = graph.get("nodes", [])
    verify_node = next((n for n in nodes if n.get("id") == "verify"), {})
    gate_kind = verify_node.get("gate_kind", "command")
    gate_detail = verify_node.get("verify_cmd") or "explicit rubric (no verify_cmd provided)"
    exec_nodes = [n for n in nodes if n.get("kind") == "loop"]
    if len(exec_nodes) > 1:
        topology = f"[{', '.join(n['id'] for n in exec_nodes)}] -> verify -> done (fail loops back, gap -> builder)"
        worker_parts = []
        for n in exec_nodes:
            w_stack = n.get("stack") or []
            suffix = f" + {', '.join(w_stack)}" if w_stack else ""
            worker_parts.append(f"`{n['id']}`: `{n.get('skill', 'workflow')}`{suffix}")
        skill_line = f"- Worker skills: {'; '.join(worker_parts)}"
    else:
        topology = "execute -> verify -> done (fail loops back, gap -> builder)"
        node = exec_nodes[0] if exec_nodes else verify_node
        stack = node.get("stack") or []
        stack_text = ", ".join(stack) if stack else "none"
        skill_line = f"- Primary skill: `{node.get('skill', 'workflow')}` | Attached stack: {stack_text}"
    if gate_kind == "command":
        gate_line = f"- Hard gate: `command` — `{gate_detail}` (no skills)"
    else:
        gate_line = f"- Hard gate: `rubric` — {gate_detail} (grader skill: `{verify_node.get('skill', 'workflow')}`)"
    return (
        f"**Auto Graph Plan** (`scripts/graph-loop.py`): `{topology}`\n"
        f"{skill_line}\n"
        f"{gate_line}\n"
        f'- Track/resume: `python3 "$SDIR/graph-loop.py" compile-route --json-file <route.json> --init-dir .graph`'
    )


def _dependency_map(graph: dict[str, Any]) -> dict[str, list[str]]:
    """Forward `pass`/`always` dependencies required before a node becomes ready."""
    deps: dict[str, list[str]] = {n["id"]: [] for n in graph["nodes"]}
    # Only treat non-back-edge pass/always edges from non-builder nodes as normal prerequisites.
    node_order = {n["id"]: idx for idx, n in enumerate(graph["nodes"])}
    for edge in graph.get("edges", []):
        src = edge["from"]
        dst = edge["to"]
        when = edge.get("when", "pass")
        if when not in {"pass", "always"}:
            continue
        # Ignore forward edges originating from a builder node returning to an earlier verify node.
        if node_order[src] >= node_order[dst]:
            continue
        if src not in deps[dst]:
            deps[dst].append(src)
    return deps


def init_state(graph: dict[str, Any], state_dir: Path, run_id: str | None = None) -> tuple[Path, dict[str, Any]]:
    """Validate graph, create run directory, persist state.json, and log start event."""
    errors = validate_graph(graph)
    if errors:
        raise ValueError("invalid graph: " + "; ".join(errors))

    ts_slug = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    rid = run_id or f"{ts_slug}-{_slug(graph['goal'])}"
    run_dir = state_dir / rid
    state_path = run_dir / "state.json"
    events_path = run_dir / "events.jsonl"

    node_states: dict[str, dict[str, Any]] = {}
    for node in graph["nodes"]:
        nid = node["id"]
        kind = node["kind"]
        node_states[nid] = {
            "id": nid,
            "kind": kind,
            "skill": node.get("skill", "workflow"),
            "status": "pending",
            "iterations": 0,
            "max_iterations": node.get("max_iterations", DEFAULT_MAX_NODE_ITERATIONS[kind]),
            "last_result": None,
            "last_reason": None,
            "last_evidence": None,
        }

    state: dict[str, Any] = {
        "run_id": rid,
        "goal": graph["goal"],
        "status": "running",
        "created_at": _utc_now(),
        "updated_at": _utc_now(),
        "total_iterations": 0,
        "max_total_iterations": graph.get("max_total_iterations", DEFAULT_MAX_TOTAL_ITERATIONS),
        "events_path": str(events_path),
        "graph": graph,
        "nodes": node_states,
        "gaps": [],
    }
    _save_json(state_path, state)
    _append_event(
        events_path,
        {
            "ts": _utc_now(),
            "run_id": rid,
            "event": "run_init",
            "node_id": None,
            "iteration": 0,
            "result": None,
            "reason": "initialized",
            "duration_ms": 0,
        },
    )
    return state_path, state


def ready_nodes(state: dict[str, Any]) -> list[str]:
    """Return node IDs whose prerequisites are done and that are pending or escalated-ready."""
    deps = _dependency_map(state["graph"])
    nodes = state["nodes"]
    ready: list[str] = []
    for nid, nstate in nodes.items():
        if nstate["status"] != "pending":
            continue
        if nstate["kind"] == "builder":
            # Builder nodes run only when escalated by a gap signal.
            continue
        if all(nodes[d]["status"] == "done" for d in deps.get(nid, [])):
            ready.append(nid)
    for nid, nstate in nodes.items():
        if nstate["kind"] == "builder" and nstate["status"] == "escalated":
            ready.append(nid)
    return ready


def _update_run_status(state: dict[str, Any]) -> None:
    nodes = state["nodes"]
    required_nodes = [n for n in nodes.values() if n["kind"] != "builder"]
    if any(n["status"] == "blocked" for n in nodes.values()):
        state["status"] = "blocked"
    elif any(n["status"] == "escalated" for n in nodes.values()):
        state["status"] = "running"
    elif required_nodes and all(n["status"] == "done" for n in required_nodes):
        builder_ok = all(n["status"] in {"pending", "done"} for n in nodes.values() if n["kind"] == "builder")
        state["status"] = "done" if builder_ok else "running"
    elif state["total_iterations"] >= state["max_total_iterations"]:
        state["status"] = "blocked"
    else:
        state["status"] = "running"


def advance_state(
    state: dict[str, Any],
    node_id: str,
    result: str,
    evidence: str | None = None,
    reason: str | None = None,
    duration_ms: int = 0,
) -> dict[str, Any]:
    """Advance a single node deterministically and return the transition summary."""
    if node_id not in state["nodes"]:
        raise ValueError(f"unknown node: {node_id!r}")
    if result not in RESULTS:
        raise ValueError(f"invalid result {result!r} (expected one of {sorted(RESULTS)})")

    node_state = state["nodes"][node_id]
    node_def = next(n for n in state["graph"]["nodes"] if n["id"] == node_id)
    events_path = Path(state["events_path"])

    node_state["iterations"] += 1
    state["total_iterations"] += 1
    node_state["last_result"] = result
    node_state["last_evidence"] = evidence
    node_state["last_reason"] = reason
    state["updated_at"] = _utc_now()

    edges = state["graph"].get("edges", [])
    out_for_result = [e["to"] for e in edges if e["from"] == node_id and e.get("when") == result]
    next_nodes: list[str] = []
    transition = result

    if state["total_iterations"] > state["max_total_iterations"]:
        node_state["status"] = "blocked"
        transition = "budget_exhausted"
    elif result == "pass":
        node_state["status"] = "done"
        for target in out_for_result:
            # If a builder node passes and points back to verify, reset verify to pending so it re-runs.
            if node_state["kind"] == "builder" and state["nodes"][target]["status"] in {"done", "failed", "blocked"}:
                state["nodes"][target]["status"] = "pending"
            next_nodes.append(target)
        transition = "pass"
    elif result == "fail":
        if node_state["iterations"] >= node_state["max_iterations"]:
            on_fail = node_def.get("on_fail")
            if on_fail == "builder":
                transition = _escalate_gap(state, node_id, reason or "max_iterations_exhausted", next_nodes)
            else:
                node_state["status"] = "blocked"
                transition = "max_iterations_exhausted"
        else:
            on_fail = node_def.get("on_fail")
            if on_fail and on_fail not in {"retry", "stop", "builder"} and on_fail in state["nodes"]:
                node_state["status"] = "pending"
                target_state = state["nodes"][on_fail]
                target_state["status"] = "pending"
                next_nodes.append(on_fail)
                transition = f"loop_back:{on_fail}"
            elif out_for_result:
                node_state["status"] = "pending"
                for target in out_for_result:
                    state["nodes"][target]["status"] = "pending"
                    next_nodes.append(target)
                transition = f"loop_back:{out_for_result[0]}"
            elif on_fail == "stop":
                node_state["status"] = "blocked"
                transition = "stopped_on_fail"
            elif on_fail == "builder":
                transition = _escalate_gap(state, node_id, reason or "failed_with_builder", next_nodes)
            else:
                node_state["status"] = "pending"
                next_nodes.append(node_id)
                transition = "retry"
    elif result == "gap":
        transition = _escalate_gap(state, node_id, reason or "capability_gap", next_nodes, out_for_result)

    _update_run_status(state)

    event = {
        "ts": _utc_now(),
        "run_id": state["run_id"],
        "event": "node_advance",
        "node_id": node_id,
        "iteration": node_state["iterations"],
        "result": result,
        "transition": transition,
        "next_nodes": next_nodes,
        "reason": reason,
        "duration_ms": duration_ms,
    }
    _append_event(events_path, event)
    return event


def _escalate_gap(
    state: dict[str, Any],
    source_node_id: str,
    reason: str,
    next_nodes: list[str],
    explicit_targets: list[str] | None = None,
) -> str:
    """Route a capability gap to a bounded builder node (at most 1 escalation per source node)."""
    gap_key = f"{source_node_id}:{reason}"
    if any(g.get("node_id") == source_node_id for g in state["gaps"]):
        state["nodes"][source_node_id]["status"] = "blocked"
        return "gap_already_escalated"

    state["gaps"].append(
        {
            "key": gap_key,
            "node_id": source_node_id,
            "reason": reason,
            "ts": _utc_now(),
        }
    )

    builder_targets = [
        t for t in (explicit_targets or []) if t in state["nodes"] and state["nodes"][t]["kind"] == "builder"
    ]
    if not builder_targets:
        builder_targets = [nid for nid, n in state["nodes"].items() if n["kind"] == "builder"]

    if builder_targets:
        target = builder_targets[0]
        state["nodes"][target]["status"] = "escalated"
        state["nodes"][target]["last_reason"] = f"gap from {source_node_id}: {reason}"
        state["nodes"][source_node_id]["status"] = "pending"
        next_nodes.append(target)
        return f"escalate_builder:{target}"

    # Auto-create a single bounded builder node when none was wired.
    auto_id = f"builder-{_slug(source_node_id, 20)}"
    auto_def = {
        "id": auto_id,
        "kind": "builder",
        "skill": "toolkit",
        "description": f"Auto-escalated builder for gap in {source_node_id}: {reason}",
        "max_iterations": 1,
        "on_fail": "stop",
        "verify_cmd": "python3 scripts/validate-references.py --check-placeholders --check-size --check-skill-calls",
    }
    state["graph"]["nodes"].append(auto_def)
    state["graph"].setdefault("edges", []).append({"from": auto_id, "to": source_node_id, "when": "pass"})
    state["nodes"][auto_id] = {
        "id": auto_id,
        "kind": "builder",
        "skill": "toolkit",
        "status": "escalated",
        "iterations": 0,
        "max_iterations": 1,
        "last_result": None,
        "last_reason": f"gap from {source_node_id}: {reason}",
        "last_evidence": None,
    }
    state["nodes"][source_node_id]["status"] = "pending"
    next_nodes.append(auto_id)
    return f"escalate_builder:{auto_id}"


def _parse_argv(cmd: str | list[str]) -> list[str]:
    if isinstance(cmd, list):
        if not cmd or not all(isinstance(part, str) and part for part in cmd):
            raise ValueError("verify_cmd list must contain non-empty strings")
        return cmd
    if not isinstance(cmd, str) or not cmd.strip():
        raise ValueError("verify_cmd must be a non-empty string or argv list")
    argv = shlex.split(cmd, posix=(os.name != "nt"))
    if os.name == "nt":
        # On Windows shlex.split(..., posix=False) retains surrounding quotes on tokens.
        argv = [tok[1:-1] if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in {'"', "'"} else tok for tok in argv]
    if not argv:
        raise ValueError("verify_cmd parsed to an empty command")
    return argv


def run_node_check(state: dict[str, Any], node_id: str, timeout_s: int = DEFAULT_CHECK_TIMEOUT_S) -> dict[str, Any]:
    """Execute a node's verify_cmd without a shell and advance state from the real exit code."""
    if node_id not in state["nodes"]:
        raise ValueError(f"unknown node: {node_id!r}")
    node_def = next(n for n in state["graph"]["nodes"] if n["id"] == node_id)
    cmd = node_def.get("verify_cmd")
    argv = _parse_argv(cmd)

    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            argv,
            shell=False,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        duration_ms = int((time.monotonic() - t0) * 1000)
        output = (proc.stdout + ("\n" + proc.stderr if proc.stderr else "")).strip()
        if len(output) > MAX_OUTPUT_CHARS:
            output = output[:MAX_OUTPUT_CHARS] + "\n...[truncated]"
        result = "pass" if proc.returncode == 0 else "fail"
        reason = f"exit_code={proc.returncode}"
    except subprocess.TimeoutExpired:
        duration_ms = int((time.monotonic() - t0) * 1000)
        output = f"timed out after {timeout_s}s"
        result = "fail"
        reason = "timeout"

    return advance_state(state, node_id, result, evidence=output, reason=reason, duration_ms=duration_ms)


def _format_status(state: dict[str, Any]) -> str:
    lines = [
        f"run_id: {state['run_id']}",
        f"goal: {state['goal']}",
        f"status: {state['status']}",
        f"iterations: {state['total_iterations']}/{state['max_total_iterations']}",
        f"ready: {', '.join(ready_nodes(state)) or 'none'}",
        "nodes:",
    ]
    for nid, n in state["nodes"].items():
        extra = f" ({n['last_reason']})" if n.get("last_reason") else ""
        lines.append(
            f"  - {nid} [{n['kind']}] status={n['status']} iter={n['iterations']}/{n['max_iterations']} skill={n['skill']}{extra}"
        )
    if state.get("gaps"):
        lines.append("gaps:")
        for gap in state["gaps"]:
            lines.append(f"  - {gap['node_id']}: {gap['reason']}")
    return "\n".join(lines) + "\n"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Deterministic task graph and bounded-loop runner.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate", help="Validate a graph JSON file.")
    p_val.add_argument("graph", type=Path)

    p_scaf = sub.add_parser("scaffold-default", help="Emit the default execute -> verify -> builder graph.")
    p_scaf.add_argument("--goal", required=True)
    p_scaf.add_argument("--skill", default="workflow")
    p_scaf.add_argument("--verify-cmd", default=None)
    p_scaf.add_argument("--max-iterations", type=int, default=3)
    p_scaf.add_argument("--out", type=Path, default=None)

    p_comp = sub.add_parser("compile-route", help="Compile a /do or /d route JSON into a validated task graph.")
    p_comp.add_argument("--json-file", type=Path, required=True)
    p_comp.add_argument("--out", type=Path, default=None)
    p_comp.add_argument("--init-dir", type=Path, default=None)
    p_comp.add_argument("--run-id", default=None)

    p_init = sub.add_parser("init", help="Initialize a resumable graph run.")
    p_init.add_argument("graph", type=Path)
    p_init.add_argument("--state-dir", type=Path, default=Path(".graph"))
    p_init.add_argument("--run-id", default=None)

    p_status = sub.add_parser("status", help="Inspect current run status.")
    p_status.add_argument("state", type=Path)
    p_status.add_argument("--json", action="store_true", dest="as_json")

    p_adv = sub.add_parser("advance", help="Advance a node with pass, fail, or gap.")
    p_adv.add_argument("state", type=Path)
    p_adv.add_argument("--node", required=True)
    p_adv.add_argument("--result", required=True, choices=sorted(RESULTS))
    p_adv.add_argument("--evidence", default=None)
    p_adv.add_argument("--reason", default=None)

    p_chk = sub.add_parser("run-check", help="Run a node's verify_cmd and advance state.")
    p_chk.add_argument("state", type=Path)
    p_chk.add_argument("--node", required=True)
    p_chk.add_argument("--timeout", type=int, default=DEFAULT_CHECK_TIMEOUT_S)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "validate":
            graph = _load_json(args.graph)
            errors = validate_graph(graph)
            if errors:
                for err in errors:
                    print(f"[graph-loop] ERROR: {err}", file=sys.stderr)
                return 1
            print(f"[graph-loop] valid ({len(graph['nodes'])} nodes, {len(graph.get('edges', []))} edges)")
            return 0

        if args.command == "scaffold-default":
            graph = scaffold_default_graph(
                goal=args.goal,
                skill=args.skill,
                verify_cmd=args.verify_cmd,
                max_iterations=args.max_iterations,
            )
            payload = json.dumps(graph, indent=2) + "\n"
            if args.out:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(payload, encoding="utf-8")
                print(f"[graph-loop] wrote {args.out}")
            else:
                sys.stdout.write(payload)
            return 0

        if args.command == "compile-route":
            decision = _load_json(args.json_file)
            graph = compile_route(decision)
            if args.out:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(json.dumps(graph, indent=2) + "\n", encoding="utf-8")
            if args.init_dir:
                state_path, state = init_state(graph, args.init_dir, run_id=args.run_id)
                print(
                    json.dumps({"state_path": str(state_path), "run_id": state["run_id"], "ready": ready_nodes(state)})
                )
            else:
                sys.stdout.write(json.dumps(graph, indent=2) + "\n")
            return 0

        if args.command == "init":
            graph = _load_json(args.graph)
            state_path, state = init_state(graph, args.state_dir, run_id=args.run_id)
            print(json.dumps({"state_path": str(state_path), "run_id": state["run_id"], "ready": ready_nodes(state)}))
            return 0

        if args.command == "status":
            state = _load_json(args.state)
            if args.as_json:
                out = {
                    "run_id": state["run_id"],
                    "status": state["status"],
                    "total_iterations": state["total_iterations"],
                    "max_total_iterations": state["max_total_iterations"],
                    "ready": ready_nodes(state),
                    "nodes": state["nodes"],
                    "gaps": state.get("gaps", []),
                }
                print(json.dumps(out, indent=2))
            else:
                sys.stdout.write(_format_status(state))
            return 0

        if args.command == "advance":
            state = _load_json(args.state)
            event = advance_state(state, args.node, args.result, evidence=args.evidence, reason=args.reason)
            _save_json(args.state, state)
            print(json.dumps(event))
            return 0

        if args.command == "run-check":
            state = _load_json(args.state)
            event = run_node_check(state, args.node, timeout_s=args.timeout)
            _save_json(args.state, state)
            print(json.dumps(event))
            return 0 if event["result"] == "pass" else 1

    except FileNotFoundError as exc:
        print(f"[graph-loop] file not found: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"[graph-loop] {exc}", file=sys.stderr)
        return 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
