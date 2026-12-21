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
    python3 scripts/graph-loop.py advance <state.json> --node ID --result pass|fail|gap [--evidence TEXT] [--reason TEXT] [--retry NODE]
    python3 scripts/graph-loop.py run-check <state.json> --node ID [--timeout SECONDS] [--retry NODE]

Enforced here, not in prose: only a ready node advances; a node with verify_cmd
passes only through run-check; a rubric verify node passes only with evidence.

Exit codes:
    0 -- success (or check passed / graph valid)
    1 -- validation error, refused transition, or run-check failure
    2 -- invalid CLI usage, missing file, or a verify_cmd that cannot start
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

NODE_KINDS = frozenset({"task", "loop", "fanout", "verify", "builder"})
EDGE_WHEN = frozenset({"pass", "fail", "gap", "always"})
NODE_STATUSES = frozenset({"pending", "done", "blocked", "escalated"})
FORWARD = frozenset({"pass", "always"})
ON_FAIL_ACTIONS = frozenset({"retry", "stop", "builder"})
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
LOCK_TIMEOUT_S = 30.0
STATE_DIR_NAME = ".graph"
_RUN_ID_RE = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*")
_ENV_ASSIGN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_SCRIPT_DIR = Path(__file__).resolve().parent

# The builder gate runs the toolkit's own validator by absolute path, so it also works
# when the graph runs in another repository.
BUILDER_VERIFY_CMD = [
    sys.executable or "python3",
    str(_SCRIPT_DIR / "validate-references.py"),
    "--check-placeholders",
    "--check-size",
    "--check-skill-calls",
]


class CheckStartError(RuntimeError):
    """A verify_cmd could not start, so it says nothing about the work."""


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


def _load_state(path: Path) -> dict[str, Any]:
    """Load a run. Its events sit beside it, from any working directory and after a move."""
    state = _load_json(path)
    state["events_path"] = str(path.resolve().parent / "events.jsonl")
    return state


def _save_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, indent=2) + "\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _try_lock(fd: int) -> bool:
    """Take an exclusive lock without waiting. The OS drops it if the process dies."""
    try:
        if os.name == "nt":
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


@contextmanager
def _state_lock(state_path: Path) -> Iterator[None]:
    """Serialize load-change-save so parallel workers never drop each other's result."""
    if not state_path.is_file():
        raise FileNotFoundError(str(state_path))
    fd = os.open(state_path.with_suffix(".lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + LOCK_TIMEOUT_S
        while not _try_lock(fd):
            if time.monotonic() >= deadline:
                raise ValueError(f"state lock busy for {LOCK_TIMEOUT_S:g}s: {state_path}")
            time.sleep(0.02)
        yield
    finally:
        os.close(fd)


def _keep_out_of_git(directory: Path) -> None:
    """Make a run-state directory ignore itself, in whichever repository it sits."""
    marker = directory / ".gitignore"
    if not marker.exists():
        directory.mkdir(parents=True, exist_ok=True)
        marker.write_text("*\n", encoding="utf-8")


def _write_graph(path: Path, graph: dict[str, Any]) -> None:
    if path.parent.name == STATE_DIR_NAME:
        _keep_out_of_git(path.parent)
    _save_json(path, graph)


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
        if node_id in ON_FAIL_ACTIONS - {"builder"}:
            errors.append(f"node id {node_id!r} is reserved for on_fail")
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

    # Forward (pass/always) edges carry the order, so they must not form a cycle.
    # Loop-backs use `fail` edges or on_fail and must return to an earlier node.
    deps = _dependency_map({"nodes": list(node_map.values()), "edges": [e for e in edges if _edge_ok(e, node_map)]})
    cycle = _find_cycle(deps)
    if cycle:
        errors.append(f"pass/always edges form a cycle through {cycle}: loop back with a fail edge instead")
    for src, targets in outgoing.items():
        for dst, when in targets:
            dst_builder = node_map[dst].get("kind") == "builder"
            if when == "gap" and not dst_builder:
                errors.append(f"node {src!r}: gap edge must target a builder node, not {dst!r}")
            if when in FORWARD and dst_builder:
                errors.append(f"node {src!r}: builder node {dst!r} runs only on a gap edge, not on {when!r}")
            if when == "fail" and dst != src and not cycle and dst not in _ancestors(deps, src):
                errors.append(f"node {src!r}: fail edge must target an earlier node, not {dst!r}")
    for node_id, node in node_map.items():
        on_fail = node.get("on_fail")
        if not isinstance(on_fail, str) or on_fail in ON_FAIL_ACTIONS:
            continue
        if on_fail not in node_map:
            errors.append(f"node {node_id!r}: on_fail references unknown node {on_fail!r}")
        elif on_fail != node_id and not cycle and on_fail not in _ancestors(deps, node_id):
            errors.append(f"node {node_id!r}: on_fail must name an earlier node, not {on_fail!r}")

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
        if has_verify_cmd:
            try:
                _parse_steps(node["verify_cmd"])
            except ValueError as exc:
                errors.append(f"node {node_id!r}: {exc}")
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

    for src, targets in outgoing.items():
        for dst, when in targets:
            if src == dst and when in {"pass", "always"}:
                errors.append(f"node {src!r}: self-loop on {when!r} is not allowed")

    return errors


def _edge_ok(edge: Any, node_map: dict[str, dict[str, Any]]) -> bool:
    return isinstance(edge, dict) and edge.get("from") in node_map and edge.get("to") in node_map


def _find_cycle(deps: dict[str, list[str]]) -> str | None:
    """Return one node on a dependency cycle, or None."""
    left = {nid: set(srcs) - {nid} for nid, srcs in deps.items()}
    while left:
        free = [nid for nid, srcs in left.items() if not srcs]
        if not free:
            return sorted(left)[0]
        for nid in free:
            del left[nid]
        for srcs in left.values():
            srcs.difference_update(free)
    return None


def _ancestors(deps: dict[str, list[str]], node_id: str) -> set[str]:
    """Every node that must finish before node_id."""
    seen: set[str] = set()
    stack = list(deps.get(node_id, []))
    while stack:
        nid = stack.pop()
        if nid not in seen:
            seen.add(nid)
            stack.extend(deps.get(nid, []))
    return seen


def _has_verify_cmd(cmd: Any) -> bool:
    """True when a gate is named, valid or not. A bad one is an error, never a missing gate."""
    return cmd is not None and not (isinstance(cmd, str) and not cmd.strip())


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
        "skill": None if verify_cmd else skill,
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
        "verify_cmd": list(BUILDER_VERIFY_CMD),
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


def _extract_verify_cmd(decision: dict[str, Any]) -> tuple[str | list[str] | None, str | None]:
    """Return (command, note): a gate that can run, or None and why the rubric is used.

    A command is named, never guessed: `verify_cmd`, or acceptance that starts with a
    command in backticks. English can start with a real command ("make sure ..."), so
    any other text is a rubric.
    """
    direct = decision.get("verify_cmd")
    if _has_verify_cmd(direct):
        _parse_steps(direct)
        return direct, None
    raw_spec = decision.get("task_spec")
    spec: dict[str, Any] = raw_spec if isinstance(raw_spec, dict) else {}
    acceptance = spec.get("acceptance")
    if not isinstance(acceptance, str) or not acceptance.strip():
        return None, None
    quoted = re.match(r"\s*`([^`]+)`", acceptance)
    if not quoted:
        return None, "set verify_cmd to gate on a command"
    command = quoted.group(1).strip()
    try:
        _parse_steps(command)
    except ValueError as exc:
        return None, str(exc)
    return command, None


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
    verify_cmd, gate_note = _extract_verify_cmd(decision)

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
        # Any worker may own the failure: all of them loop back unless --retry names one.
        back_targets = [f"worker-{idx}" for idx in range(1, len(workers) + 1)]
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
        back_targets = ["execute"]

    verify_gate_kind = "command" if verify_cmd else "rubric"
    verify_node: dict[str, Any] = {
        "id": "verify",
        "kind": "verify",
        "skill": None if verify_gate_kind == "command" else skill,
        "stack": [] if verify_gate_kind == "command" else stack,
        "description": "Verify acceptance criteria against observed output",
        "gate_kind": verify_gate_kind,
        "max_iterations": max_iter,
        "on_fail": back_targets[0] if len(back_targets) == 1 else None,
    }
    if verify_cmd:
        verify_node["verify_cmd"] = verify_cmd
    elif gate_note:
        verify_node["gate_note"] = gate_note
    nodes.append(verify_node)
    edges.extend({"from": "verify", "to": target, "when": "fail"} for target in back_targets)
    edges.append({"from": "verify", "to": "builder", "when": "gap"})

    builder_node: dict[str, Any] = {
        "id": "builder",
        "kind": "builder",
        "skill": "toolkit",
        "stack": [],
        "description": "Scaffold missing skill, reference, or workflow behind verification gate",
        "max_iterations": 1,
        "on_fail": "stop",
        "verify_cmd": list(BUILDER_VERIFY_CMD),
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
    cmd = verify_node.get("verify_cmd")
    gate_detail = shlex.join(cmd) if isinstance(cmd, list) else cmd
    if not gate_detail:
        gate_detail = f"no command gate: {verify_node.get('gate_note') or 'no verify_cmd provided'}"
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
    """Map each node to the nodes it waits for: sources of its pass/always edges.

    Node order in the file never matters. Builder nodes run out of band on a gap,
    so edges from them are returns, not prerequisites.
    """
    kinds = {n["id"]: n.get("kind") for n in graph["nodes"]}
    deps: dict[str, list[str]] = {nid: [] for nid in kinds}
    for edge in graph.get("edges", []):
        src, dst = edge["from"], edge["to"]
        if edge.get("when", "pass") in FORWARD and kinds[src] != "builder" and src not in deps[dst]:
            deps[dst].append(src)
    return deps


def init_state(graph: dict[str, Any], state_dir: Path, run_id: str | None = None) -> tuple[Path, dict[str, Any]]:
    """Validate graph, create run directory, persist state.json, and log start event."""
    errors = validate_graph(graph)
    if errors:
        raise ValueError("invalid graph: " + "; ".join(errors))

    if run_id is not None and not _RUN_ID_RE.fullmatch(run_id):
        raise ValueError(f"invalid run id {run_id!r}: use letters, digits, '.', '_' and '-'")
    ts_slug = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = run_id or f"{ts_slug}-{_slug(graph['goal'])}"
    state_dir.mkdir(parents=True, exist_ok=True)
    rid, attempt = base, 1
    while True:
        run_dir = state_dir / rid
        try:
            run_dir.mkdir()
            break
        except FileExistsError:
            if run_id is not None:
                raise ValueError(
                    f"run {rid!r} already exists: resume {run_dir / 'state.json'} or pass another --run-id"
                ) from None
            attempt += 1
            rid = f"{base}-{attempt}"
    _keep_out_of_git(state_dir if state_dir.name == STATE_DIR_NAME else run_dir)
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
        "events_path": str(events_path.resolve()),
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


def _edge_whens(graph: dict[str, Any], src: str, dst: str) -> set[str]:
    return {e.get("when", "pass") for e in graph.get("edges", []) if e["from"] == src and e["to"] == dst}


def ready_nodes(state: dict[str, Any]) -> list[str]:
    """Return the node IDs that may advance now.

    A `pass` dependency needs its source done. An `always` dependency also accepts a
    source that is blocked, so a cleanup or report node still runs after a failure;
    once anything is blocked, only those nodes stay ready.
    """
    graph, nodes = state["graph"], state["nodes"]
    if state["total_iterations"] >= state["max_total_iterations"]:
        return []
    deps = _dependency_map(graph)
    any_blocked = any(n["status"] == "blocked" for n in nodes.values())
    ready: list[str] = []
    for nid, nstate in nodes.items():
        if nstate["kind"] == "builder":
            if nstate["status"] == "escalated" and not any_blocked:
                ready.append(nid)
            continue
        waiting_on = nstate.get("waiting_on")
        if nstate["status"] != "pending" or (waiting_on and nodes[waiting_on]["status"] == "escalated"):
            continue
        after_failure = False
        for dep in deps[nid]:
            status = nodes[dep]["status"]
            if status == "blocked" and "always" in _edge_whens(graph, dep, nid):
                after_failure = True
            elif status != "done":
                break
        else:
            if after_failure or not any_blocked:
                ready.append(nid)
    return ready


def _not_ready_reason(state: dict[str, Any], node_id: str) -> str:
    nstate = state["nodes"][node_id]
    if state["total_iterations"] >= state["max_total_iterations"]:
        return "the run's iteration budget is spent"
    if nstate["status"] in {"done", "blocked"}:
        return f"it is already {nstate['status']}"
    if any(n["status"] == "blocked" for n in state["nodes"].values()):
        return "the run is blocked"
    if nstate["kind"] == "builder":
        return "a builder runs only after a gap"
    waiting_on = nstate.get("waiting_on")
    if waiting_on and state["nodes"][waiting_on]["status"] == "escalated":
        return f"it waits for {waiting_on}"
    waits = [d for d in _dependency_map(state["graph"])[node_id] if state["nodes"][d]["status"] != "done"]
    return f"it waits for {', '.join(waits)}"


def _require_ready(state: dict[str, Any], node_id: str) -> dict[str, Any]:
    """Return the node definition, or refuse a node whose turn has not come."""
    if node_id not in state["nodes"]:
        raise ValueError(f"unknown node: {node_id!r}")
    ready = ready_nodes(state)
    if node_id not in ready:
        raise ValueError(
            f"node {node_id!r} is not ready: {_not_ready_reason(state, node_id)} (ready: {', '.join(ready) or 'none'})"
        )
    return next(n for n in state["graph"]["nodes"] if n["id"] == node_id)


def _update_run_status(state: dict[str, Any]) -> None:
    nodes = state["nodes"]
    required = [n for n in nodes.values() if n["kind"] != "builder"]
    if any(n["status"] == "blocked" for n in nodes.values()):
        state["status"] = "blocked"
    elif all(n["status"] == "done" for n in required):
        state["status"] = "done"
    elif state["total_iterations"] >= state["max_total_iterations"]:
        state["status"] = "blocked"
    else:
        state["status"] = "running"


def _touch(node_state: dict[str, Any], status: str) -> None:
    """Set a status and a new revision, so a check that started earlier is refused as stale."""
    node_state["status"] = status
    node_state["rev"] = node_state.get("rev", 0) + 1


def _reopen(state: dict[str, Any], targets: list[str]) -> str | None:
    """Set targets and everything downstream of them to pending.

    Return the first finished node that has no iterations left. In that case, block it.
    """
    deps = _dependency_map(state["graph"])
    reopened = [
        nid
        for nid, n in state["nodes"].items()
        if n["kind"] != "builder" and (nid in targets or _ancestors(deps, nid) & set(targets))
    ]
    for nid in reopened:
        nstate = state["nodes"][nid]
        if nstate["status"] == "done" and nstate["iterations"] >= nstate["max_iterations"]:
            _touch(nstate, "blocked")
            return nid
    for nid in reopened:
        _touch(state["nodes"][nid], "pending")
    return None


def _loop_back_targets(state: dict[str, Any], node_def: dict[str, Any]) -> list[str]:
    if any(n["status"] == "blocked" for n in state["nodes"].values()):
        return []  # A cleanup node runs after a failure. It must not revive the blocked node.
    if node_def["kind"] == "builder":
        return []  # A builder has nothing before it. It retries in place while its source waits.
    on_fail = node_def.get("on_fail")
    if on_fail not in ON_FAIL_ACTIONS and on_fail in state["nodes"]:
        return [on_fail]
    edges = state["graph"].get("edges", [])
    return [e["to"] for e in edges if e["from"] == node_def["id"] and e.get("when", "pass") == "fail"]


def advance_state(
    state: dict[str, Any],
    node_id: str,
    result: str,
    evidence: str | None = None,
    reason: str | None = None,
    duration_ms: int = 0,
    retry: list[str] | None = None,
    checked: bool = False,
    rev: int | None = None,
) -> dict[str, Any]:
    """Advance one ready node and return the transition summary.

    ``checked`` is set only by run_node_check, which saw the real exit code. ``retry``
    narrows a failure to the earlier nodes that caused it. ``rev`` is the node revision
    the check started from.
    """
    if result not in RESULTS:
        raise ValueError(f"invalid result {result!r} (expected one of {sorted(RESULTS)})")
    node_def = _require_ready(state, node_id)
    node_state = state["nodes"][node_id]
    if rev is not None and rev != node_state.get("rev", 0):
        raise ValueError(f"node {node_id!r} changed while its check ran: run the check again")
    if result == "pass" and not checked:
        if _has_verify_cmd(node_def.get("verify_cmd")):
            raise ValueError(f"node {node_id!r} has a verify_cmd: only `run-check --node {node_id}` can pass it")
        if node_def["kind"] == "verify" and not (evidence or "").strip():
            raise ValueError(f"rubric node {node_id!r} needs --evidence: say what was checked and what it showed")
    if result == "gap" and node_state["kind"] == "builder":
        raise ValueError(f"builder node {node_id!r} cannot report a gap: use fail")

    back_targets = _loop_back_targets(state, node_def)
    if retry:
        allowed = _ancestors(_dependency_map(state["graph"]), node_id)
        unknown = [r for r in retry if r not in allowed]
        if result != "fail" and not checked:
            raise ValueError("--retry applies only to a fail result")
        if unknown:
            raise ValueError(f"--retry must name nodes before {node_id!r}: {', '.join(unknown)}")
        if any(n["status"] == "blocked" for n in state["nodes"].values()):
            raise ValueError("the run is blocked: --retry cannot reopen it")
        back_targets = list(dict.fromkeys(retry))

    if result != "gap":  # A gap is not an attempt. It is limited to one per node instead.
        node_state["iterations"] += 1
    state["total_iterations"] += 1
    node_state["last_result"] = result
    node_state["last_evidence"] = evidence
    node_state["last_reason"] = reason
    state["updated_at"] = _utc_now()

    on_fail = node_def.get("on_fail")
    is_builder = node_state["kind"] == "builder"
    spent = node_state["iterations"] >= node_state["max_iterations"]
    transition = result
    if result == "pass":
        _touch(node_state, "done")
        if is_builder:
            for nstate in state["nodes"].values():
                if nstate.get("waiting_on") == node_id:
                    nstate["waiting_on"] = None
            edges = state["graph"].get("edges", [])
            exhausted = _reopen(
                state, [e["to"] for e in edges if e["from"] == node_id and e.get("when", "pass") in FORWARD]
            )
            if exhausted:
                transition = f"max_iterations_exhausted:{exhausted}"
    elif result == "gap":
        transition = _escalate_gap(state, node_id, reason or "capability_gap")
    elif on_fail == "builder" and not is_builder and (spent or not back_targets):
        transition = _escalate_gap(state, node_id, reason or "failed")
    elif spent:
        _touch(node_state, "blocked")
        transition = "max_iterations_exhausted"
    elif back_targets:
        _touch(node_state, "pending")
        exhausted = _reopen(state, back_targets)
        transition = f"max_iterations_exhausted:{exhausted}" if exhausted else f"loop_back:{','.join(back_targets)}"
    elif on_fail == "stop":
        _touch(node_state, "blocked")
        transition = "stopped_on_fail"
    else:
        # A builder stays escalated, so the node that needs it keeps waiting.
        _touch(node_state, "escalated" if is_builder else "pending")
        transition = "retry"

    _update_run_status(state)
    event = {
        "ts": _utc_now(),
        "run_id": state["run_id"],
        "event": "node_advance",
        "node_id": node_id,
        "iteration": node_state["iterations"],
        "result": result,
        "transition": transition,
        "next_nodes": ready_nodes(state),
        "run_status": state["status"],
        "reason": reason,
        "duration_ms": duration_ms,
    }
    _append_event(Path(state["events_path"]), event)
    return event


def _escalate_gap(state: dict[str, Any], source_id: str, reason: str) -> str:
    """Send a capability gap to a builder node, once per source node. The source waits for it."""
    nodes = state["nodes"]
    if any(g.get("node_id") == source_id for g in state["gaps"]):
        _touch(nodes[source_id], "blocked")
        return "gap_already_escalated"
    state["gaps"].append({"key": f"{source_id}:{reason}", "node_id": source_id, "reason": reason, "ts": _utc_now()})

    edges = state["graph"].setdefault("edges", [])
    wired = [e["to"] for e in edges if e["from"] == source_id and e.get("when") == "gap"]
    target = next(iter(wired or [nid for nid, n in nodes.items() if n["kind"] == "builder"]), None)
    if target is None:
        target = f"builder-{_slug(source_id, 20)}"
        while target in nodes:
            target += "-x"
        state["graph"]["nodes"].append(
            {
                "id": target,
                "kind": "builder",
                "skill": "toolkit",
                "description": f"Auto-escalated builder for gap in {source_id}: {reason}",
                "max_iterations": 1,
                "on_fail": "stop",
                "verify_cmd": list(BUILDER_VERIFY_CMD),
            }
        )
        nodes[target] = {
            "id": target,
            "kind": "builder",
            "skill": "toolkit",
            "status": "pending",
            "iterations": 0,
            "max_iterations": 1,
            "last_result": None,
            "last_reason": None,
            "last_evidence": None,
        }
    note = f"gap from {source_id}: {reason}"
    if nodes[target]["status"] == "escalated":
        note = f"{nodes[target]['last_reason']}; {note}"
    else:
        nodes[target]["iterations"] = 0  # The builder budget covers one escalation.
    nodes[target]["last_reason"] = note
    _touch(nodes[target], "escalated")
    nodes[source_id]["waiting_on"] = target
    _touch(nodes[source_id], "pending")
    return f"escalate_builder:{target}"


def _split_steps(cmd: str) -> list[str]:
    """Split on unquoted `&&`. Refuse any other unquoted shell syntax: no shell runs the command."""
    parts, buf, quote, i = [], "", "", 0
    while i < len(cmd):
        c = cmd[i]
        if c == "\\" and quote != "'" and os.name != "nt":
            buf += cmd[i : i + 2]
            i += 2
            continue
        if quote:
            quote = "" if c == quote else quote
        elif c in "'\"":
            quote = c
        elif cmd.startswith("&&", i):
            parts.append(buf)
            buf = ""
            i += 2
            continue
        elif c in "|&;<>()*?`\n":
            raise ValueError(f"verify_cmd uses shell syntax {c!r}: no shell runs it, so put it in a script")
        if quote != "'" and c == "$" and re.match(r"[A-Za-z_{(]", cmd[i + 1 : i + 2]):
            raise ValueError("verify_cmd uses shell expansion '$': no shell runs it, so put it in a script")
        buf += c
        i += 1
    return [*parts, buf]


def _parse_argv(cmd: str) -> list[str]:
    argv = shlex.split(cmd, posix=(os.name != "nt"))
    if os.name == "nt":
        # On Windows shlex.split(..., posix=False) retains surrounding quotes on tokens.
        argv = [tok[1:-1] if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in {'"', "'"} else tok for tok in argv]
    return argv


def _parse_steps(cmd: str | list[str]) -> list[dict[str, Any]]:
    """Parse a verify_cmd into steps of {argv, env}. A step may be `cd DIR`."""
    if isinstance(cmd, list):
        if not cmd or not all(isinstance(part, str) for part in cmd) or not cmd[0].strip():
            raise ValueError("verify_cmd list must be strings and start with a command")
        if cmd[0] == "cd":
            raise ValueError("verify_cmd list cannot start with cd: use the string form `cd DIR && command`")
        return [{"argv": list(cmd), "env": {}}]
    if not isinstance(cmd, str) or not cmd.strip():
        raise ValueError("verify_cmd must be a non-empty string or argv list")
    steps: list[dict[str, Any]] = []
    for part in _split_steps(cmd):
        argv = _parse_argv(part)
        env: dict[str, str] = {}
        while argv and _ENV_ASSIGN_RE.match(argv[0]):
            key, _, value = argv.pop(0).partition("=")
            env[key] = value
        if not argv:
            raise ValueError("verify_cmd has an empty step")
        if argv[0] == "cd" and len(argv) != 2:
            raise ValueError("verify_cmd: cd takes one directory")
        steps.append({"argv": argv, "env": env})
    if all(step["argv"][0] == "cd" for step in steps):
        raise ValueError("verify_cmd only changes directory: it checks nothing")
    return steps


def _resolve_program(name: str) -> str | None:
    """Find a command on PATH, then beside the running Python (a venv that is not activated)."""
    return shutil.which(name) or shutil.which(name, path=str(Path(sys.executable).parent))


def _run_steps(steps: list[dict[str, Any]], timeout_s: int) -> tuple[str, str, str]:
    """Run steps in order without a shell and stop at the first failure. Return (result, reason, output)."""
    deadline = time.monotonic() + timeout_s
    cwd = Path.cwd()
    output = ""
    for step in steps:
        argv = step["argv"]
        if argv[0] == "cd":
            cwd = cwd / argv[1]
            if not cwd.is_dir():
                raise CheckStartError(f"verify_cmd cannot start: no directory {str(cwd)!r}")
            continue
        program = argv[0] if "/" in argv[0] or os.sep in argv[0] else _resolve_program(argv[0])
        if program is None:
            raise CheckStartError(f"verify_cmd cannot start: {argv[0]!r} is not installed")
        if not Path(program).is_absolute():
            program = str(cwd / program)
        try:
            proc = subprocess.run(
                [program, *argv[1:]],
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(0.001, deadline - time.monotonic()),
                check=False,
                cwd=cwd,
                env={**os.environ, **step["env"]},
            )
        except subprocess.TimeoutExpired:
            return "fail", "timeout", f"{output}\ntimed out after {timeout_s}s".strip()
        except OSError as exc:
            raise CheckStartError(f"verify_cmd cannot start: {exc}") from exc
        output = f"{output}\n{proc.stdout}\n{proc.stderr}".strip()
        if proc.returncode != 0:
            return "fail", f"exit_code={proc.returncode}", output
    return "pass", "exit_code=0", output


def _clip(output: str) -> str:
    """Keep the start and the end: test runners print the verdict last."""
    if len(output) <= MAX_OUTPUT_CHARS:
        return output
    half = MAX_OUTPUT_CHARS // 2
    return f"{output[:half]}\n...[truncated]...\n{output[-half:]}"


def _run_check(state: dict[str, Any], node_id: str, timeout_s: int) -> dict[str, Any]:
    """Run a ready node's verify_cmd. Return the keyword arguments for advance_state."""
    node_def = _require_ready(state, node_id)
    if not _has_verify_cmd(node_def.get("verify_cmd")):
        raise ValueError(f"node {node_id!r} has no verify_cmd: use advance")
    t0 = time.monotonic()
    try:
        result, reason, output = _run_steps(_parse_steps(node_def["verify_cmd"]), timeout_s)
    except CheckStartError as exc:
        # The check never ran, so the node keeps its iterations.
        _append_event(
            Path(state["events_path"]),
            {
                "ts": _utc_now(),
                "run_id": state["run_id"],
                "event": "check_not_started",
                "node_id": node_id,
                "reason": str(exc),
            },
        )
        raise
    return {
        "result": result,
        "evidence": _clip(output),
        "reason": reason,
        "duration_ms": int((time.monotonic() - t0) * 1000),
        "checked": True,
        "rev": state["nodes"][node_id].get("rev", 0),
    }


def run_node_check(
    state: dict[str, Any], node_id: str, timeout_s: int = DEFAULT_CHECK_TIMEOUT_S, retry: list[str] | None = None
) -> dict[str, Any]:
    """Run a node's verify_cmd without a shell and advance state from the real exit code."""
    return advance_state(state, node_id, retry=retry, **_run_check(state, node_id, timeout_s))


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
            f"  - {nid} [{n['kind']}] status={n['status']} iter={n['iterations']}/{n['max_iterations']} skill={n['skill'] or 'none'}{extra}"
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
    p_adv.add_argument(
        "--retry", action="append", metavar="NODE", help="On fail, loop back to this earlier node only (repeatable)."
    )

    p_chk = sub.add_parser("run-check", help="Run a node's verify_cmd and advance state.")
    p_chk.add_argument("state", type=Path)
    p_chk.add_argument("--node", required=True)
    p_chk.add_argument("--timeout", type=int, default=DEFAULT_CHECK_TIMEOUT_S)
    p_chk.add_argument(
        "--retry", action="append", metavar="NODE", help="If the check fails, loop back to this earlier node only."
    )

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
                _write_graph(args.out, graph)
                print(f"[graph-loop] wrote {args.out}")
            else:
                sys.stdout.write(payload)
            return 0

        if args.command == "compile-route":
            decision = _load_json(args.json_file)
            graph = compile_route(decision)
            if args.out:
                _write_graph(args.out, graph)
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
            state = _load_state(args.state)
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
            with _state_lock(args.state):
                state = _load_state(args.state)
                event = advance_state(
                    state, args.node, args.result, evidence=args.evidence, reason=args.reason, retry=args.retry
                )
                _save_json(args.state, state)
            print(json.dumps(event))
            return 0

        if args.command == "run-check":
            # The command runs outside the lock so a slow check never stalls other workers.
            # advance_state checks readiness again, so a second run of the same check is refused.
            outcome = _run_check(_load_state(args.state), args.node, args.timeout)
            with _state_lock(args.state):
                state = _load_state(args.state)
                event = advance_state(state, args.node, retry=args.retry, **outcome)
                _save_json(args.state, state)
            print(json.dumps(event))
            return 0 if event["result"] == "pass" else 1

    except FileNotFoundError as exc:
        print(f"[graph-loop] file not found: {exc}", file=sys.stderr)
        return 2
    except CheckStartError as exc:
        print(f"[graph-loop] {exc}. Fix the command in the graph, then init a new run", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"[graph-loop] {exc}", file=sys.stderr)
        return 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
