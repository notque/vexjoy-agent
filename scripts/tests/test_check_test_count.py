"""check-test-count.py fails a green run that ran nothing."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "check-test-count.py"
PASS, SKIP, FAIL, ERROR = (
    "<testcase name='a'/>",
    "<testcase name='b'><skipped/></testcase>",
    "<testcase name='c'><failure/></testcase>",
    "<testcase name='d'><error/></testcase>",
)


def _cli(tmp_path: Path, body: str | None, least: str = "2") -> subprocess.CompletedProcess[str]:
    report = tmp_path / "r.xml"
    if body is not None:
        report.write_text(body, encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(report), "--min", least], capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize(
    ("cases", "code"),
    [
        (PASS * 2, 0),
        (PASS * 3 + SKIP, 0),
        (PASS + SKIP * 5, 1),
        ("", 1),
        (PASS * 5 + FAIL, 1),
        (PASS * 5 + ERROR, 1),
    ],
)
def test_counts(tmp_path: Path, cases: str, code: int) -> None:
    assert _cli(tmp_path, f"<testsuites><testsuite>{cases}</testsuite></testsuites>").returncode == code


def test_skipped_tests_are_named(tmp_path: Path) -> None:
    assert "2 passed, 3 skipped, 1 failed" in _cli(tmp_path, f"<t>{PASS * 2}{SKIP * 3}{FAIL}</t>").stdout


def test_missing_or_broken_report_fails(tmp_path: Path) -> None:
    proc = _cli(tmp_path, None)
    assert proc.returncode == 1 and "no readable report" in proc.stderr
    assert _cli(tmp_path, "<testsuites>").returncode == 1


def test_a_minimum_of_zero_is_refused(tmp_path: Path) -> None:
    assert _cli(tmp_path, f"<t>{PASS}</t>", "0").returncode == 2
    assert _cli(tmp_path, f"<t>{PASS}</t>", "1").returncode == 0


def test_a_run_that_ran_nothing_exits_1(tmp_path: Path) -> None:
    proc = _cli(tmp_path, "<testsuites/>")
    assert proc.returncode == 1
    assert "0 passed" in proc.stdout
