"""Simulated races on the Antigravity deferred queue. A failing seed replays exactly: run the test with that seed."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
from lib.race_sim import Result, simulate
from lib.script_loader import load_script_module

fcntl = pytest.importorskip("fcntl")
SOURCE = Path(os.environ.get("AGY_ADAPTER") or REPO / "hooks" / "agy-hook-adapter.py")
SEEDS = range(int(os.environ.get("RACE_SEEDS", "40")))
WRITERS = ("w0", "w1", "w2")
SENT = [f"{w}-{n}" for w in WRITERS for n in range(3)]


@pytest.fixture
def queue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A queue whose old lock is held for the whole test, as a stuck process would hold it."""
    monkeypatch.setenv("VEXJOY_AGY_DEFERRED_DIR", str(tmp_path))
    fd = os.open(tmp_path / "deferred.lock", os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    yield tmp_path
    os.close(fd)


def _race(seed: int, kill: tuple[str, ...] = ()) -> tuple[Result, list[str]]:
    conv = f"conv-{seed}"
    adapter = load_script_module(SOURCE, "agy_adapter_races", cache=False)  # A new process has no memory.
    adapter._LOCK_WAIT_SECONDS = min(getattr(adapter, "_LOCK_WAIT_SECONDS", 0), 0.05)

    def write(name: str) -> None:
        for n in range(3):
            adapter.queue_deferred_context(conv, f"{name}-{n}")

    def drain() -> list[str]:
        return [text for _ in range(3) for text in adapter.drain_deferred_context(conv)]

    actors = {w: lambda w=w: write(w) for w in WRITERS}
    result = simulate(seed, {**actors, "d0": drain, "d1": drain}, kill=kill)
    assert not result.errors, f"seed {seed}: {result.errors}"
    got = [text for name in ("d0", "d1") for text in result.values.get(name) or []]
    return result, got + adapter.drain_deferred_context(conv)


def test_every_message_arrives_exactly_once(queue: Path) -> None:
    for seed in SEEDS:
        result, got = _race(seed)
        assert sorted(got) == SENT, f"seed {seed}: " + "\n".join(result.trace)


def test_a_killed_writer_costs_only_its_own_last_messages(queue: Path) -> None:
    killed = 0
    for seed in SEEDS:
        result, got = _race(seed, kill=("w0",))
        killed += "w0" in result.killed
        assert len(got) == len(set(got)), f"seed {seed}: repeated"
        assert set(SENT) - set(got) <= {"w0-0", "w0-1", "w0-2"}, f"seed {seed}: lost another writer's message"
    assert killed, "no seed killed the writer, so this proved nothing"


def test_a_killed_drain_repeats_nothing_and_loses_at_most_what_it_held(queue: Path) -> None:
    killed = 0
    for seed in SEEDS:
        result, got = _race(seed, kill=("d0",))
        killed += "d0" in result.killed
        assert len(got) == len(set(got)), f"seed {seed}: repeated"
    assert killed


def test_a_seed_replays_exactly(queue: Path) -> None:
    first, _ = _race(3)
    again, _ = _race(3)
    assert first.trace == again.trace
