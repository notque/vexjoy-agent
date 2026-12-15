#!/usr/bin/env python3
"""Run a command in the foreground for a bounded time, then detach and keep it pollable.

A detached supervisor (this script re-run in a hidden mode, in its own
session) runs the command, sends its stdout and stderr to ``log_path``, and
writes the exit code atomically to ``exit_code_path`` when it ends. The
foreground runner streams the log for up to ``--fg-timeout-ms``:

* the command finishes in time: the runner streams all output and exits with
  the command's exit code (128+N when killed by signal N);
* the command is still running: the runner prints ``status=running`` plus
  ``pid``, ``log_path``, ``exit_code_path``, and poll commands, and exits 75
  (EX_TEMPFAIL, "try again later"), so a caller that checks only exit codes
  never reads a detach as success.

The command never inherits the runner's stdout or stderr, so a caller that
captures the runner's output gets it back when the runner exits.

Usage:
    python3 scripts/run-bounded.py [--fg-timeout-ms 5000] [--name NAME] [--cwd DIR] [--json] -- CMD [ARGS...]
    python3 scripts/run-bounded.py status RUN [--json]
    python3 scripts/run-bounded.py wait RUN [--timeout-ms 30000] [--follow] [--json]
    python3 scripts/run-bounded.py stop RUN [--grace-ms 2000]

RUN is a run id or a run directory. Runs live under ``$VEXJOY_RUN_BOUNDED_DIR``
or ``<tmp>/vexjoy-run-bounded-<uid>/`` (mode 0700, logs 0600).

Exit codes:
    child code  finished (run, wait)
    75          still running (run after detach, wait after its timeout)
    70          lost: the supervisor is gone and no exit code was recorded
    2           usage error or unknown run
    0           status and stop on success

The command runs from an argv list; no shell is involved. Wrap it in
``bash -c '...'`` yourself when you need shell syntax.

Telemetry: ``events.jsonl`` in the run directory records started, child
started, spawn failure, finished (exit code, duration_ms), detached
(fg_ms), and stop events. Only the command's basename and arg count are
recorded, never its arguments.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

EXIT_RUNNING = 75
EXIT_LOST = 70
EXIT_USAGE = 2
DEFAULT_FG_TIMEOUT_MS = 5000
DEFAULT_WAIT_TIMEOUT_MS = 30000
MAX_WAIT_TIMEOUT_MS = 600000
POLL_INTERVAL_S = 0.05
LOG_NAME = "output.log"
EXIT_CODE_NAME = "exit_code"
META_NAME = "meta.json"
PID_NAME = "supervisor.pid"
EVENTS_NAME = "events.jsonl"
SUBCOMMANDS = ("run", "status", "wait", "stop")
SUPERVISE = "_supervise"


# ---------------------------------------------------------------------------
# Paths and small file helpers
# ---------------------------------------------------------------------------


def base_dir() -> Path:
    override = os.environ.get("VEXJOY_RUN_BOUNDED_DIR")
    if override:
        return Path(override)
    uid = os.getuid() if hasattr(os, "getuid") else os.environ.get("USERNAME", "user")
    return Path(tempfile.gettempdir()) / f"vexjoy-run-bounded-{uid}"


def resolve_run(ref: str) -> Path | None:
    candidate = Path(ref)
    if candidate.is_dir() and (candidate / META_NAME).exists():
        return candidate
    candidate = base_dir() / ref
    if candidate.is_dir() and (candidate / META_NAME).exists():
        return candidate
    return None


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(tmp, path)


def _event(run_dir: Path, event: str, **fields: object) -> None:
    """Append one telemetry line. Never raises."""
    try:
        record = {"ts": round(time.time(), 3), "event": event, **fields}
        fd = os.open(run_dir / EVENTS_NAME, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
    except Exception:
        pass


def read_meta(run_dir: Path) -> dict:
    """Run metadata plus ``pid`` from the separate supervisor pid file.

    The runner writes ``meta.json`` once before spawning; only the supervisor
    rewrites it later (to add ``child_pid``). The pid lives in its own file so
    the two processes never race on one read-modify-write.
    """
    try:
        meta = json.loads((run_dir / META_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    try:
        meta["pid"] = int((run_dir / PID_NAME).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        meta.setdefault("pid", None)
    return meta


def read_exit_code(run_dir: Path) -> int | None:
    try:
        return int((run_dir / EXIT_CODE_NAME).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    if os.name == "nt":  # pragma: no cover - Windows only
        try:
            import ctypes

            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            code = ctypes.c_ulong()
            ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(handle)
            return code.value == 259
        except Exception:
            return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def normalize_returncode(code: int) -> int:
    return 128 + (-code) if code < 0 else code


# ---------------------------------------------------------------------------
# Supervisor (detached; owns the child and records its exit code)
# ---------------------------------------------------------------------------


def supervise(run_dir: Path, argv: list[str], cwd: str | None) -> int:
    started = time.monotonic()
    _write_atomic(run_dir / PID_NAME, f"{os.getpid()}\n")
    log_fd = os.open(run_dir / LOG_NAME, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    child: subprocess.Popen | None = None

    def _forward(signum: int, _frame: object) -> None:
        if child is not None and child.poll() is None:
            try:
                child.send_signal(signum)
            except OSError:
                pass

    if os.name != "nt":
        signal.signal(signal.SIGTERM, _forward)
        signal.signal(signal.SIGINT, _forward)
    try:
        child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log_fd, stderr=log_fd, cwd=cwd)
    except OSError as exc:
        os.write(log_fd, f"run-bounded: could not start {Path(argv[0]).name}: {exc.strerror or exc}\n".encode())
        os.close(log_fd)
        code = 127 if isinstance(exc, FileNotFoundError) else 126
        _event(run_dir, "spawn-failed", reason=type(exc).__name__, exit_code=code)
        _write_atomic(run_dir / EXIT_CODE_NAME, f"{code}\n")
        return code
    meta = read_meta(run_dir)
    meta.pop("pid", None)
    meta["child_pid"] = child.pid
    _write_atomic(run_dir / META_NAME, json.dumps(meta, indent=2, sort_keys=True) + "\n")
    _event(run_dir, "child-started", child_pid=child.pid)
    while True:
        try:
            returncode = child.wait()
            break
        except InterruptedError:  # pragma: no cover - PEP 475 retries for us
            continue
    os.close(log_fd)
    code = normalize_returncode(returncode)
    _event(run_dir, "finished", exit_code=code, duration_ms=round((time.monotonic() - started) * 1000, 1))
    _write_atomic(run_dir / EXIT_CODE_NAME, f"{code}\n")
    return code


# ---------------------------------------------------------------------------
# Foreground runner
# ---------------------------------------------------------------------------


def _new_run_dir(name: str) -> tuple[str, Path]:
    root = base_dir()
    root.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in name)[:40] or "run"
    run_id = f"{safe}-{time.strftime('%Y%m%dT%H%M%S')}-{os.urandom(3).hex()}"
    run_dir = root / run_id
    run_dir.mkdir(mode=0o700)
    return run_id, run_dir


def _spawn_supervisor(run_dir: Path, argv: list[str], cwd: str | None) -> subprocess.Popen:
    cmd = [sys.executable, str(Path(__file__).resolve()), SUPERVISE, str(run_dir)]
    if cwd:
        cmd += ["--cwd", cwd]
    cmd += ["--", *argv]
    log_fd = os.open(run_dir / LOG_NAME, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": log_fd, "close_fds": True}
    if os.name == "nt":  # pragma: no cover - Windows only
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | 0x00000008  # DETACHED_PROCESS
    else:
        kwargs["start_new_session"] = True
    try:
        return subprocess.Popen(cmd, **kwargs)
    finally:
        os.close(log_fd)


class LogTail:
    """Incremental reader that copies new log bytes to a stream."""

    def __init__(self, path: Path, out) -> None:
        self.path = path
        self.out = out
        self.offset = 0

    def pump(self) -> None:
        try:
            with open(self.path, "rb") as handle:
                handle.seek(self.offset)
                chunk = handle.read()
        except OSError:
            return
        if chunk:
            self.offset += len(chunk)
            self.out.write(chunk)
            self.out.flush()


def _status_record(run_dir: Path) -> dict:
    meta = read_meta(run_dir)
    code = read_exit_code(run_dir)
    if code is None:
        alive = pid_alive(meta.get("pid"))
        code = read_exit_code(run_dir)  # it may have landed between the two reads
        state = "finished" if code is not None else ("running" if alive else "lost")
    else:
        state = "finished"
    log_path = run_dir / LOG_NAME
    try:
        log_bytes = log_path.stat().st_size
    except OSError:
        log_bytes = 0
    record = {
        "status": state,
        "run_id": meta.get("run_id", run_dir.name),
        "pid": meta.get("pid"),
        "child_pid": meta.get("child_pid"),
        "log_path": str(log_path),
        "exit_code_path": str(run_dir / EXIT_CODE_NAME),
        "log_bytes": log_bytes,
        "elapsed_s": round(time.time() - float(meta.get("started_at", time.time())), 1),
    }
    if code is not None:
        record["exit_code"] = code
    return record


def _print_record(record: dict, as_json: bool, script: str) -> None:
    if as_json:
        print(json.dumps(record, sort_keys=True))
        return
    for key in ("status", "run_id", "pid", "child_pid", "exit_code", "log_path", "exit_code_path", "elapsed_s"):
        if key in record and record[key] is not None:
            print(f"{key}={record[key]}")
    if record["status"] == "running":
        print(f"poll=python3 {script} status {record['run_id']}")
        print(f"wait=python3 {script} wait {record['run_id']} --timeout-ms 30000")
        print(f"tail=tail -f {record['log_path']}")
        print(f"stop=python3 {script} stop {record['run_id']}")


def _exit_for(record: dict) -> int:
    if record["status"] == "finished":
        return int(record.get("exit_code", 1))
    return EXIT_RUNNING if record["status"] == "running" else EXIT_LOST


def cmd_run(args: argparse.Namespace) -> int:
    argv = list(args.command)
    if argv and argv[0] == "--":
        argv = argv[1:]
    if not argv:
        print("run-bounded: missing command after --", file=sys.stderr)
        return EXIT_USAGE
    if args.cwd and not Path(args.cwd).is_dir():
        print(f"run-bounded: --cwd is not a directory: {args.cwd}", file=sys.stderr)
        return EXIT_USAGE
    run_id, run_dir = _new_run_dir(args.name or Path(argv[0]).name)
    started = time.time()
    meta = {
        "schema": 1,
        "run_id": run_id,
        "command_name": Path(argv[0]).name,
        "argc": len(argv),
        "cwd": str(Path(args.cwd).resolve()) if args.cwd else os.getcwd(),
        "started_at": started,
        "fg_timeout_ms": args.fg_timeout_ms,
        "log_path": str(run_dir / LOG_NAME),
        "exit_code_path": str(run_dir / EXIT_CODE_NAME),
    }
    _write_atomic(run_dir / META_NAME, json.dumps(meta, indent=2, sort_keys=True) + "\n")
    _event(run_dir, "started", command_name=meta["command_name"], argc=len(argv), fg_timeout_ms=args.fg_timeout_ms)
    proc = _spawn_supervisor(run_dir, argv, args.cwd)
    _write_atomic(run_dir / PID_NAME, f"{proc.pid}\n")

    tail = LogTail(run_dir / LOG_NAME, sys.stdout.buffer)
    deadline = time.monotonic() + args.fg_timeout_ms / 1000.0
    try:
        while True:
            tail.pump()
            code = read_exit_code(run_dir)
            if code is not None:
                tail.pump()
                proc.wait(timeout=5)
                return code
            if proc.poll() is not None and read_exit_code(run_dir) is None:
                tail.pump()
                _event(run_dir, "lost", reason="supervisor-exited-without-code", supervisor_rc=proc.returncode)
                record = _status_record(run_dir)
                _print_record(record, args.json, _script_ref())
                return _exit_for(record)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(POLL_INTERVAL_S, remaining))
    except KeyboardInterrupt:
        _stop_run(run_dir, grace_s=2.0)
        _event(run_dir, "interrupted")
        return 130
    _event(run_dir, "detached", fg_ms=args.fg_timeout_ms)
    record = _status_record(run_dir)
    if record["status"] == "finished":
        tail.pump()
        return int(record["exit_code"])
    sys.stdout.flush()
    _print_record(record, args.json, _script_ref())
    return _exit_for(record)


def _script_ref() -> str:
    return str(Path(__file__).resolve())


# ---------------------------------------------------------------------------
# status / wait / stop
# ---------------------------------------------------------------------------


def cmd_status(args: argparse.Namespace) -> int:
    run_dir = resolve_run(args.run)
    if run_dir is None:
        print(f"run-bounded: unknown run: {args.run}", file=sys.stderr)
        return EXIT_USAGE
    _print_record(_status_record(run_dir), args.json, _script_ref())
    return 0


def cmd_wait(args: argparse.Namespace) -> int:
    run_dir = resolve_run(args.run)
    if run_dir is None:
        print(f"run-bounded: unknown run: {args.run}", file=sys.stderr)
        return EXIT_USAGE
    timeout_ms = max(0, min(args.timeout_ms, MAX_WAIT_TIMEOUT_MS))
    deadline = time.monotonic() + timeout_ms / 1000.0
    tail = LogTail(run_dir / LOG_NAME, sys.stdout.buffer) if args.follow else None
    while True:
        if tail:
            tail.pump()
        record = _status_record(run_dir)
        if record["status"] != "running":
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(POLL_INTERVAL_S * 2, remaining))
    if tail:
        tail.pump()
    _print_record(record, args.json, _script_ref())
    return _exit_for(record)


def _stop_run(run_dir: Path, grace_s: float) -> str:
    meta = read_meta(run_dir)
    pid = meta.get("pid")
    if read_exit_code(run_dir) is not None or not pid_alive(pid):
        return "not-running"
    if os.name == "nt":  # pragma: no cover - Windows only
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
        return "killed"
    # The supervisor leads its own session, so its pid is the process group id.
    # Signalling the group reaches grandchildren such as `bash -c` pipelines.
    try:
        os.killpg(pid, signal.SIGTERM)
    except OSError:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return "not-running"
    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline:
        if read_exit_code(run_dir) is not None:
            return "terminated"
        time.sleep(POLL_INTERVAL_S)
    try:
        os.killpg(pid, signal.SIGKILL)
    except OSError:
        pass
    return "killed"


def cmd_stop(args: argparse.Namespace) -> int:
    run_dir = resolve_run(args.run)
    if run_dir is None:
        print(f"run-bounded: unknown run: {args.run}", file=sys.stderr)
        return EXIT_USAGE
    outcome = _stop_run(run_dir, grace_s=max(0, args.grace_ms) / 1000.0)
    _event(run_dir, "stop", outcome=outcome)
    print(f"stop={outcome}")
    record = _status_record(run_dir)
    _print_record(record, False, _script_ref())
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _non_negative_int(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return value


def build_run_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run-bounded.py",
        description="Run a command in the foreground up to --fg-timeout-ms, then detach and stay pollable.",
    )
    parser.add_argument("--fg-timeout-ms", type=_non_negative_int, default=DEFAULT_FG_TIMEOUT_MS)
    parser.add_argument("--name", help="run id prefix (default: command basename)")
    parser.add_argument("--cwd", help="working directory for the command")
    parser.add_argument("--json", action="store_true", help="print the detach record as one JSON line")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- CMD [ARGS...]")
    return parser


def build_control_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="run-bounded.py", description="Inspect or control a bounded run.")
    sub = parser.add_subparsers(dest="action", required=True)
    status = sub.add_parser("status", help="print the run's state")
    status.add_argument("run")
    status.add_argument("--json", action="store_true")
    wait = sub.add_parser("wait", help="wait up to --timeout-ms for the run to finish")
    wait.add_argument("run")
    wait.add_argument("--timeout-ms", type=_non_negative_int, default=DEFAULT_WAIT_TIMEOUT_MS)
    wait.add_argument("--follow", action="store_true", help="stream new log output while waiting")
    wait.add_argument("--json", action="store_true")
    stop = sub.add_parser("stop", help="SIGTERM the run's process group, then SIGKILL it after --grace-ms")
    stop.add_argument("run")
    stop.add_argument("--grace-ms", type=_non_negative_int, default=2000)
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == SUPERVISE:
        sup = argparse.ArgumentParser(prog="run-bounded.py _supervise")
        sup.add_argument("run_dir")
        sup.add_argument("--cwd")
        sup.add_argument("command", nargs=argparse.REMAINDER)
        ns = sup.parse_args(argv[1:])
        command = ns.command[1:] if ns.command[:1] == ["--"] else ns.command
        return supervise(Path(ns.run_dir), command, ns.cwd)
    if argv and argv[0] in ("status", "wait", "stop"):
        args = build_control_parser().parse_args(argv)
        return {"status": cmd_status, "wait": cmd_wait, "stop": cmd_stop}[args.action](args)
    if argv and argv[0] == "run":
        argv = argv[1:]
    return cmd_run(build_run_parser().parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
