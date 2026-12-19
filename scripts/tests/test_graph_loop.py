"""Tests for scripts/graph-loop.py deterministic graph and bounded-loop runner."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "graph-loop.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("graph_loop", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["graph_loop"] = module
    spec.loader.exec_module(module)
    return module


gl = _load_module()


def test_scaffold_default_is_valid() -> None:
    graph = gl.scaffold_default_graph("fix flaky test", skill="testing", verify_cmd="pytest -q")
    assert gl.validate_graph(graph) == []
    ids = [n["id"] for n in graph["nodes"]]
    assert ids == ["execute", "verify", "builder"]


def test_validate_catches_dangling_edge_and_builder_without_verify() -> None:
    graph = {
        "goal": "bad graph",
        "nodes": [
            {"id": "a", "kind": "task"},
            {"id": "b", "kind": "builder"},
            {"id": "v", "kind": "verify"},
            {"id": "l", "kind": "loop"},
        ],
        "edges": [{"from": "a", "to": "missing", "when": "pass"}],
    }
    errors = gl.validate_graph(graph)
    assert any("missing" in err for err in errors)
    assert any("builder node 'b'" in err for err in errors)
    assert any("verify node 'v'" in err for err in errors)
    assert any("loop node 'l'" in err for err in errors)


def test_validate_allows_explicit_rubric_verify_node() -> None:
    graph = {
        "goal": "subjective copy edit",
        "nodes": [
            {"id": "execute", "kind": "loop"},
            {"id": "verify", "kind": "verify", "gate_kind": "rubric"},
        ],
        "edges": [
            {"from": "execute", "to": "verify", "when": "pass"},
            {"from": "verify", "to": "execute", "when": "fail"},
        ],
    }
    assert gl.validate_graph(graph) == []


def test_validate_rejects_pass_self_loop() -> None:
    graph = {
        "goal": "self loop",
        "nodes": [{"id": "a", "kind": "task"}],
        "edges": [{"from": "a", "to": "a", "when": "pass"}],
    }
    errors = gl.validate_graph(graph)
    assert any("self-loop" in err for err in errors)


def test_loop_back_and_complete(tmp_path: Path) -> None:
    graph = gl.scaffold_default_graph("implement parser", skill="programming", max_iterations=3)
    state_path, state = gl.init_state(graph, tmp_path, run_id="r1")
    assert gl.ready_nodes(state) == ["execute"]

    gl.advance_state(state, "execute", "pass")
    assert gl.ready_nodes(state) == ["verify"]

    ev = gl.advance_state(state, "verify", "fail", reason="unit test failed")
    assert ev["transition"] == "loop_back:execute"
    assert gl.ready_nodes(state) == ["execute"]

    gl.advance_state(state, "execute", "pass")
    gl.advance_state(state, "verify", "pass")
    assert state["status"] == "done"

    events = [json.loads(line) for line in Path(state["events_path"]).read_text(encoding="utf-8").splitlines()]
    assert len(events) == 5
    assert state_path.exists()


def test_max_iterations_blocks_run(tmp_path: Path) -> None:
    graph = gl.scaffold_default_graph("stuck task", skill="workflow", max_iterations=2)
    _, state = gl.init_state(graph, tmp_path, run_id="r2")

    gl.advance_state(state, "execute", "fail", reason="attempt 1")
    assert state["status"] == "running"

    ev = gl.advance_state(state, "execute", "fail", reason="attempt 2")
    assert ev["transition"] == "max_iterations_exhausted"
    assert state["status"] == "blocked"
    assert state["nodes"]["execute"]["status"] == "blocked"


def test_gap_escalates_to_builder_then_re_verifies(tmp_path: Path) -> None:
    graph = gl.scaffold_default_graph("novel task", skill="workflow", max_iterations=3)
    _, state = gl.init_state(graph, tmp_path, run_id="r3")

    ev = gl.advance_state(state, "execute", "gap", reason="missing domain skill")
    assert ev["transition"] == "escalate_builder:builder"
    assert "builder" in gl.ready_nodes(state)
    assert len(state["gaps"]) == 1

    # Duplicate gap on same node must not infinite-loop.
    ev2 = gl.advance_state(state, "execute", "gap", reason="still missing")
    assert ev2["transition"] == "gap_already_escalated"
    assert state["status"] == "blocked"

    # Reset for clean builder -> verify -> done path
    _, state2 = gl.init_state(graph, tmp_path, run_id="r4")
    gl.advance_state(state2, "execute", "gap", reason="missing skill")
    gl.advance_state(state2, "builder", "pass", evidence="skill validated")
    gl.advance_state(state2, "execute", "pass")
    gl.advance_state(state2, "verify", "pass")
    assert state2["status"] == "done"


def test_auto_spawns_builder_node_when_none_wired(tmp_path: Path) -> None:
    graph = {
        "goal": "gap without wired builder",
        "nodes": [{"id": "work", "kind": "task"}],
        "edges": [],
    }
    _, state = gl.init_state(graph, tmp_path, run_id="r5")
    ev = gl.advance_state(state, "work", "gap", reason="no helper exists")
    assert ev["transition"].startswith("escalate_builder:builder-")
    builder_id = ev["next_nodes"][0]
    assert state["nodes"][builder_id]["kind"] == "builder"
    assert state["nodes"][builder_id]["status"] == "escalated"


def test_parallel_fanout_barrier(tmp_path: Path) -> None:
    graph = {
        "goal": "parallel fanout",
        "nodes": [
            {"id": "part_a", "kind": "task"},
            {"id": "part_b", "kind": "task"},
            {"id": "join", "kind": "verify", "verify_cmd": f'"{sys.executable}" -c "import sys; sys.exit(0)"'},
        ],
        "edges": [
            {"from": "part_a", "to": "join", "when": "pass"},
            {"from": "part_b", "to": "join", "when": "pass"},
        ],
    }
    _, state = gl.init_state(graph, tmp_path, run_id="r6")
    assert sorted(gl.ready_nodes(state)) == ["part_a", "part_b"]
    gl.advance_state(state, "part_a", "pass")
    assert gl.ready_nodes(state) == ["part_b"]
    gl.advance_state(state, "part_b", "pass")
    assert gl.ready_nodes(state) == ["join"]
    gl.advance_state(state, "join", "pass")
    assert state["status"] == "done"


def test_run_check_executes_real_command(tmp_path: Path) -> None:
    graph = gl.scaffold_default_graph(
        "check exit code",
        skill="testing",
        verify_cmd=f'"{sys.executable}" -c "import sys; sys.exit(0)"',
    )
    _, state = gl.init_state(graph, tmp_path, run_id="r7")
    gl.advance_state(state, "execute", "pass")
    ev = gl.run_node_check(state, "verify")
    assert ev["result"] == "pass"
    assert state["status"] == "done"

    graph_fail = gl.scaffold_default_graph(
        "check fail exit code",
        skill="testing",
        verify_cmd=f'"{sys.executable}" -c "import sys; print(\'boom\'); sys.exit(1)"',
        max_iterations=2,
    )
    _, state_fail = gl.init_state(graph_fail, tmp_path, run_id="r8")
    gl.advance_state(state_fail, "execute", "pass")
    ev_fail = gl.run_node_check(state_fail, "verify")
    assert ev_fail["result"] == "fail"
    assert ev_fail["transition"] == "loop_back:execute"
    assert "boom" in state_fail["nodes"]["verify"]["last_evidence"]


def test_cli_roundtrip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    graph_file = tmp_path / "g.json"
    assert gl.main(["scaffold-default", "--goal", "cli smoke", "--out", str(graph_file)]) == 0
    assert gl.main(["validate", str(graph_file)]) == 0
    assert gl.main(["init", str(graph_file), "--state-dir", str(tmp_path / "state"), "--run-id", "cli1"]) == 0
    out = capsys.readouterr().out
    assert "cli1" in out
    state_file = tmp_path / "state" / "cli1" / "state.json"
    assert gl.main(["status", str(state_file)]) == 0
    assert "ready: execute" in capsys.readouterr().out


def test_compile_route_single_and_stack() -> None:
    decision = {
        "skill": "testing",
        "stack": ["programming", "decisions"],
        "complexity": "medium",
        "task_spec": {
            "intent": "add regression test",
            "acceptance": "pytest -q -> all pass",
        },
    }
    graph = gl.compile_route(decision)
    assert gl.validate_graph(graph) == []
    assert [n["id"] for n in graph["nodes"]] == ["execute", "verify", "builder"]
    assert graph["nodes"][0]["stack"] == ["programming", "decisions"]
    assert graph["nodes"][1]["gate_kind"] == "command"
    assert graph["nodes"][1]["verify_cmd"] == "pytest -q"
    assert graph["nodes"][1]["skill"] is None
    assert graph["nodes"][1]["stack"] == []
    summary = gl.format_graph_summary(graph)
    assert "Auto Graph Plan" in summary
    assert "programming, decisions" in summary
    assert "(no skills)" in summary


def test_compile_route_multi_worker_fanout_and_rubric() -> None:
    decision = {
        "skill": "review",
        "stack": ["security"],
        "complexity": "complex",
        "workers": [
            {"skill": "review", "scope": "auth layer", "stack": ["security"]},
            {"skill": "testing", "scope": "edge cases"},
        ],
        "task_spec": {"intent": "audit PR"},
    }
    graph = gl.compile_route(decision)
    assert gl.validate_graph(graph) == []
    ids = [n["id"] for n in graph["nodes"]]
    assert ids == ["worker-1", "worker-2", "verify", "builder"]
    # Workers hold only their own scoped stack (no cross-worker leakage).
    assert graph["nodes"][0]["stack"] == ["security"]
    assert graph["nodes"][1]["stack"] == []
    assert graph["nodes"][2]["gate_kind"] == "rubric"
    assert graph["nodes"][2]["skill"] == "review"
    summary = gl.format_graph_summary(graph)
    assert "[worker-1, worker-2] -> verify" in summary
    assert "Worker skills:" in summary


def test_orchestrator_suppresses_main_thread_skills() -> None:
    bd_path = Path(__file__).resolve().parent.parent / "build-dispatch.py"
    spec = importlib.util.spec_from_file_location("build_dispatch_test", bd_path)
    assert spec is not None and spec.loader is not None
    bd = importlib.util.module_from_spec(spec)
    sys.modules["build_dispatch_test"] = bd
    spec.loader.exec_module(bd)

    orch = bd.build_preamble(
        {
            "execution": "main",
            "skill": "review",
            "stack": ["security"],
            "complexity": "simple",
            "workers": [
                {"skill": "review", "scope": "auth"},
                {"skill": "testing", "scope": "tests"},
            ],
            "task_spec": {"intent": "audit and test", "acceptance": "pytest -q -> exit 0"},
        },
        gather=False,
    )
    assert "Orchestrator mode: skills are attached to worker nodes only." in orch
    assert "Call the Skill tool with" not in orch

    simple_main = bd.build_preamble(
        {
            "execution": "main",
            "skill": "testing",
            "stack": ["programming"],
            "complexity": "simple",
            "task_spec": {"intent": "add unit test", "acceptance": "pytest -q -> exit 0"},
        },
        gather=False,
    )
    assert "Call the Skill tool with `testing`." in simple_main


def test_compile_route_cli_init(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    route_file = tmp_path / "route.json"
    route_file.write_text(
        json.dumps(
            {
                "skill": "programming",
                "stack": ["testing"],
                "complexity": "simple",
                "task_spec": {"intent": "fix bug", "acceptance": "pytest -q -> exit 0"},
            }
        ),
        encoding="utf-8",
    )
    assert (
        gl.main(
            [
                "compile-route",
                "--json-file",
                str(route_file),
                "--init-dir",
                str(tmp_path / "runs"),
                "--run-id",
                "auto1",
            ]
        )
        == 0
    )
    out = json.loads(capsys.readouterr().out)
    assert out["run_id"] == "auto1"
    assert out["ready"] == ["execute"]
