"""Contract tests for repository-wide pytest collection settings."""

import json
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]

# Full-repo mirrors. Their test_*.py copies share basenames with the real
# tests, so collecting one aborts the whole run with import errors.
MIRROR_DIRS = [".claude", ".codex"]


def test_local_tmp_tree_is_not_collected(pytestconfig):
    assert "tmp" in pytestconfig.getini("norecursedirs"), (
        "tmp/ holds local scratch projects, so collecting it makes the suite depend on untracked artifacts"
    )


@pytest.mark.parametrize("mirror", MIRROR_DIRS)
def test_repo_mirror_dir_is_not_collected(pytestconfig, mirror):
    assert mirror in pytestconfig.getini("norecursedirs"), (
        f"{mirror}/ mirrors the whole repo, so collecting it aborts the run with duplicate-basename errors"
    )


def test_install_e2e_and_performance_tests_are_deselected_by_default(pytestconfig):
    """The default run must skip the install.sh e2e files and the benchmarks."""
    addopts = " ".join(pytestconfig.getini("addopts"))
    assert "not (slow and integration)" in addopts, "the install.sh e2e files must stay out of the default run"
    assert "not performance" in addopts, "the timing benchmarks must stay out of the default run"


def _workflow() -> str:
    return (_REPO_ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")


def test_ci_fast_tier_runs_default_markers_in_parallel():
    """PR CI runs the default filter under xdist."""
    assert "- run: python -m pytest --tb=short -q -n auto --dist loadfile --junitxml=results.xml\n" in _workflow(), (
        "the fast CI tier must run the default marker set with xdist"
    )


def test_ci_full_tier_runs_everything_the_default_filter_drops():
    """A non-PR CI job must run every marker, so nothing the default filter drops goes unrun."""
    workflow = _workflow()
    assert "test-full:" in workflow and "if: github.event_name != 'pull_request'" in workflow
    assert '-m "not performance" -n auto --dist loadfile' in workflow, (
        "the full tier lost the slow+integration tests (they only run where the default filter is cleared)"
    )
    assert "- run: python -m pytest --tb=short -q -m performance -n 0\n" in workflow, (
        "the full tier lost the timing benchmarks"
    )
    assert "schedule:" in workflow, "the full tier must also run nightly"


def test_default_run_is_parallel_by_file(pytestconfig):
    """The default run uses four xdist workers with per-file distribution.

    Four, not auto: auto starts one worker per core, which swamps a shared
    machine. CI passes its own -n, which overrides this default.
    """
    addopts = pytestconfig.getini("addopts")
    assert addopts[addopts.index("-n") + 1] == "4"
    assert addopts[addopts.index("--dist") + 1] == "loadfile"


def test_ci_pytest_runs_pass_their_own_worker_count():
    """The repo default is for local runs; every CI pytest step names its -n."""
    runs = [line.strip() for line in _workflow().splitlines() if "python -m pytest" in line]
    assert runs
    assert all(" -n " in run for run in runs), runs


def test_shard_assignment_covers_every_file_once_and_balances() -> None:
    """PYTEST_SHARD splits must partition the files: none lost, none run twice."""
    import json

    import conftest

    weights = json.loads(conftest._DURATIONS_FILE.read_text())
    files = sorted(weights) + ["tests/test_unmeasured_new_file.py"]
    for total in (1, 2, 4, 8):
        assignment = conftest._shard_assignment(files, total)
        assert sorted(assignment) == files
        assert set(assignment.values()) <= set(range(total))
        loads = [0.0] * total
        for f, shard in assignment.items():
            loads[shard] += float(weights.get(f, 0.0))
        if total > 1:
            assert max(loads) - min(loads) <= max(weights.values()), loads
    assert conftest._shard_assignment(files, 4) == conftest._shard_assignment(list(reversed(files)), 4)


def test_only_the_slow_independent_files_spread_over_the_workers(pytestconfig):
    """One slow file on one worker sets how long the whole run takes."""
    pytest.importorskip("xdist")
    import conftest

    class Config:
        def getoption(self, name: str) -> str:
            return {"dist": "loadfile", "maxschedchunk": None}.get(name, "")

        def getvalue(self, name: str) -> list[str]:
            return ["popen"]

    scheduler = conftest.pytest_xdist_make_scheduler(Config(), None)
    for path in sorted(conftest._SPREAD_FILES):
        assert (_REPO_ROOT / path).is_file(), f"{path} is gone: remove it from _SPREAD_FILES"
        assert scheduler._split_scope(f"{path}::test_a[1]") != scheduler._split_scope(f"{path}::test_a[2]")
    assert scheduler._split_scope("tests/test_x.py::a") == scheduler._split_scope("tests/test_x.py::b")


def test_most_test_files_have_a_recorded_time():
    """The CI split guesses for a file with no time, and too many guesses leave one group far slower than the rest."""
    known = json.loads((_REPO_ROOT / ".github" / "test-durations.json").read_text(encoding="utf-8"))
    files = [
        p.relative_to(_REPO_ROOT).as_posix()
        for d in ("hooks/tests", "scripts/tests", "tests")
        for p in (_REPO_ROOT / d).glob("test_*.py")
    ]
    missing = sorted(set(files) - set(known))
    assert len(missing) <= len(files) // 10, f"time these with --junitxml and add them: {missing}"
