"""Tests for scripts/run-bounded.py: finish in the foreground, detach, poll, stop.

Every wait is bounded by the tool's own deadlines or a subprocess timeout; no
test sleeps. Teardown stops any run a test left behind.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "run-bounded.py"
PY = sys.executable


@pytest.fixture
def runs(tmp_path: Path):
    base = tmp_path / "runs"
    yield base
    if base.is_dir():
        for run_dir in base.iterdir():
            pid_file = run_dir / "supervisor.pid"
            if pid_file.exists() and not (run_dir / "exit_code").exists():
                try:
                    os.killpg(int(pid_file.read_text().strip()), signal.SIGKILL)
                except (OSError, ValueError):
                    pass


def _run(runs: Path, *args: str, timeout: float = 20) -> tuple[subprocess.CompletedProcess[str], float]:
    env = {**os.environ, "VEXJOY_RUN_BOUNDED_DIR": str(runs)}
    started = time.monotonic()
    result = subprocess.run(
        [PY, str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=timeout, check=False
    )
    return result, time.monotonic() - started


def _fields(stdout: str) -> dict[str, str]:
    return dict(line.split("=", 1) for line in stdout.splitlines() if "=" in line)


def _events(run_dir: Path) -> list[str]:
    return [json.loads(line)["event"] for line in (run_dir / "events.jsonl").read_text().splitlines()]


def test_fast_command_streams_both_streams_and_returns_its_exit_code(runs: Path) -> None:
    code = "import sys; print('out-line'); print('err-line', file=sys.stderr); sys.exit(3)"
    result, _ = _run(runs, "--", PY, "-c", code)
    assert result.returncode == 3
    assert "out-line" in result.stdout and "err-line" in result.stdout
    assert "status=running" not in result.stdout
    (run_dir,) = runs.iterdir()
    assert (run_dir / "exit_code").read_text().strip() == "3"
    assert _events(run_dir) == ["started", "child-started", "finished"]


def test_signal_death_maps_to_128_plus_signal(runs: Path) -> None:
    result, _ = _run(runs, "--", PY, "-c", "import os, signal; os.kill(os.getpid(), signal.SIGTERM)")
    assert result.returncode == 128 + signal.SIGTERM


def test_argv_is_not_interpreted_by_a_shell(runs: Path) -> None:
    result, _ = _run(runs, "--", PY, "-c", "import sys; print(sys.argv[1])", "$(echo injected); echo x")
    assert result.returncode == 0
    assert result.stdout.strip() == "$(echo injected); echo x"


def test_slow_command_detaches_within_the_bound_then_wait_yields_the_real_code(runs: Path, tmp_path: Path) -> None:
    sentinel = tmp_path / "release-child"
    child = (
        "import pathlib, sys, time\n"
        "print('begin', flush=True)\n"
        f"gate = pathlib.Path({str(sentinel)!r})\n"
        "deadline = time.monotonic() + 20\n"
        "while not gate.exists() and time.monotonic() < deadline:\n"
        "    time.sleep(0.02)\n"
        "print('end')\n"
        "sys.exit(4)\n"
    )
    result, elapsed = _run(runs, "--fg-timeout-ms", "200", "--name", "slow", "--", PY, "-c", child)
    assert result.returncode == 75
    assert elapsed < 10, f"runner held the caller for {elapsed:.2f}s"
    fields = _fields(result.stdout)
    assert fields["status"] == "running"
    assert int(fields["pid"]) > 0
    assert Path(fields["log_path"]).is_file()
    assert not Path(fields["exit_code_path"]).exists()
    assert fields["run_id"].startswith("slow-")

    status, _ = _run(runs, "status", fields["run_id"], "--json")
    assert json.loads(status.stdout)["status"] == "running"
    sentinel.write_text("go")

    waited, _ = _run(runs, "wait", fields["run_id"], "--timeout-ms", "10000", "--follow")
    assert waited.returncode == 4
    assert "end" in waited.stdout and _fields(waited.stdout)["status"] == "finished"
    assert Path(fields["exit_code_path"]).read_text().strip() == "4"
    assert "detached" in _events(Path(fields["log_path"]).parent)


def test_wait_timeout_returns_running_without_blocking(runs: Path) -> None:
    result, _ = _run(runs, "--fg-timeout-ms", "0", "--json", "--", PY, "-c", "import time; time.sleep(30)")
    record = json.loads(result.stdout.strip().splitlines()[-1])
    assert result.returncode == 75 and record["status"] == "running"
    waited, elapsed = _run(runs, "wait", record["run_id"], "--timeout-ms", "150")
    assert waited.returncode == 75 and elapsed < 5
    stopped, _ = _run(runs, "stop", record["run_id"], "--grace-ms", "3000")
    assert "stop=terminated" in stopped.stdout
    final, _ = _run(runs, "status", record["run_id"], "--json")
    final_record = json.loads(final.stdout)
    assert final_record["status"] == "finished"
    assert final_record["exit_code"] == 128 + signal.SIGTERM


def test_stop_reaches_grandchildren_of_a_shell_wrapper(runs: Path, tmp_path: Path) -> None:
    pid_file = tmp_path / "grandchild.pid"
    script = f"sleep 60 & echo $! > {pid_file}; wait"
    result, _ = _run(runs, "--fg-timeout-ms", "0", "--json", "--", "bash", "-c", script)
    record = json.loads(result.stdout.strip().splitlines()[-1])
    waited, _ = _run(runs, "wait", record["run_id"], "--timeout-ms", "300")
    assert waited.returncode == 75
    deadline = time.monotonic() + 5
    while not pid_file.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    grandchild = int(pid_file.read_text().strip())
    stopped, _ = _run(runs, "stop", record["run_id"], "--grace-ms", "3000")
    assert "stop=terminated" in stopped.stdout
    deadline = time.monotonic() + 5
    while Path(f"/proc/{grandchild}").exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not Path(f"/proc/{grandchild}").exists(), "stop left the grandchild running"


def test_lost_run_reports_exit_70(runs: Path) -> None:
    run_dir = runs / "ghost-1"
    run_dir.mkdir(parents=True)
    (run_dir / "meta.json").write_text(json.dumps({"run_id": "ghost-1", "started_at": time.time()}))
    proc = subprocess.Popen([PY, "-c", "pass"])
    proc.wait()
    (run_dir / "supervisor.pid").write_text(f"{proc.pid}\n")
    status, _ = _run(runs, "status", "ghost-1", "--json")
    assert json.loads(status.stdout)["status"] == "lost"
    waited, _ = _run(runs, "wait", str(run_dir), "--timeout-ms", "100")
    assert waited.returncode == 70


def test_missing_executable_exits_127(runs: Path) -> None:
    result, _ = _run(runs, "--", "definitely-not-a-command-xyz")
    assert result.returncode == 127
    assert "could not start definitely-not-a-command-xyz" in result.stdout


@pytest.mark.parametrize("args", [["--"], [], ["status", "no-such-run"], ["wait", "no-such-run"]])
def test_usage_errors_exit_2(runs: Path, args: list[str]) -> None:
    result, _ = _run(runs, *args)
    assert result.returncode == 2


def test_telemetry_records_command_name_but_not_arguments(runs: Path) -> None:
    _run(runs, "--", PY, "-c", "print('secret-arg-value')")
    (run_dir,) = runs.iterdir()
    events = (run_dir / "events.jsonl").read_text()
    meta = (run_dir / "meta.json").read_text()
    assert "secret-arg-value" not in events and "secret-arg-value" not in meta
    assert json.loads(meta)["argc"] == 3
    assert oct((run_dir / "output.log").stat().st_mode & 0o777) == "0o600"
