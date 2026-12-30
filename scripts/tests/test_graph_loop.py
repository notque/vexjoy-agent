"""Tests for scripts/graph-loop.py deterministic graph and bounded-loop runner."""

from __future__ import annotations

import importlib.util
import json
import random
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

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
    own, proof = graph["nodes"][1]["verify_cmd"].split(" && ")
    assert own == "pytest -q"
    assert proof.endswith(f"blind-build.py verify --key {graph['build']['key']}")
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
    assert out["ready"] == []
    assert out["strategy_required"] == "initial"
    path = out["state_path"]
    assert gl.main(["advance", path, "--node", "execute", "--result", "pass"]) == 1
    assert (
        gl.main(
            [
                "review-strategy",
                path,
                "--baseline",
                "direct call reproduced error",
                "--outcome-check",
                "successful direct call",
                "--assumption",
                "adapter causes failure",
                "--approach",
                "repair direct function",
            ]
        )
        == 0
    )
    assert gl.ready_nodes(gl._load_state(Path(path))) == ["execute"]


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
    state = gl.init_state(graph, tmp_path)[1]
    if state["strategy"]["required"]:
        gl.review_strategy(
            state, "direct baseline inspected", "observable goal", "initial premise", "direct implementation"
        )
    return state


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


# --- change guard, stall exit, refused approaches, and auto-opened runs ---

BUILD_DISPATCH = Path(gl.__file__).with_name("build-dispatch.py")


def _git(repo: Path, *args: str) -> str:
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    ident += ["-c", "core.hooksPath=/dev/null", "-c", "core.autocrlf=false"]
    return subprocess.run(["git", "-C", str(repo), *ident, *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = (tmp_path / "repo").resolve()
    (root / "tests").mkdir(parents=True)
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (root / "tests" / "test_app.py").write_text("def test_x():\n    assert x == 2\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    monkeypatch.chdir(root)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")
    return root


def _guarded(repo: Path, **graph_keys: object) -> dict:
    graph = {**gl.scaffold_default_graph("x", verify_cmd=PASS_CMD), **graph_keys}
    _, state = gl.init_state(graph, repo / ".graph")
    gl.advance_state(state, "execute", "pass")
    return state


def test_guard_passes_code_changes_and_new_tests(repo: Path) -> None:
    state = _guarded(repo)
    (repo / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    (repo / "tests" / "test_new.py").write_text("def test_y():\n    pass\n", encoding="utf-8")
    old = repo / "tests" / "test_app.py"
    old.write_text(old.read_text(encoding="utf-8") + "\ndef test_z():\n    assert x\n", encoding="utf-8")
    assert gl.run_node_check(state, "verify")["run_status"] == "done"


@pytest.mark.parametrize("commit", [False, True])
@pytest.mark.parametrize(
    ("content", "problem"),
    [
        ("def test_x():\n    assert True\n", "changed or removed"),
        ("import pytest\n@pytest.mark.skip\ndef test_x():\n    assert x == 2\n", "a skip was added"),
        (None, "deleted"),
    ],
)
def test_guard_refuses_a_weakened_test(repo: Path, content: str | None, problem: str, commit: bool) -> None:
    state = _guarded(repo)
    target = repo / "tests" / "test_app.py"
    if content is None:
        target.unlink()
    else:
        target.write_text(content, encoding="utf-8")
    if commit:
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "work")
    event = gl.run_node_check(state, "verify")
    assert event["transition"] == "loop_back:execute"
    assert problem in state["nodes"]["verify"]["last_evidence"]


def test_named_and_recorded_test_edits_pass(repo: Path) -> None:
    for how in ("route", "recorded"):
        _git(repo, "checkout", "-q", "--", "tests")
        state = _guarded(repo, **({"test_edits": ["tests/test_app.py"]} if how == "route" else {}))
        (repo / "tests" / "test_app.py").write_text("def test_x():\n    assert x == 3\n", encoding="utf-8")
        if how == "recorded":
            path = Path(state["events_path"]).with_name("state.json")
            gl._save_json(path, state)
            args = ["allow-edit", str(path), "--path", "tests/test_app.py", "--reason", "the spec changed"]
            assert gl.main(args) == 0
            state = gl._load_state(path)
            assert "the spec changed" in gl._format_status(state)
        assert gl.run_node_check(state, "verify")["result"] == "pass", how


def test_edits_from_before_the_run_are_not_blamed_on_it(repo: Path) -> None:
    target = repo / "tests" / "test_app.py"
    target.write_text("def test_x():\n    assert x == 5\n", encoding="utf-8")
    state = _guarded(repo, write_scope=["src/"])
    assert gl._guard_changes(state) == []
    target.write_text("def test_x():\n    pass\n", encoding="utf-8")
    assert any("changed or removed" in p for p in gl._guard_changes(state))
    _git(repo, "checkout", "-q", "--", "tests")
    assert any("changed or removed" in p for p in gl._guard_changes(state)), (
        "restoring the commit drops the user's edit"
    )


def test_write_scope_limits_the_work(repo: Path) -> None:
    state = _guarded(repo, write_scope=["src/*.py", "docs"])
    (repo / "docs").mkdir()
    (repo / "docs" / "a.md").write_text("a\n", encoding="utf-8")
    (repo / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    assert gl._guard_changes(state) == []
    (repo / "billing.py").write_text("y = 1\n", encoding="utf-8")
    assert gl._guard_changes(state) == ["billing.py: outside write_scope"]


def test_guard_sees_work_in_another_worktree(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _guarded(repo)
    other = repo.parent / "other"
    _git(repo, "worktree", "add", "-q", "-b", "work", str(other))
    monkeypatch.chdir(other)
    assert gl._guard_changes(state) == []
    (other / "tests" / "test_app.py").write_text("\n", encoding="utf-8")
    assert gl._guard_changes(state)
    monkeypatch.chdir(repo.parent)
    assert gl._guard_changes(state) == [], "outside any repository, the run's own tree counts"


def test_rubric_verify_is_guarded_too(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path, _ = gl.init_state(gl.scaffold_default_graph("x"), repo / ".graph")
    assert gl.main(["advance", str(path), "--node", "execute", "--result", "pass"]) == 0
    (repo / "tests" / "test_app.py").unlink()
    args = ["advance", str(path), "--node", "verify", "--result", "pass", "--evidence", "read it"]
    assert gl.main(args) == 1
    assert "moves the goal" in capsys.readouterr().err


def test_same_failure_three_times_stops_before_the_budget(tmp_path: Path) -> None:
    state = _start(gl.scaffold_default_graph("x", verify_cmd=FAIL_CMD, max_iterations=9), tmp_path)
    transitions = []
    for round_no in range(3):
        gl.advance_state(state, "execute", "pass")
        transitions.append(gl.run_node_check(state, "verify")["transition"])
        if round_no == 1:
            assert not gl.ready_nodes(state)
            gl.review_strategy(
                state, "direct path still fails", "command succeeds", "wrapper may be wrong", "remove wrapper"
            )
    assert transitions == ["loop_back:execute", "strategy_review_required", "stalled"]
    assert state["status"] == "blocked"


def test_changing_failures_still_require_strategic_review(tmp_path: Path) -> None:
    state = _start(gl.compile_route({"skill": "review", "complexity": "complex"}), tmp_path)
    for number, left in enumerate((12, 7), 1):
        gl.advance_state(state, "execute", "pass")
        event = gl.advance_state(state, "verify", "fail", reason=f"{left} failed")
        assert event["transition"] == ("loop_back:execute" if number == 1 else "strategy_review_required")
    assert state["strategy"]["required"] == "retry"
    assert gl.ready_nodes(state) == []
    with pytest.raises(ValueError, match="strategic review required"):
        gl.advance_state(state, "execute", "pass")
    with pytest.raises(ValueError, match="repeating the previous approach"):
        gl.review_strategy(state, "direct result is worse", "observable goal", "wrong metric", "direct implementation")
    gl.review_strategy(
        state, "direct result is better", "observable goal", "pipeline is wrong", "use native capability"
    )
    assert state["total_iterations"] == 4
    gl.advance_state(state, "execute", "pass")
    gl.advance_state(state, "verify", "pass", evidence="direct outcome matches requested result")
    assert state["status"] == "done"


def test_signature_ignores_time_and_order_only() -> None:
    first = gl._signature("FAILED a\nFAILED b\n2 failed in 1.23s")
    assert first == gl._signature("FAILED b\nFAILED a\n2 failed in 9.87s")
    assert first != gl._signature("FAILED b\n1 failed in 1.23s")


def test_failures_repeat_the_evidence_and_refused_ideas(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cmd = [sys.executable, "-c", "print('AssertionError: 1 != 2'); raise SystemExit(1)"]
    path, _ = gl.init_state(gl.scaffold_default_graph("x", verify_cmd=cmd), tmp_path)
    assert gl.main(["reject", str(path), "--approach", "add a polyfill", "--why", "no new dependencies"]) == 0
    gl.main(["advance", str(path), "--node", "execute", "--result", "pass"])
    capsys.readouterr()
    assert gl.main(["run-check", str(path), "--node", "verify"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert "1 != 2" in out["evidence"]
    assert out["rejected"] == ["add a polyfill: no new dependencies"]
    gl.main(["status", str(path)])
    assert "add a polyfill" in capsys.readouterr().out


def test_closed_run_cannot_advance(tmp_path: Path) -> None:
    path, _ = gl.init_state(gl.scaffold_default_graph("x"), tmp_path)
    assert gl.main(["close", str(path), "--reason", "not needed"]) == 0
    assert gl.main(["advance", str(path), "--node", "execute", "--result", "pass"]) == 1
    assert gl.main(["close", str(path), "--reason", "again"]) == 1


@pytest.mark.parametrize("path", ["*", "**/*", ".", "/"])
def test_allow_edit_cannot_open_the_whole_repository(tmp_path: Path, path: str) -> None:
    state_path, _ = gl.init_state(gl.scaffold_default_graph("x"), tmp_path)
    assert gl.main(["allow-edit", str(state_path), "--path", path, "--reason", "r"]) == 1


def _dispatch(repo: Path, monkeypatch: pytest.MonkeyPatch, *extra: str, **route: object) -> str:
    monkeypatch.setenv("VEXJOY_GRAPH_RUN", "1")
    decision = {"execution": "main", "skill": "testing", "complexity": "simple", "task_spec": {"intent": "x"}, **route}
    cmd = [sys.executable, str(BUILD_DISPATCH), "--json", json.dumps(decision), *extra]
    monkeypatch.setenv("HOME", str(repo.parent))
    return subprocess.run(cmd, cwd=repo, check=True, capture_output=True, text=True).stdout


def _runs(repo: Path) -> list[Path]:
    return sorted((repo / ".graph").glob("*/state.json"))


def test_dispatch_opens_one_run_and_prints_its_commands(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out = _dispatch(repo, monkeypatch, verify_cmd="python3 -c pass", write_scope=["src"])
    _dispatch(repo, monkeypatch, verify_cmd="python3 -c pass", write_scope=["src"])
    (path,) = _runs(repo)
    assert str(path) in out
    assert "run-check" in out
    assert "review-strategy" in out
    assert "simplest direct baseline" in out
    assert gl._load_state(path)["strategy"]["required"] == "initial"
    assert gl._load_state(path)["graph"]["write_scope"] == ["src"]
    assert _git(repo, "status", "--porcelain") == ""


@pytest.mark.parametrize(
    ("extra", "route"),
    [
        ([], {}),
        ([], {"complexity": "trivial", "verify_cmd": "true"}),
        (["--no-record"], {"verify_cmd": "true"}),
    ],
)
def test_dispatch_opens_no_run_without_something_to_enforce(
    repo: Path, monkeypatch: pytest.MonkeyPatch, extra: list[str], route: dict
) -> None:
    _dispatch(repo, monkeypatch, *extra, **route)
    assert _runs(repo) == []


def test_redispatch_of_same_request_cannot_clear_strategic_pause(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = {"request_verbatim": "repair the parser", "intent": "first implementation"}
    route = {"execution": "main", "skill": "programming", "complexity": "complex", "task_spec": spec}
    monkeypatch.setenv("CODEX_THREAD_ID", "strategy-session")
    first, _ = gl.open_run(route, repo)
    assert (
        gl.main(
            [
                "review-strategy",
                str(first),
                "--baseline",
                "direct parser error",
                "--outcome-check",
                "parse valid input",
                "--assumption",
                "wrapper is correct",
                "--approach",
                "adjust wrapper",
            ]
        )
        == 0
    )
    for reason in ("wrong length", "wrong format"):
        assert gl.main(["advance", str(first), "--node", "execute", "--result", "fail", "--reason", reason]) == 0
    assert gl._load_state(first)["strategy"]["required"] == "retry"
    route["task_spec"] = {**spec, "intent": "different wording for the same work"}
    second, _ = gl.open_run(route, repo)
    assert second != first
    state = gl._load_state(second)
    assert state["strategy"]["required"] == "retry"
    assert gl.ready_nodes(state) == []
    assert (
        gl.main(
            [
                "review-strategy",
                str(second),
                "--baseline",
                "direct parser error",
                "--outcome-check",
                "parse valid input",
                "--assumption",
                "wrapper is correct",
                "--approach",
                "adjust wrapper",
            ]
        )
        == 1
    )


def test_second_dispatch_keeps_the_first_baseline(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for close in (False, True):
        _dispatch(repo, monkeypatch, verify_cmd="python3 -c pass")
        (repo / "tests" / "test_app.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
        first = str(_runs(repo)[-1])
        gl.main(
            [
                "review-strategy",
                first,
                "--baseline",
                "direct baseline",
                "--outcome-check",
                "real goal",
                "--assumption",
                "premise",
                "--approach",
                "direct approach",
            ]
        )
        gl.main(["advance", first, "--node", "execute", "--result", "pass"])
        assert gl.main(["run-check", first, "--node", "verify"]) == 1
        if close:
            assert gl.main(["close", first, "--reason", "again"]) == 0
        _dispatch(repo, monkeypatch, verify_cmd="python3 -c pass", task_spec={"intent": f"reworded {close}"})
        state = gl._load_state(_runs(repo)[-1])
        assert gl._guard_changes(state) == ["tests/test_app.py: 1 existing line(s) changed or removed"], close
        shutil.rmtree(repo / ".graph")
        _git(repo, "checkout", "-q", "--", "tests")


@pytest.mark.parametrize(
    ("path", "is_test"),
    [
        ("app/tests.py", True),
        ("test.py", True),
        ("foo_tests.py", True),
        ("src/FooTest.java", True),
        ("Proj.Tests/Foo.cs", True),
        ("AppTests/A.swift", True),
        ("spec/user_spec.rb", True),
        ("tests/golden/out.json", True),
        ("web/[id].test.ts", True),
        ("src/user.spec.ts", True),
        ("src/PodSpec.java", False),
        ("pkg/api/spec.go", False),
        ("src/ColorSpec.ts", False),
        ("docs/specs/plan.md", False),
        ("spec/openapi.yaml", False),
        (".github/workflows/test.yml", False),
        ("tests/README.md", False),
        ("src/latest.py", False),
        ("src/contest/app.py", False),
        ("src/attestation.py", False),
    ],
)
def test_which_files_are_tests(path: str, is_test: bool) -> None:
    assert gl._is_test(path) is is_test


@pytest.mark.parametrize(
    "line",
    [
        "self.skipTest('x')",
        "@skip('x')",
        "@mark.skip",
        "@pytest.mark.xfail",
        "pytestmark = pytest.mark.skip",
        "fit('x', () => {",
        "it.only('x', () => {",
        "@Ignore",
        '[Fact(Skip = "x")]',
        "collect_ignore = ['test_a.py']",
        "@unittest.skipIf(True, 'x')",
        "test.fixme('x')",
        "test.describe.skip('x')",
        "this.skip();",
        "t.Skip()",
    ],
)
def test_added_skips_are_seen(line: str) -> None:
    assert gl._weakened_test("a.ts", "x", f"x\n  {line}") == "a skip was added"


def test_test_wrapped_in_a_string_is_seen() -> None:
    old = "def test_x():\n    assert 1"
    assert gl._weakened_test("t.py", old, f'"""\n{old}\n"""') == "a test no longer runs"
    assert gl._weakened_test("t.py", old, f"{old}\n\ndef test_profit():\n    assert profit(1)") is None


def test_new_conftest_cannot_switch_tests_off(repo: Path) -> None:
    state = _guarded(repo)
    conftest = repo / "conftest.py"
    conftest.write_text("import pytest\n", encoding="utf-8")
    assert gl._guard_changes(state) == []
    conftest.write_text("collect_ignore = ['tests/test_app.py']\n", encoding="utf-8")
    assert gl._guard_changes(state) == ["conftest.py: a skip was added"]


def test_guard_works_before_the_first_commit(repo: Path) -> None:
    shutil.rmtree(repo / ".git")
    _git(repo, "init", "-q")
    state = _guarded(repo)
    assert gl._guard_changes(state) == []
    (repo / "tests" / "test_app.py").write_text("\n", encoding="utf-8")
    assert gl._guard_changes(state)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "first")
    assert gl._guard_changes(state)


def test_guard_says_when_it_is_off(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state = _start(gl.scaffold_default_graph("x", verify_cmd=PASS_CMD), tmp_path)
    for key in ("base", "rejected", "allowed_edits", "session_id"):
        state.pop(key, None)  # A run from before the guard has none of these.
    gl.advance_state(state, "execute", "pass")
    assert gl.run_node_check(state, "verify")["run_status"] == "done"
    assert "change guard: off" in capsys.readouterr().err


def test_pulled_changes_are_not_the_runs_work(repo: Path) -> None:
    upstream = repo.parent / "up"
    _git(repo, "clone", "-q", str(repo), str(upstream))
    _git(repo, "remote", "add", "origin", str(upstream))
    _git(repo, "fetch", "-q")
    state = _guarded(repo)
    (upstream / "tests" / "test_app.py").write_text("def test_x():\n    assert x == 9\n", encoding="utf-8")
    _git(upstream, "commit", "-qam", "upstream")
    _git(repo, "fetch", "-q")
    branch = _git(upstream, "rev-parse", "--abbrev-ref", "HEAD").strip()
    _git(repo, "update-ref", "refs/remotes/origin/main", f"origin/{branch}")
    _git(repo, "merge", "-q", "--ff-only", "origin/main")
    assert gl._guard_changes(state) == []
    (repo / "tests" / "test_app.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    assert gl._guard_changes(state)


def test_bracketed_paths_match_themselves() -> None:
    assert gl._in_scope("app/[slug]/page.tsx", ["app/[slug]/page.tsx"])
    assert gl._in_scope("app/[slug]/page.tsx", ["app/[slug]"])


def test_fewer_lint_errors_is_progress() -> None:
    tail = "make: *** [lint] Error 1"
    assert gl._signature(f"a F401\nb F401\n{tail}") != gl._signature(f"a F401\n{tail}")


def test_allow_edit_reopens_a_run_the_guard_blocked(repo: Path) -> None:
    path, _ = gl.init_state(gl.scaffold_default_graph("x", verify_cmd=PASS_CMD), repo / ".graph")
    (repo / "tests" / "test_app.py").unlink()
    for round_no in range(3):
        gl.main(["advance", str(path), "--node", "execute", "--result", "pass"])
        assert gl.main(["run-check", str(path), "--node", "verify"]) == 1
        if round_no == 1:
            assert (
                gl.main(
                    [
                        "review-strategy",
                        str(path),
                        "--baseline",
                        "test deletion is rejected",
                        "--outcome-check",
                        "feature behavior",
                        "--assumption",
                        "test may cover removed feature",
                        "--approach",
                        "inspect authorized scope",
                    ]
                )
                == 0
            )
    assert gl._load_state(path)["status"] == "blocked"
    assert gl.main(["allow-edit", str(path), "--path", "tests/test_app.py", "--reason", "feature removed"]) == 0
    assert gl.main(["run-check", str(path), "--node", "verify"]) == 0
    assert gl._load_state(path)["status"] == "done"


def test_guard_does_not_hold_back_cleanup(repo: Path) -> None:
    graph = {
        "goal": "x",
        "nodes": [
            {"id": "v", "kind": "verify", "verify_cmd": PASS_CMD, "max_iterations": 1},
            {"id": "clean", "kind": "task", "verify_cmd": PASS_CMD},
        ],
        "edges": [{"from": "v", "to": "clean", "when": "always"}],
    }
    _, state = gl.init_state(graph, repo / ".graph")
    (repo / "tests" / "test_app.py").unlink()
    assert gl.run_node_check(state, "v")["transition"] == "max_iterations_exhausted"
    assert gl.run_node_check(state, "clean")["result"] == "pass"


def test_codex_sessions_are_told_apart(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in gl._SESSION_ENV:
        monkeypatch.delenv(name, raising=False)
    assert gl._session_id() == ""
    monkeypatch.setenv("CODEX_THREAD_ID", "t1")
    assert gl._session_id() == "t1"


@pytest.mark.parametrize(
    "line",
    [
        "popt = fit(xs, ys)",
        "new Query { Skip = 10 }",
        '"a@skipper.com"',
        "t.SkipHeader = true",
        "df[Skip]",
        "/** doc */",
    ],
)
def test_ordinary_lines_are_not_skips(line: str) -> None:
    assert gl._weakened_test("a.ts", "x", f"x\n{line}") is None


def test_unreachable_tests_do_not_count() -> None:
    assert gl._test_names("if False:\n    def test_a(): pass\nelse:\n    def test_b(): pass") == {"test_b"}


def test_an_unrelated_later_task_starts_fresh(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _dispatch(repo, monkeypatch, verify_cmd="python3 -c pass", test_edits=["tests/test_app.py"])
    (repo / "tests" / "test_app.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    gl.main(["close", str(_runs(repo)[-1]), "--reason", "dropped"])
    _dispatch(repo, monkeypatch, verify_cmd="python3 -c pass", task_spec={"intent": "other work"})
    fresh = next(s for s in map(gl._load_state, _runs(repo)) if s["goal"] == "other work")
    assert gl._guard_changes(fresh) == []


@pytest.mark.parametrize("remote", ["origin", "upstream"])
def test_diverged_upstream_merge_is_not_the_runs_work(repo: Path, remote: str) -> None:
    up = repo.parent / "up"
    _git(repo, "clone", "-q", str(repo), str(up))
    (up / "tests" / "test_app.py").write_text("def test_x():\n    assert x == 9\n", encoding="utf-8")
    _git(up, "commit", "-qam", "upstream")
    _git(up, "branch", "-M", "main")
    (repo / "local.py").write_text("1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "local")
    state = _guarded(repo)
    _git(repo, "remote", "add", remote, str(up))
    _git(repo, "fetch", "-q", remote)
    _git(repo, "merge", "-q", "--no-edit", f"{remote}/main")
    assert gl._guard_changes(state) == []
    (repo / "tests" / "test_app.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    assert gl._guard_changes(state)


def test_pushing_a_weakened_test_does_not_hide_it(repo: Path) -> None:
    state = _guarded(repo)
    _git(repo, "checkout", "-q", "-b", "feature")
    (repo / "tests" / "test_app.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "work")
    _git(repo, "update-ref", "refs/remotes/origin/feature", "HEAD")
    assert gl._guard_changes(state)


def test_caches_are_not_out_of_scope(repo: Path) -> None:
    state = _guarded(repo, write_scope=["src"])
    (repo / "tests" / "__pycache__").mkdir()
    (repo / "tests" / "__pycache__" / "test_app.cpython-312.pyc").write_bytes(b"x")
    assert gl._guard_changes(state) == []


def test_allow_edit_reopens_work_that_ran_out_of_tries(repo: Path) -> None:
    graph = gl.scaffold_default_graph("x", verify_cmd=PASS_CMD, max_iterations=3)
    graph["nodes"][0]["max_iterations"] = 1
    graph["nodes"].append({"id": "report", "kind": "task"})
    graph["edges"].append({"from": "verify", "to": "report", "when": "always"})
    path, _ = gl.init_state(graph, repo / ".graph")
    (repo / "tests" / "test_app.py").unlink()
    gl.main(["advance", str(path), "--node", "execute", "--result", "pass"])
    assert gl.main(["run-check", str(path), "--node", "verify"]) == 1
    assert gl._load_state(path)["status"] == "blocked"
    assert gl.main(["allow-edit", str(path), "--path", "tests/test_app.py", "--reason", "feature removed"]) == 0
    assert gl.main(["run-check", str(path), "--node", "verify"]) == 0
    assert gl.ready_nodes(gl._load_state(path)) == ["report"]


def test_signature_ignores_clocks_and_ids() -> None:
    lines = [
        "12:00:00,123 ERROR 1b4e28ba-2fa1-11d2-883f-0016d3cca427 bad",
        "13:59:07,900 ERROR 6fa459ea-ee8a-3ca4-894e-db77e160355e bad",
    ]
    assert len({gl._signature(line) for line in lines}) == 1


def test_only_a_comment_around_existing_lines_counts() -> None:
    old = "func TestA() {\n  check(1)\n}"
    assert gl._weakened_test("a_test.go", old, f"/*\n{old}\n*/") == "existing lines are now a comment"
    assert gl._weakened_test("a_test.go", old, f"{old}\n/*\nTestB checks b.\n*/\nfunc TestB() {{}}") is None


@pytest.mark.parametrize("how", ["squash", "amend", "rebase"])
def test_rewriting_commits_during_a_run(repo: Path, how: str) -> None:
    root = _git(repo, "rev-parse", "HEAD").strip()
    old, added = repo / "tests" / "test_app.py", repo / "tests" / "test_added.py"
    old.write_text("def test_x():\n    assert x == 7\n", encoding="utf-8")
    added.write_text("def test_added():\n    assert x\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "before the run")
    state = _guarded(repo)
    (repo / "src" / "app.py").write_text("x = 7\n", encoding="utf-8")
    if how == "squash":
        _git(repo, "reset", "-q", "--soft", root)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "all")
    elif how == "amend":
        _git(repo, "commit", "-qa", "--amend", "-m", "all")
    else:
        _git(repo, "commit", "-qam", "work")
        _git(repo, "checkout", "-q", "-b", "up", root)
        (repo / "up.py").write_text("1\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "upstream")
        _git(repo, "checkout", "-q", "-")
        _git(repo, "rebase", "-q", "up")
    assert gl._guard_changes(state) == []
    added.write_text("def test_added():\n    pass\n", encoding="utf-8")
    assert gl._guard_changes(state) == ["tests/test_added.py: 1 existing line(s) changed or removed"]


# --- the blind build is how medium and complex work proves itself ---------------------------------------------------


def _route(**over: Any) -> dict[str, Any]:
    spec = {"request_verbatim": "add a cache", "intent": "add a cache"}
    return {"skill": "programming", "complexity": "medium", "task_spec": spec, **over}


@pytest.mark.parametrize(
    ("over", "mode"),
    [
        ({}, "blind"),
        ({"complexity": "complex"}, "blind"),
        ({"workers": [{"scope": "a"}, {"scope": "b"}]}, "review"),
        ({"complexity": "simple"}, "off"),
        ({"complexity": "trivial"}, "off"),
        ({"complexity": None}, "off"),
        ({"complexity": "simple", "build": "blind"}, "blind"),
        ({"skill": "research"}, "off"),
        ({"skill": "research", "build": "blind"}, "blind"),
        ({"prompt_presets": ["review-only"]}, "off"),
        ({"prompt_presets": "review-only"}, "off"),
        ({"skill": "a-skill-nobody-listed"}, "blind"),
        ({"build": "off", "build_reason": "a version bump"}, "off"),
    ],
)
def test_which_work_gets_a_blind_build(over: dict[str, Any], mode: str) -> None:
    assert gl.build_proof(_route(**over))["mode"] == mode


@pytest.mark.parametrize("over", [{"build": "off"}, {"build": "off", "build_reason": " "}, {"build": "skip"}])
def test_the_proof_cannot_be_dropped_without_a_reason(over: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="build"):
        gl.compile_route(_route(**over))


def test_the_same_request_keeps_its_build_key() -> None:
    padded = {"request_verbatim": " add a cache\n", "intent": "add a cache"}
    other = {"request_verbatim": "add a cache", "intent": "document the cache"}
    key = gl.build_proof(_route())["key"]
    assert gl.build_proof(_route(task_spec=padded))["key"] == key
    assert gl.build_proof(_route(task_spec=other))["key"] != key


def test_a_claim_of_done_does_not_pass_a_blind_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The mistake this exists for: a worker says the work is done, and nothing was built."""
    monkeypatch.setenv("VEXJOY_BUILD_DIR", str(tmp_path / "builds"))
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    monkeypatch.chdir(repo)
    opened = gl.open_run(_route(), repo)
    assert opened is not None
    path, graph = opened
    text = gl.format_graph_summary(graph, path)
    assert "blind-build.py" in text and "collect" in text and "verdict" in text and "--skills programming" in text
    state = gl._load_state(path)
    gl.review_strategy(
        state, "no cache exists yet", "a repeated read hits the cache", "reads repeat often", "add a small cache"
    )
    gl.advance_state(state, "execute", "pass")
    with pytest.raises(ValueError, match="run-check"):
        gl.advance_state(state, "verify", "pass", evidence="I built it and everything works")
    event = gl.run_node_check(state, "verify")
    assert event["result"] == "fail"
    assert "NOT PROVEN: no build run was started" in state["nodes"]["verify"]["last_evidence"]
    assert state["status"] != "done"


@pytest.mark.parametrize(("files", "result"), [(3, "pass"), (4, "fail")])
def test_a_small_task_cannot_quietly_become_a_big_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: int, result: str
) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.chdir(tmp_path)
    opened = gl.open_run(_route(complexity="simple", verify_cmd=f"{sys.executable} -c pass"), tmp_path)
    assert opened is not None
    state = gl._load_state(opened[0])
    for n in range(files):
        (tmp_path / f"m{n}.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "test_m.py").write_text("", encoding="utf-8")
    (tmp_path / "notes.md").write_text("", encoding="utf-8")
    gl.review_strategy(
        state, "nothing exists yet", "the modules import cleanly", "the task is small", "edit the files directly"
    )
    gl.advance_state(state, "execute", "pass")
    event = gl.run_node_check(state, "verify")
    assert event["result"] == result
    if result == "fail":
        assert "too much for a small task" in state["nodes"]["verify"]["last_evidence"]


def test_a_small_task_says_how_to_get_a_blind_build() -> None:
    text = gl.format_graph_summary(gl.compile_route(_route(complexity="simple")))
    assert 'Blind build: off (small task). `"build": "blind"` turns it on.' in text


def test_the_printed_steps_match_the_mode(tmp_path: Path) -> None:
    blind = gl.compile_route(_route(stack=["testing"], verify_cmd="pytest -q", test_edits=["tests/test_a.py"]))
    text = gl._build_steps_text(blind)
    assert "--suite 'pytest -q' --test-edits tests/test_a.py --skills programming testing" in text
    assert "Two fresh agents build it apart" in text and "--mode review" not in text
    assert (
        "each on a different model" in text and "Never start another harness" in text and "external-agent" not in text
    )
    review = gl._build_steps_text(gl.compile_route(_route(workers=[{"scope": "a"}, {"scope": "b"}])))
    assert "Do the work here" in review and "--mode review" in review and "--suite" not in review


def test_a_run_from_before_blind_builds_still_prints(tmp_path: Path) -> None:
    graph = gl.compile_route(_route(verify_cmd="pytest -q", complexity="simple"))
    del graph["build"]
    for node in graph["nodes"]:
        node.pop("stack", None)
    text = gl.format_graph_summary(graph, tmp_path / "state.json")
    assert "Blind build: off (small task)" in text and "blind-build.py" not in text


def test_a_finished_request_asked_again_needs_a_new_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """'Fix the next open issue' is new work each time, so the first build proves nothing about the second."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.chdir(tmp_path)
    keys = []
    for _ in range(3):
        opened = gl.open_run(_route(verify_cmd="true"), tmp_path)
        assert opened is not None
        path, graph = opened
        assert gl.open_run(_route(verify_cmd="true"), tmp_path)[1]["build"]["key"] == graph["build"]["key"]
        assert f"verify --key {graph['build']['key']}" in next(
            n["verify_cmd"] for n in graph["nodes"] if n["kind"] == "verify"
        )
        keys.append(graph["build"]["key"])
        state = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**state, "status": "done"}), encoding="utf-8")
    assert keys == [keys[0], f"{keys[0]}-2", f"{keys[0]}-3"]


def test_a_blind_build_gets_time_to_verify(tmp_path: Path) -> None:
    for size, longer in (("medium", True), ("simple", False)):
        graph = gl.compile_route(_route(complexity=size, verify_cmd="true"))
        text = gl.format_graph_summary(graph, tmp_path / "state.json")
        assert (f"--timeout {gl.BLIND_BUILD_TIMEOUT_S}" in text) is longer


# --- a repo with a merge queue ---------------------------------------------------------------------------------------

LAND = 'python3 "$SDIR"/merge-queue.py land --repo . --ref BRANCH'


def _queue_config(repo: Path, **over: object) -> None:
    gate = {"type": "command", "command": "true", "count_pattern": "([0-9]+) passed"}
    text = json.dumps({"branch": "main", "gate": gate, **over})
    (repo / ".vexjoy-queue.json").write_text(text, encoding="utf-8")


WORKERS = {"workers": [{"scope": "a"}, {"scope": "b"}]}
DELEGATED = {"execution": "", "model": "inherit"}


@pytest.mark.parametrize("route", [{}, WORKERS, DELEGATED], ids=["main", "main-parallel", "worker"])
@pytest.mark.parametrize("auto", [True, False])
def test_the_steps_use_the_queue_config(
    repo: Path, monkeypatch: pytest.MonkeyPatch, route: dict[str, object], auto: bool
) -> None:
    setup = "echo 'a b' && make $X"
    _queue_config(repo, setup=setup, **({"auto_land": True} if auto else {}))
    monkeypatch.chdir(repo / "src")
    out = _dispatch(repo / "src", monkeypatch, **{"complexity": "medium", **route})
    start = next(line for line in out.splitlines() if "blind-build.py" in line and " start " in line)
    words = shlex.split(start.split("`")[1])
    assert words[words.index("--setup") + 1] == setup
    last = next(line for line in out.splitlines() if LAND in line)
    assert out.index(last) > out.index("Refused idea")
    assert "exit code" in last and "Report what landed" in last and "on a branch in a worktree" in last
    assert ("after the user asks" in last) is not auto


@pytest.mark.parametrize("route", [{}, WORKERS, DELEGATED], ids=["main", "main-parallel", "worker"])
@pytest.mark.parametrize(
    "bad",
    [None, "{", "[]", '{"branch": "main"}', "[" * 100_000, "\udcff", "folder", '{"timeout_s": 1' + "0" * 400 + "}"],
)
def test_without_a_valid_queue_config_the_steps_stay_the_same(
    repo: Path, monkeypatch: pytest.MonkeyPatch, route: dict[str, object], bad: str | None
) -> None:
    before = _dispatch(repo, monkeypatch, **{"complexity": "medium", **route})
    path = repo / ".vexjoy-queue.json"
    if bad == "folder":
        path.mkdir()
    elif bad is not None:
        path.write_bytes(bad.encode("utf-8", "surrogateescape"))
    after = _dispatch(repo, monkeypatch, **{"complexity": "medium", **route})
    assert "merge-queue.py" not in after
    if route is DELEGATED:  # its prompt shows the state of the repo, where the file is news
        before, after = (text[text.index("**Auto Graph Plan") : text.index("Refused idea")] for text in (before, after))
    assert after == before
    assert "blind-build.py" in after


def test_small_work_gets_no_landing_steps(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _queue_config(repo, auto_land=True)
    assert "merge-queue.py" not in _dispatch(repo, monkeypatch, verify_cmd="true")
