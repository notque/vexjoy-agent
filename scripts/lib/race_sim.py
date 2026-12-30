"""Deterministic simulation of processes that race on files. One seed is one schedule, and it replays exactly.

Each actor runs in its own thread, and only one runs at a time. Before every file-system call the actor stops and the
seed picks who goes next. Time, random bytes, and process ids are simulated, so a run depends on nothing but the seed.
``kill`` ends an actor at a call the seed picks, as a killed process would: no cleanup code takes effect after it.

    result = simulate(seed=7, actors={"writer": write, "reader": read}, kill=("writer",))
    result.trace    # every step, for a byte-for-byte replay
"""

from __future__ import annotations

import builtins
import contextlib
import datetime
import io
import os
import pathlib
import random
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any
from unittest import mock

_CALLS = (
    "open", "close", "write", "read", "rename", "replace", "link", "unlink", "remove", "listdir", "scandir", "mkdir",
    "rmdir", "stat", "fsync", "utime",
)  # fmt: skip
_TURN_LIMIT_S = 60.0


class Killed(BaseException):
    """Raised inside an actor at the point where its process dies."""


@dataclass
class Result:
    """What one schedule did."""

    seed: int
    trace: list[str] = field(default_factory=list)
    values: dict[str, Any] = field(default_factory=dict)
    errors: dict[str, BaseException] = field(default_factory=dict)
    killed: set[str] = field(default_factory=set)


class _World:
    def __init__(self, seed: int, names: list[str], kill: Iterable[str]) -> None:
        self.rng = random.Random(seed)
        self.result = Result(seed)
        self.turn = threading.Condition()
        self.current: str | None = None
        self.live = list(names)
        self.clock = 1_700_000_000_000_000_000
        self.actors: dict[int, str] = {}
        self.doom = {name: self.rng.randint(1, 40) for name in kill}
        self.fds: dict[str, set[int]] = {name: set() for name in names}
        self.pids = {name: 1000 + i for i, name in enumerate(names)}

    def me(self) -> str | None:
        return self.actors.get(threading.get_ident())

    def pick(self) -> None:
        self.current = self.rng.choice(self.live) if self.live else None
        self.turn.notify_all()

    def wait(self, name: str) -> None:
        if not self.turn.wait_for(lambda: self.current == name, _TURN_LIMIT_S):
            raise RuntimeError(f"race_sim: {self.current} never gave up its turn (blocked outside the simulation)")

    def step(self, what: str) -> None:
        """Let the seed choose who runs next, then return when it is this actor's turn again."""
        name = self.me()
        if name is None:
            return
        if name in self.result.killed:
            raise Killed
        with self.turn:
            self.clock += self.rng.randint(1_000, 50_000)  # planted-bug: ok - any small step will do
            self.pick()
            self.wait(name)
            if name in self.doom:
                self.doom[name] -= 1
                if self.doom[name] == 0:
                    self.result.killed.add(name)
                    self.result.trace.append(f"{name} KILLED before {what}")
                    raise Killed
            self.result.trace.append(f"{name} {what}")


def _label(call: str, args: tuple[Any, ...]) -> str:
    paths = [os.path.basename(os.fspath(a)) for a in args[:2] if isinstance(a, (str, bytes, os.PathLike))]
    return " ".join([call, *(p if isinstance(p, str) else os.fsdecode(p) for p in paths)])


def _patches(world: _World) -> list[Any]:
    def wrap(call: str, real: Callable[..., Any]) -> Callable[..., Any]:
        def run(*args: Any, **kwargs: Any) -> Any:
            world.step(_label(call, args))
            value = real(*args, **kwargs)
            name = world.me()
            if name and call == "open" and isinstance(value, int):
                world.fds[name].add(value)
            elif name and call in {"close", "fopen"} and isinstance(args[0], int):
                # A file object made from a descriptor closes it itself.
                world.fds[name].discard(args[0])
            if call == "listdir":
                value = sorted(value)  # The disk's own order is not part of the seed.
            return value

        return run

    def sleep(seconds: float) -> None:
        if world.me() is None:
            return real_sleep(seconds)
        world.clock += int(seconds * 1e9)
        world.step("sleep")

    def simulated(value: Callable[[], Any], real: Callable[..., Any]) -> Callable[..., Any]:
        return lambda *args: value() if world.me() else real(*args)

    real_sleep = time.sleep
    now = {
        "time": lambda: world.clock / 1e9,
        "time_ns": lambda: world.clock,
        "monotonic": lambda: world.clock / 1e9,
        "monotonic_ns": lambda: world.clock,
        "perf_counter": lambda: world.clock / 1e9,
        "perf_counter_ns": lambda: world.clock,
        "process_time": lambda: world.clock / 1e9,
        "process_time_ns": lambda: world.clock,
    }
    real_gmtime, real_localtime, real_strftime = time.gmtime, time.localtime, time.strftime

    def at(seconds: float | None) -> float | None:
        return world.clock / 1e9 if seconds is None and world.me() else seconds

    texts: dict[str, Any] = {
        "gmtime": lambda secs=None: real_gmtime(at(secs)),
        "localtime": lambda secs=None: real_localtime(at(secs)),
        "strftime": lambda form, when=None: real_strftime(form, when or real_localtime(at(None))),
        "ctime": lambda secs=None: time.asctime(real_localtime(at(secs))),
    }
    out = [mock.patch.object(os, c, wrap(c, getattr(os, c))) for c in _CALLS if hasattr(os, c)]
    real_open = builtins.open
    opened = wrap("fopen", real_open)
    out += [mock.patch.object(builtins, "open", opened), mock.patch.object(io, "open", opened)]
    accessor = getattr(pathlib, "_NormalAccessor", None)  # Python 3.10: pathlib keeps its own references
    for call, real in list(vars(accessor).items()) if accessor else []:
        if real is real_open:
            out.append(mock.patch.object(accessor, call, staticmethod(opened)))
        elif call in _CALLS and hasattr(os, call) and real is getattr(os, call):
            out.append(mock.patch.object(accessor, call, staticmethod(wrap(call, getattr(os, call)))))
    out += [mock.patch.object(time, n, simulated(f, getattr(time, n))) for n, f in now.items()]
    out += [mock.patch.object(time, n, f) for n, f in texts.items()]
    out.append(mock.patch.object(time, "sleep", sleep))

    class Clock(datetime.datetime):
        """`datetime.now()` reads the system clock in C, so the class itself is replaced where a module holds it."""

        @classmethod
        def now(cls, tz: datetime.tzinfo | None = None) -> Any:  # a real datetime, not this class
            return real_datetime.fromtimestamp(world.clock / 1e9, tz) if world.me() else real_datetime.now(tz)

        @classmethod
        def utcnow(cls) -> Any:
            return cls.now(datetime.timezone.utc).replace(tzinfo=None)

    real_datetime = datetime.datetime
    for module in list(sys.modules.values()):
        for name, value in list(getattr(module, "__dict__", {}).items()):
            if value is real_datetime and module is not sys.modules[__name__]:
                out.append(mock.patch.object(module, name, Clock))
    out.append(mock.patch.object(os, "getpid", simulated(lambda: world.pids[world.me() or ""], os.getpid)))

    def urandom(count: int, _real: Callable[[int], bytes] = os.urandom) -> bytes:
        return world.rng.randbytes(count) if world.me() else _real(count)

    names: Any = (f"tmp{world.rng.randrange(16**8):08x}" for _ in iter(int, 1))
    out.append(mock.patch.object(tempfile, "_name_sequence", names))
    out += [mock.patch.object(os, "urandom", urandom), mock.patch.object(random, "_urandom", urandom)]
    with contextlib.suppress(ImportError):
        import fcntl

        real_flock = fcntl.flock

        def flock(handle: Any, flags: int) -> None:
            """Waiting for a lock gives up the turn, so that the actor that holds it can let go."""
            while True:
                world.step("flock")
                if world.me() is None or flags & (fcntl.LOCK_NB | fcntl.LOCK_UN):
                    return real_flock(handle, flags)
                with contextlib.suppress(BlockingIOError):
                    return real_flock(handle, flags | fcntl.LOCK_NB)

        out.append(mock.patch.object(fcntl, "flock", flock))
    return out


def simulate(seed: int, actors: dict[str, Callable[[], Any]], kill: Iterable[str] = ()) -> Result:
    """Run *actors* under the schedule that *seed* names. Errors are kept in the result, not raised."""
    world = _World(seed, list(actors), kill)
    result = world.result
    real_close = os.close

    def body(name: str, work: Callable[[], Any]) -> None:
        world.actors[threading.get_ident()] = name
        try:
            with world.turn:
                world.wait(name)
            result.values[name] = work()
        except Killed:
            pass
        except BaseException as exc:
            result.errors[name] = exc
        finally:
            for fd in world.fds[name]:
                with contextlib.suppress(OSError):  # An ended process drops its locks and files.
                    real_close(fd)
            with world.turn:
                world.live.remove(name)
                world.pick()

    shared = random.getstate()
    random.seed(seed)  # One actor runs at a time, so the shared generator is part of the schedule too.
    # planted-bug: ok - daemon only matters to a run that hangs
    threads = [threading.Thread(target=body, args=item, daemon=True) for item in actors.items()]
    with contextlib.ExitStack() as stack:
        stack.callback(random.setstate, shared)
        for patch in _patches(world):
            stack.enter_context(patch)
        for thread in threads:
            thread.start()
        with world.turn:
            world.pick()
        for thread in threads:
            thread.join(_TURN_LIMIT_S * 2)
    if any(thread.is_alive() for thread in threads):
        raise RuntimeError(f"race_sim: seed {seed} did not finish")
    return result
