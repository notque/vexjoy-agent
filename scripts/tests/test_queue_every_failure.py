"""Every way a batch of three can fail, and seeded schedules of submits, runs, and kills, on the real queue."""

from __future__ import annotations

import sys
from itertools import combinations
from pathlib import Path

import pytest

if sys.platform == "win32":
    pytest.skip("the queue needs fcntl; it runs on Linux and macOS", allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_merge_queue import SCRIPT, World

sys.path.insert(0, str(SCRIPT.parent))
from lib.race_sim import simulate
from lib.script_loader import load_script_module

merge_queue = load_script_module(SCRIPT, "merge_queue")
SETS = ["".join(c) for size in (1, 2, 3) for c in combinations("abc", size)]
CHUNKS = 16


def _table(number: int) -> set[str]:
    """The groups of entries whose gate fails, for one of the 2**7 possible tables."""
    return {s for bit, s in enumerate(SETS) if number >> bit & 1}


def _gate(fails: set[str]) -> str:
    return (
        "k=$(for f in a b c; do test -e $f && printf $f; done); "
        f'case " {" ".join(sorted(fails))} " in *" ${{k:-none}} "*) exit 1;; esac; echo 1 passed'
    )


def _states(world: World) -> dict[str, str]:
    return {name: entry["state"] for name, entry in zip("abc", world.status(), strict=True)}


@pytest.mark.parametrize("chunk", range(CHUNKS))
def test_every_failure_table_for_three_entries(tmp_path: Path, chunk: int) -> None:
    for number in range(chunk, 2 ** len(SETS), CHUNKS):
        fails = _table(number)
        (tmp_path / str(number)).mkdir()
        world = World(tmp_path / str(number))
        world.seed(world.config(_gate(fails)))
        for name in "abc":
            world.branch(name, {name: "1"})
            world.submit(name)
        code = world.cli("run").returncode
        states = _states(world)
        landed = "".join(n for n in "abc" if states[n] == "landed")
        assert set(states.values()) <= {"landed", "bounced"}, (fails, states)
        assert code == (0 if landed == "abc" else 1), (fails, states)
        assert world.git("log", "--reverse", "--format=%s", "main", cwd=world.origin).splitlines()[1:] == [
            f"added {n}" for n in landed
        ], (fails, states)
        # Every tip that was pushed passes, so main never broke.
        tips = [e["sha"] for e in world.events() if e["event"] == "pushing"]
        for tip in tips:
            files = world.git("ls-tree", "--name-only", tip, cwd=world.origin).split()
            assert "".join(n for n in "abc" if n in files) not in fails, (fails, states)
        # No entry is blamed without a landed state that passes and that it breaks.
        for name in (n for n in "abc" if states[n] == "bounced"):
            before = "".join(n for n in landed if n < name)
            assert "".join(sorted(before + name)) in fails, (fails, states)
        # When a failure cannot be cured by adding more, the queue lands all that can land in order.
        if all(big in fails for small in fails for big in SETS if set(small) < set(big)):
            greedy = ""
            for name in "abc":
                greedy += "" if greedy + name in fails else name
            assert landed == greedy, (fails, states)


@pytest.mark.parametrize("seed", range(12))
def test_submits_and_runs_in_any_order_land_each_entry_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seed: int
) -> None:
    world = World(tmp_path)
    world.seed(world.config("echo 1 passed"))
    for name in "abc":
        world.branch(name, {name: "1"})
    for key, value in world.env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(merge_queue.signal, "signal", lambda *_args: None)  # Only the main thread may set one.
    world.submit("a")

    def call(*args: str) -> int:
        return merge_queue.main([args[0], "--repo", str(world.user), *args[1:]])

    actors = {
        "b": lambda: call("submit", "--ref", "b"),
        "c": lambda: call("submit", "--ref", "c"),
        "run": lambda: call("run"),
        "rival": lambda: call("run"),
    }
    victim = ["run", "rival", "b", "none"][seed % 4]
    result = simulate(seed, actors, kill=[victim] if victim in actors else [])
    assert not result.errors, result.errors
    for name in "bc":
        if result.values.get(name) != 0:
            assert name in result.killed, "only a killed submit may fail"
            world.cli("submit", "--ref", name)  # Its caller tries again.
    assert world.cli("run").returncode == 0
    subjects = world.git("log", "--format=%s", "main", cwd=world.origin).splitlines()
    assert sorted(subjects[:-1]) == ["added a", "added b", "added c"], result.trace[-20:]


@pytest.mark.parametrize("seed", range(12))
def test_no_timing_leaves_the_entry_of_a_land_undecided(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seed: int
) -> None:
    world = World(tmp_path)
    world.seed(world.config("echo 1 passed"))
    for name in "abc":
        world.branch(name, {name: "1"})
    for key, value in world.env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(merge_queue.signal, "signal", lambda *_args: None)  # Only the main thread may set one.
    world.submit("a")

    def call(*args: str) -> int:
        return merge_queue.main([args[0], "--repo", str(world.user), *args[1:]])

    actors = {
        "b": lambda: call("land", "--ref", "b"),
        "c": lambda: call("land", "--ref", "c", *(["--fresh"] if seed % 2 else [])),
        "run": lambda: call("run"),
    }
    result = simulate(seed, actors, kill=["run"] if seed % 3 == 0 else [])
    assert not result.errors, result.errors
    assert (result.values["b"], result.values["c"]) == (0, 0), result.trace[-20:]
    assert {world.git("log", "-1", "--format=%s", e["sha"]): e["state"] for e in world.status()} == {
        f"added {name}": "landed" for name in "abc"
    }
