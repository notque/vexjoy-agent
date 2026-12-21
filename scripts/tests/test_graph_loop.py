"""Tests for scripts/graph-loop.py deterministic graph and bounded-loop runner."""

from __future__ import annotations

import importlib.util
import json
import random
import subprocess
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
    gl.advance_state(state, "verify", "pass", evidence="read the diff: parser handles empty input")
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

    # The source waits for the builder. A second gap on the same node must not loop forever.
    assert gl.ready_nodes(state) == ["builder"]
    gl.advance_state(state, "builder", "pass", checked=True)
    ev2 = gl.advance_state(state, "execute", "gap", reason="still missing")
    assert ev2["transition"] == "gap_already_escalated"
    assert state["status"] == "blocked"

    # Reset for clean builder -> verify -> done path
    _, state2 = gl.init_state(graph, tmp_path, run_id="r4")
    gl.advance_state(state2, "execute", "gap", reason="missing skill")
    gl.advance_state(state2, "builder", "pass", checked=True)
    gl.advance_state(state2, "execute", "pass")
    gl.advance_state(state2, "verify", "pass", evidence="checked")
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
    gl.run_node_check(state, "join")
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
            "acceptance": "`pytest -q` -> all pass",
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


PASS_CMD = [sys.executable, "-c", "pass"]
FAIL_CMD = [sys.executable, "-c", "raise SystemExit(1)"]


def _chain(verify_cmd: list[str], **verify: object) -> dict:
    return {
        "goal": "chain",
        "nodes": [
            {"id": "a", "kind": "task"},
            {"id": "b", "kind": "task"},
            {"id": "v", "kind": "verify", "verify_cmd": verify_cmd, "on_fail": "a", **verify},
        ],
        "edges": [{"from": "a", "to": "b", "when": "pass"}, {"from": "b", "to": "v", "when": "pass"}],
    }


def _start(graph: dict, tmp_path: Path) -> dict:
    return gl.init_state(graph, tmp_path)[1]


def test_command_gate_passes_only_through_run_check(tmp_path: Path) -> None:
    state = _start(gl.scaffold_default_graph("x", verify_cmd="false"), tmp_path)
    with pytest.raises(ValueError, match="not ready"):
        gl.advance_state(state, "verify", "pass")
    gl.advance_state(state, "execute", "pass")
    with pytest.raises(ValueError, match="only `run-check"):
        gl.advance_state(state, "verify", "pass", evidence="trust me")
    assert state["total_iterations"] == 1


def test_rubric_gate_needs_evidence(tmp_path: Path) -> None:
    state = _start(gl.scaffold_default_graph("x"), tmp_path)
    gl.advance_state(state, "execute", "pass")
    with pytest.raises(ValueError, match="--evidence"):
        gl.advance_state(state, "verify", "pass", evidence="  ")


def test_blocked_node_stays_blocked(tmp_path: Path) -> None:
    state = _start(gl.scaffold_default_graph("x", max_iterations=1), tmp_path)
    gl.advance_state(state, "execute", "fail")
    with pytest.raises(ValueError, match="already blocked"):
        gl.advance_state(state, "execute", "pass")
    assert state["status"] == "blocked"


def test_loop_back_reopens_the_nodes_between(tmp_path: Path) -> None:
    state = _start(_chain(FAIL_CMD), tmp_path)
    gl.advance_state(state, "a", "pass")
    gl.advance_state(state, "b", "pass")
    assert gl.run_node_check(state, "v")["transition"] == "loop_back:a"
    assert gl.ready_nodes(state) == ["a"]
    assert state["nodes"]["b"]["status"] == "pending"


def test_loop_back_respects_the_target_budget(tmp_path: Path) -> None:
    graph = _chain(FAIL_CMD)
    graph["nodes"][0]["max_iterations"] = 1
    state = _start(graph, tmp_path)
    gl.advance_state(state, "a", "pass")
    gl.advance_state(state, "b", "pass")
    assert gl.run_node_check(state, "v")["transition"] == "max_iterations_exhausted:a"
    assert state["status"] == "blocked"


def test_node_order_in_the_file_does_not_matter(tmp_path: Path) -> None:
    graph = _chain(PASS_CMD)
    graph["nodes"].reverse()
    assert gl.validate_graph(graph) == []
    assert gl.ready_nodes(_start(graph, tmp_path)) == ["a"]


@pytest.mark.parametrize(
    ("edge", "message"),
    [
        ({"from": "v", "to": "a", "when": "pass"}, "form a cycle"),
        ({"from": "a", "to": "v", "when": "fail"}, "must target an earlier node"),
        ({"from": "a", "to": "b", "when": "gap"}, "must target a builder"),
    ],
)
def test_validate_rejects_edges_that_cannot_work(edge: dict, message: str) -> None:
    graph = _chain(PASS_CMD)
    graph["edges"].append(edge)
    assert any(message in err for err in gl.validate_graph(graph))


def _fanout(tmp_path: Path) -> dict:
    graph = gl.compile_route(
        {
            "skill": "review",
            "complexity": "medium",
            "workers": [{"scope": "a"}, {"scope": "b"}],
            "verify_cmd": FAIL_CMD,
        }
    )
    state = _start(graph, tmp_path)
    gl.advance_state(state, "worker-1", "pass")
    gl.advance_state(state, "worker-2", "pass")
    return state


def test_fanout_failure_reopens_every_worker(tmp_path: Path) -> None:
    state = _fanout(tmp_path)
    gl.run_node_check(state, "verify")
    assert gl.ready_nodes(state) == ["worker-1", "worker-2"]


def test_fanout_failure_can_name_the_worker(tmp_path: Path) -> None:
    state = _fanout(tmp_path)
    with pytest.raises(ValueError, match="nodes before"):
        gl.advance_state(state, "verify", "fail", retry=["builder"])
    gl.run_node_check(state, "verify", retry=["worker-2"])
    assert gl.ready_nodes(state) == ["worker-2"]


def test_always_edge_runs_after_a_failure(tmp_path: Path) -> None:
    graph = {
        "goal": "cleanup",
        "nodes": [
            {"id": "work", "kind": "task", "max_iterations": 2},
            {"id": "next", "kind": "task"},
            {"id": "cleanup", "kind": "task"},
        ],
        "edges": [
            {"from": "work", "to": "next", "when": "pass"},
            {"from": "work", "to": "cleanup", "when": "always"},
        ],
    }
    state = _start(graph, tmp_path)
    gl.advance_state(state, "work", "fail")
    assert gl.ready_nodes(state) == ["work"]
    gl.advance_state(state, "work", "fail")
    assert gl.ready_nodes(state) == ["cleanup"]
    gl.advance_state(state, "cleanup", "pass")
    assert state["status"] == "blocked"


def test_two_gaps_share_one_builder(tmp_path: Path) -> None:
    graph = gl.compile_route({"skill": "review", "complexity": "simple", "workers": [{"scope": "a"}, {"scope": "b"}]})
    state = _start(graph, tmp_path)
    gl.advance_state(state, "worker-1", "gap", reason="no parser")
    gl.advance_state(state, "worker-2", "gap", reason="no linter")
    assert gl.ready_nodes(state) == ["builder"]
    assert "no parser" in state["nodes"]["builder"]["last_reason"]
    assert "no linter" in state["nodes"]["builder"]["last_reason"]
    gl.advance_state(state, "builder", "pass", checked=True)
    assert gl.ready_nodes(state) == ["worker-1", "worker-2"]


@pytest.mark.parametrize(
    ("acceptance", "command"),
    [
        ("All tests pass and the docs are updated", None),
        ("make sure the docs build -> ok", None),
        ("test coverage stays above 80% -> yes", None),
        ("pytest -q -> ok", None),
        ("`pytest -q | tail -1` -> ok", None),
        ("`pytest -q` -> ok", "pytest -q"),
        ("`cd scripts && CI=1 pytest -q` passes", "cd scripts && CI=1 pytest -q"),
    ],
)
def test_only_a_named_command_becomes_a_gate(acceptance: str, command: str | None) -> None:
    graph = gl.compile_route({"skill": "testing", "complexity": "simple", "task_spec": {"acceptance": acceptance}})
    verify = next(n for n in graph["nodes"] if n["id"] == "verify")
    assert verify.get("verify_cmd") == command
    if command is None:
        assert verify["gate_kind"] == "rubric"
        assert verify["gate_note"] in gl.format_graph_summary(graph)


def test_explicit_verify_cmd_with_shell_syntax_is_an_error() -> None:
    with pytest.raises(ValueError, match="shell syntax"):
        gl.compile_route({"skill": "testing", "verify_cmd": "pytest | tail"})


def test_steps_run_in_order_and_stop_at_the_first_failure(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    py = f'"{sys.executable}"'
    ok = f'cd "{tmp_path / "sub"}" && FLAG=on {py} -c "import os; print(os.getcwd(), os.environ[\'FLAG\'])"'
    result, _, output = gl._run_steps(gl._parse_steps(ok), 30)
    assert result == "pass"
    assert "sub on" in output
    bad = f'{py} -c "raise SystemExit(3)" && {py} -c "print(42)"'
    assert gl._run_steps(gl._parse_steps(bad), 30)[:2] == ("fail", "exit_code=3")


def test_check_that_cannot_start_costs_no_iteration(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path, state = gl.init_state(gl.scaffold_default_graph("x", verify_cmd="no-such-program-xyz"), tmp_path)
    gl.advance_state(state, "execute", "pass")
    gl._save_json(path, state)
    assert gl.main(["run-check", str(path), "--node", "verify"]) == 2
    assert "not installed" in capsys.readouterr().err
    after = json.loads(path.read_text(encoding="utf-8"))
    assert after["nodes"]["verify"]["iterations"] == 0
    assert "check_not_started" in Path(state["events_path"]).read_text(encoding="utf-8")


def test_parallel_workers_keep_every_result(tmp_path: Path) -> None:
    ids = [f"n{i}" for i in range(8)]
    path, _ = gl.init_state({"goal": "race", "nodes": [{"id": i, "kind": "task"} for i in ids]}, tmp_path)
    procs = [
        subprocess.Popen(
            [sys.executable, str(SCRIPT_PATH), "advance", str(path), "--node", i, "--result", "pass"],
            stdout=subprocess.DEVNULL,
        )
        for i in ids
    ]
    assert [p.wait(timeout=60) for p in procs] == [0] * 8
    state = json.loads(path.read_text(encoding="utf-8"))
    assert state["status"] == "done"
    assert state["total_iterations"] == 8


def test_existing_run_is_never_overwritten(tmp_path: Path) -> None:
    graph = gl.scaffold_default_graph("x")
    gl.init_state(graph, tmp_path, run_id="same")
    with pytest.raises(ValueError, match="already exists"):
        gl.init_state(graph, tmp_path, run_id="same")
    with pytest.raises(ValueError, match="invalid run id"):
        gl.init_state(graph, tmp_path, run_id="../escape")
    assert _start(graph, tmp_path)["run_id"] != _start(graph, tmp_path)["run_id"]


def test_run_state_ignores_itself_in_git(tmp_path: Path) -> None:
    gl.init_state(gl.scaffold_default_graph("x"), tmp_path / ".graph", run_id="r")
    assert (tmp_path / ".graph" / ".gitignore").read_text(encoding="utf-8") == "*\n"
    gl.init_state(gl.scaffold_default_graph("x"), tmp_path, run_id="r")
    assert not (tmp_path / ".gitignore").exists()


def test_builder_gate_works_outside_the_toolkit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    result, reason, output = gl._run_steps(gl._parse_steps(gl.BUILDER_VERIFY_CMD), 120)
    assert "SKILL-CALLS:" in output, (result, reason, output)


def test_dispatch_reports_a_graph_it_cannot_build(capsys: pytest.CaptureFixture[str]) -> None:
    bd_path = SCRIPT_PATH.parent / "build-dispatch.py"
    spec = importlib.util.spec_from_file_location("build_dispatch_graph", bd_path)
    assert spec is not None and spec.loader is not None
    bd = importlib.util.module_from_spec(spec)
    sys.modules["build_dispatch_graph"] = bd
    spec.loader.exec_module(bd)
    block = bd.build_graph_block({"skill": "testing", "complexity": "simple", "verify_cmd": "a | b"})
    assert "Auto Graph Plan unavailable" in block
    assert "auto graph unavailable" in capsys.readouterr().err


def test_a_check_that_outlived_its_work_is_refused(tmp_path: Path) -> None:
    state = _start(gl.scaffold_default_graph("x", verify_cmd=FAIL_CMD), tmp_path)
    gl.advance_state(state, "execute", "pass")
    stale = {**gl._run_check(state, "verify", 30), "result": "pass"}
    gl.advance_state(state, "verify", "fail")
    gl.advance_state(state, "execute", "pass")
    with pytest.raises(ValueError, match="changed while its check ran"):
        gl.advance_state(state, "verify", **stale)
    assert state["status"] == "running"


@pytest.mark.parametrize("cmd", [["cd", ".", "&&", "false"], [], ["grep", 1], ["", "x"], 7])
def test_a_bad_gate_is_an_error_not_a_missing_gate(cmd: object) -> None:
    graph = {"goal": "x", "nodes": [{"id": "a", "kind": "task", "verify_cmd": cmd}]}
    assert gl.validate_graph(graph)
    with pytest.raises(ValueError, match="verify_cmd"):
        gl.compile_route({"skill": "testing", "verify_cmd": cmd})


def test_a_gate_may_hold_an_empty_argument(tmp_path: Path) -> None:
    state = _start({"goal": "x", "nodes": [{"id": "a", "kind": "task", "verify_cmd": [*FAIL_CMD, ""]}]}, tmp_path)
    with pytest.raises(ValueError, match="only `run-check"):
        gl.advance_state(state, "a", "pass")


def test_failed_builder_keeps_its_source_waiting(tmp_path: Path) -> None:
    graph = {
        "goal": "x",
        "nodes": [
            {"id": "a", "kind": "task"},
            {"id": "tk", "kind": "builder", "max_iterations": 2, "verify_cmd": FAIL_CMD},
        ],
        "edges": [{"from": "a", "to": "tk", "when": "gap"}],
    }
    state = _start(graph, tmp_path)
    gl.advance_state(state, "a", "gap")
    gl.run_node_check(state, "tk")
    assert gl.ready_nodes(state) == ["tk"]
    gl.run_node_check(state, "tk")
    assert state["status"] == "blocked"


def test_builder_output_is_verified_again(tmp_path: Path) -> None:
    graph = {
        "goal": "x",
        "nodes": [
            {"id": "a", "kind": "task"},
            {"id": "v", "kind": "verify", "verify_cmd": PASS_CMD},
            {"id": "c", "kind": "task"},
            {"id": "tk", "kind": "builder"},
        ],
        "edges": [
            {"from": "a", "to": "v"},
            {"from": "v", "to": "c"},
            {"from": "c", "to": "tk", "when": "gap"},
            {"from": "tk", "to": "v"},
        ],
    }
    state = _start(graph, tmp_path)
    gl.advance_state(state, "a", "pass")
    gl.run_node_check(state, "v")
    gl.advance_state(state, "c", "gap")
    gl.advance_state(state, "tk", "pass")
    assert gl.ready_nodes(state) == ["v"]


def test_on_fail_builder_escalates_to_a_node_named_builder(tmp_path: Path) -> None:
    graph = {
        "goal": "x",
        "nodes": [
            {"id": "a", "kind": "task", "on_fail": "builder"},
            {"id": "builder", "kind": "builder", "verify_cmd": PASS_CMD},
        ],
    }
    state = _start(graph, tmp_path)
    assert gl.advance_state(state, "a", "fail")["transition"] == "escalate_builder:builder"
    assert gl.ready_nodes(state) == ["builder"]


def test_cleanup_cannot_revive_a_stopped_node(tmp_path: Path) -> None:
    graph = {
        "goal": "x",
        "nodes": [{"id": "a", "kind": "task", "on_fail": "stop"}, {"id": "r", "kind": "task"}],
        "edges": [{"from": "a", "to": "r", "when": "always"}, {"from": "r", "to": "a", "when": "fail"}],
    }
    state = _start(graph, tmp_path)
    gl.advance_state(state, "a", "fail")
    assert gl.advance_state(state, "r", "fail")["transition"] == "retry"
    assert state["nodes"]["a"]["status"] == "blocked"
    with pytest.raises(ValueError, match="cannot reopen"):
        gl.advance_state(state, "r", "fail", retry=["a"])


def test_nodes_between_target_and_check_keep_their_budget(tmp_path: Path) -> None:
    graph = _chain(FAIL_CMD)
    graph["nodes"][1]["max_iterations"] = 1
    state = _start(graph, tmp_path)
    gl.advance_state(state, "a", "pass")
    gl.advance_state(state, "b", "pass")
    assert gl.run_node_check(state, "v")["transition"] == "max_iterations_exhausted:b"


def test_events_stay_with_the_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    path, _ = gl.init_state(gl.scaffold_default_graph("x"), Path(".graph"), run_id="r")
    full = path.resolve()
    (tmp_path / "other").mkdir()
    monkeypatch.chdir(tmp_path / "other")
    assert gl.main(["advance", str(full), "--node", "execute", "--result", "pass"]) == 0
    assert not (tmp_path / "other" / ".graph").exists()
    assert len((full.parent / "events.jsonl").read_text(encoding="utf-8").splitlines()) == 2


def test_random_runs_never_finish_without_their_checks(tmp_path: Path) -> None:
    """Drive random graphs: no deadlock, no overspent node, and done means every gate passed last."""
    rng = random.Random(7)
    for case in range(400):
        size = rng.randint(1, 5)
        ids = [f"n{i}" for i in range(size)]
        nodes = [
            {
                "id": nid,
                "kind": "task",
                "max_iterations": rng.randint(1, 3),
                "on_fail": rng.choice([None, "retry", "stop", "builder", *ids[:i]]),
                **({"verify_cmd": PASS_CMD} if rng.random() < 0.5 else {}),
            }
            for i, nid in enumerate(ids)
        ]
        edges = [
            {"from": ids[a], "to": ids[b], "when": rng.choice(["pass", "pass", "always"])}
            for a in range(size)
            for b in range(a + 1, size)
            if rng.random() < 0.6
        ]
        rng.shuffle(nodes)
        graph = {"goal": "g", "nodes": nodes, "edges": edges}
        if gl.validate_graph(graph):
            continue
        _, state = gl.init_state(graph, tmp_path, run_id=f"c{case}")
        while ready := gl.ready_nodes(state):
            result = rng.choice(["pass", "pass", "pass", "fail", "gap"])
            node = rng.choice(ready)
            if result == "gap" and state["nodes"][node]["kind"] == "builder":
                result = "fail"
            gl.advance_state(state, node, result, evidence="e", checked=result == "pass")
        assert state["status"] in {"done", "blocked"}, graph
        if state["status"] == "done":
            assert all(n["last_result"] == "pass" for n in state["nodes"].values() if n["kind"] != "builder"), graph
        escalated = {g["node_id"] for g in state["gaps"]}
        for nid, n in state["nodes"].items():
            assert n["iterations"] <= n["max_iterations"] + (nid in escalated), (nid, graph)


def test_builder_self_loop_keeps_its_source_waiting(tmp_path: Path) -> None:
    graph = {
        "goal": "x",
        "nodes": [
            {"id": "a", "kind": "task"},
            {"id": "tk", "kind": "builder", "max_iterations": 2, "on_fail": "tk", "verify_cmd": FAIL_CMD},
        ],
        "edges": [{"from": "tk", "to": "tk", "when": "fail"}],
    }
    state = _start(graph, tmp_path)
    gl.advance_state(state, "a", "gap")
    gl.run_node_check(state, "tk")
    assert gl.ready_nodes(state) == ["tk"]


def test_auto_builder_returns_only_to_the_node_that_needs_it(tmp_path: Path) -> None:
    graph = {
        "goal": "x",
        "nodes": [{"id": "a", "kind": "task", "max_iterations": 1}, {"id": "b", "kind": "task"}],
        "edges": [{"from": "a", "to": "b"}],
    }
    state = _start(graph, tmp_path)
    for node in ("a", "b"):
        gl.advance_state(state, node, "gap")
        gl.advance_state(state, "builder-a", "pass", checked=True)
        assert gl.ready_nodes(state) == [node]
        gl.advance_state(state, node, "pass")
    assert state["status"] == "done"


def test_validate_reports_a_bad_on_fail_type() -> None:
    graph = {"goal": "x", "nodes": [{"id": "a", "kind": "task", "on_fail": ["x"]}]}
    assert any("on_fail must be a string" in err for err in gl.validate_graph(graph))
