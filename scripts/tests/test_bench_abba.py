"""bench-abba.py fails a change that is slower, hungrier, or broken, and passes the same code against itself."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.script_loader import load_script_module

SCRIPT = Path(__file__).resolve().parents[1] / "bench-abba.py"
bench = load_script_module(SCRIPT, "bench_abba")
pytestmark = pytest.mark.skipif(not hasattr(os, "fork"), reason="needs fork")

FAST = "sum(range(300000))\n"
SLOW = "sum(range(9000000))\n"
HUNGRY = "x = b'1' * 60_000_000\n"


def _bench(
    tmp: Path, old: str | None, new: str, setup: str | None = None, **case: object
) -> subprocess.CompletedProcess[str]:
    clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env = {**clean, **{f"GIT_{r}_{f}": "t@localhost" for r in ("AUTHOR", "COMMITTER") for f in ("NAME", "EMAIL")}}
    repo = tmp / "repo"
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(repo), *args], env=env, check=True, capture_output=True)

    git("init", "-q")
    for tag, text in (("old", old), ("new", new)):
        if text is not None:
            (repo / "work.py").write_text(text, encoding="utf-8")
        git("add", "-A")
        git("commit", "-q", "--allow-empty", "-m", tag)
        git("tag", tag)
    spec = {
        "setup": [setup] if setup else [],
        "cases": [{"name": "work", "command": f"{sys.executable} work.py", "needs": ["work.py"], **case}],
    }
    (tmp / "cases.json").write_text(json.dumps(spec), encoding="utf-8")
    cmd = [sys.executable, str(SCRIPT), "--repo", str(repo), "--base", "old", "--head", "new", "--rounds", "5"]
    return subprocess.run(
        [*cmd, "--cases", str(tmp / "cases.json")], env=env, capture_output=True, text=True, timeout=120, check=False
    )


def test_same_code_passes(tmp_path: Path) -> None:
    proc = _bench(tmp_path, FAST, FAST)
    assert proc.returncode == 0, proc.stdout


def test_slower_code_is_refused(tmp_path: Path) -> None:
    proc = _bench(tmp_path, FAST, SLOW)
    assert proc.returncode == 1 and "REGRESSED" in proc.stdout


def test_hungrier_code_is_refused(tmp_path: Path) -> None:
    proc = _bench(tmp_path, "x = 1\n", HUNGRY)
    assert proc.returncode == 1 and re.search(r"peak_kb x[\d.]+ REGRESSED", proc.stdout)


def test_faster_code_passes(tmp_path: Path) -> None:
    assert _bench(tmp_path, SLOW, FAST).returncode == 0


def test_code_that_stopped_working_is_refused(tmp_path: Path) -> None:
    proc = _bench(tmp_path, FAST, "raise SystemExit(3)\n")
    assert proc.returncode == 1 and "FAILS on the new code (exit 3)" in proc.stdout


def test_accepted_exit_code_is_not_a_failure(tmp_path: Path) -> None:
    assert _bench(tmp_path, "raise SystemExit(3)\n", "raise SystemExit(3)\n", ok_codes=[3]).returncode == 0


def test_new_case_is_skipped(tmp_path: Path) -> None:
    proc = _bench(tmp_path, None, FAST)
    assert proc.returncode == 0 and "nothing to compare" in proc.stdout


def test_case_reads_its_stdin(tmp_path: Path) -> None:
    text = "import sys\nraise SystemExit(0 if sys.stdin.read() == 'hi' else 5)\n"
    assert _bench(tmp_path, text, text, stdin="hi").returncode == 0


@pytest.mark.parametrize(
    ("old", "new", "bad"),
    [
        ([(1, 1)] * 5, [(1, 1)] * 5, False),
        ([(1, 1)] * 5, [(2, 2)] * 5, True),
        ([(1, 1)] * 5, [(1.1, 1.1)] * 5, False),  # exactly at the limit
        ([(1, 1)] * 5, [(2, 2)] * 4 + [(1, 1)], True),  # 4 of 5 agree
        ([(1, 1)] * 5, [(2, 2)] * 3 + [(1, 1)] * 2, False),  # one of two rounds is noise
        ([(1, 3)] * 5, [(3, 1)] * 5, False),  # drift inside a round cancels
        ([], [], False),
    ],
)
def test_verdict(old: list, new: list, bad: bool) -> None:
    assert bench.verdict(old, new, 1.1)[1] is bad


def test_no_cases_proves_nothing(tmp_path: Path) -> None:
    _bench(tmp_path, FAST, FAST)
    (tmp_path / "cases.json").write_text('{"cases": []}', encoding="utf-8")
    cmd = [sys.executable, str(SCRIPT), "--repo", str(tmp_path / "repo"), "--base", "old", "--head", "new"]
    proc = subprocess.run([*cmd, "--cases", str(tmp_path / "cases.json")], capture_output=True, text=True, check=False)
    assert proc.returncode == 2


def test_setup_prepares_both_sides(tmp_path: Path) -> None:
    text = "import made\n"
    assert _bench(tmp_path, text, text, setup="touch made.py").returncode == 0


def test_code_that_never_worked_is_nothing_to_compare(tmp_path: Path) -> None:
    proc = _bench(tmp_path, "raise SystemExit(3)\n", FAST)
    assert proc.returncode == 0 and "did not work on the old code (exit 3)" in proc.stdout


def test_each_round_pairs_both_runs_of_each_side(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The order is old, new, new, old. The first two runs only warm up."""
    runs = iter([0, 0, 1, 10, 20, 2])
    monkeypatch.setattr(bench, "measure", lambda *_a: bench.Sample(0, None, float(next(runs)), 1.0, 1))
    seen = []
    monkeypatch.setattr(bench, "verdict", lambda old, new, _limit: seen.append((old, new)) or (1.0, False))
    bench.run_case({"name": "n", "command": "c"}, tmp_path, tmp_path, 1, {})
    assert ([(1.0, 2.0)], [(10.0, 20.0)]) in seen


def test_an_unknown_commit_is_named(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="unknown commit nowhere"):
        bench.checkout(SCRIPT.parents[1], "nowhere", tmp_path / "x", [])


def test_a_setup_that_fails_stops_the_run(tmp_path: Path) -> None:
    proc = _bench(tmp_path, FAST, FAST, setup="false")
    assert proc.returncode != 0 and "x1." not in proc.stdout


def test_a_system_without_fork_is_told_so(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delattr(bench.os, "fork")
    assert bench.main(["--base", "HEAD"]) == 2
    assert "needs Linux or macOS" in capsys.readouterr().out


def test_waiting_longer_is_a_slowdown(tmp_path: Path) -> None:
    """It takes no more instructions, CPU time, or memory."""
    text = "import time\ntime.sleep({})\n"
    proc = _bench(tmp_path, text.format(0.02), text.format(0.4))
    assert proc.returncode == 1 and "wall_s" in proc.stdout and "REGRESSED" in proc.stdout


def test_a_case_with_new_files_is_not_run_on_the_old_side(tmp_path: Path) -> None:
    proc = _bench(tmp_path, None, FAST)
    assert "work: new, nothing to compare" in proc.stdout
