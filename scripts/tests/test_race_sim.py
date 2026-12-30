"""race_sim finds a lost update, replays it exactly from the seed, and passes code that has no race."""

from __future__ import annotations

import contextlib
import json
import os
import random
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib import race_sim
from lib.race_sim import Result, simulate


def _lossy(path: Path, text: str) -> None:
    """The bug this tool exists for: read, change, write back, with nothing to stop a second writer."""
    items = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    path.write_text(json.dumps([*items, text]), encoding="utf-8")


def _safe(folder: Path, text: str) -> None:
    tmp = folder / f".{text}"
    tmp.write_text(text, encoding="utf-8")
    os.rename(tmp, folder / text)


def _run_lossy(root: Path, seed: int) -> tuple[Result, list[str]]:
    path = root / str(seed) / "q.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    result = simulate(seed, {n: lambda n=n: _lossy(path, n) for n in "ab"})
    return result, json.loads(path.read_text(encoding="utf-8"))


def test_a_lost_update_is_found_and_replays_exactly(tmp_path: Path) -> None:
    runs = {seed: _run_lossy(tmp_path, seed) for seed in range(40)}
    lost = [seed for seed, (_, items) in runs.items() if len(items) < 2]
    assert lost and len(lost) < 40, "some schedules lose a message and some do not"
    for seed in lost[:3]:
        again, items = _run_lossy(tmp_path, seed)
        assert again.trace == runs[seed][0].trace and items == runs[seed][1]


def test_different_seeds_give_different_schedules(tmp_path: Path) -> None:
    assert len({tuple(_run_lossy(tmp_path, seed)[0].trace) for seed in range(20)}) >= 4


def test_safe_code_passes_every_schedule(tmp_path: Path) -> None:
    for seed in range(60):
        folder = tmp_path / str(seed)
        folder.mkdir()
        result = simulate(seed, {n: lambda n=n, f=folder: _safe(f, n) for n in "abc"})
        assert not result.errors
        assert sorted(p.name for p in folder.iterdir()) == ["a", "b", "c"], f"seed {seed}"


def test_a_killed_actor_stops_where_it_stood(tmp_path: Path) -> None:
    states = set()
    for seed in range(60):
        folder = tmp_path / str(seed)
        folder.mkdir()

        def work(f: Path = folder) -> None:
            try:
                for n in range(8):
                    _safe(f, str(n))
            finally:
                (f / "cleanup").write_text("a dead process runs no cleanup", encoding="utf-8")

        result = simulate(seed, {"a": work}, kill=("a",))
        if "a" in result.killed:
            assert not (folder / "cleanup").exists() and "KILLED" in result.trace[-1]
            states.add(len(list(folder.iterdir())))
    assert len(states) > 3, "the kill lands at different points"


def test_time_is_simulated() -> None:
    started = time.monotonic()

    def nap() -> float:
        before = time.monotonic()
        time.sleep(3600)
        return time.monotonic() - before

    result = simulate(1, {"a": nap})
    assert result.values["a"] >= 3600 and time.monotonic() - started < 10


def test_temp_files_and_descriptors_replay(tmp_path: Path) -> None:
    def work(folder: Path) -> None:
        for _ in range(5):
            fd, name = tempfile.mkstemp(dir=folder)
            with os.fdopen(fd, "w") as handle:
                handle.write("x")
            os.unlink(name)

    def trace(run: str) -> list[str]:
        folder = tmp_path / run
        folder.mkdir()
        result = simulate(5, {n: lambda: work(folder) for n in "abc"})
        assert not result.errors
        return result.trace

    assert trace("one") == trace("two")


def test_folder_order_and_process_ids_come_from_the_simulation(tmp_path: Path) -> None:
    folder = tmp_path / "files"
    folder.mkdir()
    for name in ("b", "c", "a"):
        (folder / name).touch()
    out = simulate(1, {n: lambda: (os.listdir(folder), os.getpid()) for n in "xy"}).values
    assert out["x"][0] == ["a", "b", "c"]
    assert {out["x"][1], out["y"][1]} == {1000, 1001} and os.getpid() not in (1000, 1001)


def test_an_actor_blocked_outside_the_simulation_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(race_sim, "_TURN_LIMIT_S", 0.2)
    gate = threading.Event()

    def stuck() -> None:
        gate.wait(0.3)

    result = simulate(1, {"a": stuck, "b": stuck})
    assert any("never gave up its turn" in str(e) for e in result.errors.values())


def test_a_dead_actor_cannot_act_from_its_cleanup_code(tmp_path: Path) -> None:
    def work() -> None:
        try:
            for _ in range(100):
                time.sleep(1)
        finally:
            with contextlib.suppress(OSError):
                os.mkdir(tmp_path / "after death")

    result = simulate(1, {"a": work}, kill=("a",))
    assert "a" in result.killed and len(result.trace) == race_sim._World(1, ["a"], ("a",)).doom["a"]
    assert not (tmp_path / "after death").exists()


def test_errors_are_reported() -> None:
    def fail() -> None:
        raise ValueError("boom")

    assert isinstance(simulate(1, {"a": fail}).errors["a"], ValueError)


@pytest.mark.skipif(sys.platform == "win32", reason="needs flock")
def test_a_killed_actor_drops_its_lock(tmp_path: Path) -> None:
    import fcntl

    def hold() -> None:
        fd = os.open(tmp_path / "lock", os.O_CREAT | os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for _ in range(100):
            time.sleep(1)

    def take() -> bool:
        fd = os.open(tmp_path / "lock", os.O_CREAT | os.O_RDWR)
        for _ in range(500):
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except OSError:
                time.sleep(1)
        return False

    for seed in range(10):
        assert simulate(seed, {"hold": hold, "take": take}, kill=("hold",)).values["take"] is True


def test_a_kill_always_has_a_step_to_land_on() -> None:
    dooms = {race_sim._World(seed, ["a"], ["a"]).doom["a"] for seed in range(500)}
    assert min(dooms) == 1 and max(dooms) == 40


def test_a_bytes_path_is_named_in_the_trace() -> None:
    assert race_sim._label("open", (b"/x/y",)) == "open y" and race_sim._label("open", ("/x/z",)) == "open z"


def test_a_thread_outside_the_simulation_gets_the_real_calls(tmp_path: Path) -> None:
    seen: dict[str, object] = {}

    def outsider() -> None:
        started = time.perf_counter()
        time.sleep(0.2)
        seen["slept"] = time.perf_counter() - started
        seen["random"] = os.urandom(4)
        os.close(os.open(tmp_path / "f", os.O_CREAT | os.O_WRONLY))
        seen["done"] = True

    def actor() -> bytes:
        thread = threading.Thread(target=outsider)
        thread.start()
        thread.join()
        return os.urandom(8)

    first, second = (simulate(3, {"a": actor}) for _ in range(2))
    assert seen["done"] and seen["slept"] >= 0.2 and len(seen["random"]) == 4
    assert first.values["a"] == second.values["a"] and len(first.values["a"]) == 8


def test_waiting_for_a_lock_lets_the_holder_finish(tmp_path: Path) -> None:
    fcntl = pytest.importorskip("fcntl")
    inside: list[str] = []

    def work(name: str) -> None:
        with (tmp_path / "lock").open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            inside.append(name)
            time.sleep(1)
            assert inside == [name]
            inside.clear()

    for seed in range(20):
        assert not simulate(seed, {n: lambda n=n: work(n) for n in "abc"}).errors


def test_chance_and_the_date_come_from_the_seed(tmp_path: Path) -> None:
    def work() -> list[object]:
        out: list[object] = []
        for _ in range(4):
            if random.random() < 0.5:
                os.stat(tmp_path / ".")
            (tmp_path / "f").write_text("x", encoding="utf-8")
            out += [random.random(), datetime.now(), datetime.now(timezone.utc), datetime.utcnow()]
        return out

    before = random.getstate()
    first, second = (simulate(5, {"a": work, "b": work}) for _ in range(2))
    assert not first.errors and first.values == second.values and first.trace == second.trace
    assert random.getstate() == before
    naive, aware, utc = first.values["a"][1:4]
    assert isinstance(naive, datetime) and aware.tzinfo is timezone.utc and utc == aware.replace(tzinfo=None)
    assert datetime.now().year > 2023  # the real clock is back


def test_the_date_is_real_outside_an_actor(tmp_path: Path) -> None:
    seen: list[datetime] = []

    def work() -> None:
        thread = threading.Thread(target=lambda: seen.append(datetime.now()))
        thread.start()
        thread.join()

    simulate(1, {"a": work})
    assert abs(seen[0].timestamp() - time.time()) < 60


@pytest.mark.skipif(sys.platform == "win32", reason="needs fcntl")
def test_a_lock_that_does_not_wait_says_it_is_taken(tmp_path: Path) -> None:
    import fcntl

    def work() -> str:
        with (tmp_path / "l").open("w") as one, (tmp_path / "l").open("w") as two:
            fcntl.flock(one, fcntl.LOCK_EX)
            try:
                fcntl.flock(two, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                fcntl.flock(one, fcntl.LOCK_UN)
                fcntl.flock(two, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return "taken, then free"
        return "both got it"

    assert simulate(3, {"a": work}).values == {"a": "taken, then free"}


def test_every_clock_follows_the_seed() -> None:
    def work() -> list[object]:
        reads = (time.perf_counter_ns, time.process_time, time.process_time_ns, time.gmtime, time.localtime, time.ctime)
        return [*(read() for read in reads), time.strftime("%Y-%m-%d %H:%M:%S"), time.gmtime(0).tm_year]

    first = simulate(3, {"a": work}).values["a"]
    time.sleep(1.1)
    assert simulate(3, {"a": work}).values["a"] == first and first[-1] == 1970
    assert abs(time.mktime(time.localtime()) - time.time()) < 5, "the real clock is back"


def test_pathlib_on_python_3_10_is_watched_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """There pathlib calls `os` through a class that took its references at import."""
    import builtins
    import pathlib

    accessor = type(
        "Accessor", (), {"open": staticmethod(builtins.open), "stat": os.stat, "chmod": os.chmod, "link": print}
    )
    accessor.open = builtins.open
    monkeypatch.setattr(pathlib, "_NormalAccessor", accessor, raising=False)

    def work() -> None:
        accessor().stat(tmp_path)
        accessor().open(tmp_path / "f", "w").close()
        assert (accessor.chmod, accessor.link) == (os.chmod, print), "not calls that the seed orders"

    result = simulate(1, {"a": work})
    assert not result.errors
    trace = result.trace
    assert any("stat" in step for step in map(str, trace)) and any("fopen" in step for step in map(str, trace))
    assert accessor.open is builtins.open and accessor.stat is os.stat, "restored"
