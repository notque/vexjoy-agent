"""Tests for the scope claim ledger (hooks/lib/scope_claims_lib.py) and scripts/scope-claims.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "scope-claims.py"
sys.path.insert(0, str(REPO_ROOT / "hooks" / "lib"))

import scope_claims_lib as lib


def _git_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid",
        }
    )
    env.pop("VEXJOY_SCOPE_HOLDER", None)
    return env


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, env=_git_env(), check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "docs").mkdir()
    (root / "src" / "a.py").write_text("a\n")
    (root / "docs" / "b.md").write_text("b\n")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "init")
    return root


def _cli(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=cwd,
        env=_git_env(),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def _dead_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("./src/a.py", "src/a.py"), ("src//x/", "src/x/"), ("skills\\meta\\do", "skills/meta/do")],
)
def test_normalize_pattern_makes_repo_relative_forward_slash_paths(raw: str, expected: str) -> None:
    assert lib.normalize_pattern(raw) == expected


def test_normalize_pattern_converts_absolute_paths_inside_the_repo(tmp_path: Path) -> None:
    assert lib.normalize_pattern(str(tmp_path / "src" / "a.py"), tmp_path) == "src/a.py"


@pytest.mark.parametrize("raw", ["../x.py", "src/../../x", "", ".", "**", "/etc/passwd"])
def test_normalize_pattern_rejects_escapes_and_whole_repo_claims(raw: str, tmp_path: Path) -> None:
    with pytest.raises(lib.ClaimError):
        lib.normalize_pattern(raw, tmp_path / "repo")


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("src/a.py", "src/a.py", True),
        ("src", "src/deep/x.py", True),
        ("src/", "src/x.py", True),
        ("src", "srcx/x.py", False),
        ("src/*.py", "src/a.py", True),
        ("src/*.py", "src/sub/a.py", False),
        ("skills/**/SKILL.md", "skills/meta/do/SKILL.md", True),
        ("skills/**/SKILL.md", "skills/SKILL.md", True),
        ("skills/*/references", "skills/do/references/x.md", True),
        ("src/?.py", "src/ab.py", False),
    ],
)
def test_pattern_matches(pattern: str, path: str, expected: bool) -> None:
    assert lib.pattern_matches(pattern, path) is expected


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("src/a.py", "src/a.py", True),
        ("src", "src/a.py", True),
        ("src/a.py", "src/b.py", False),
        ("src/*.py", "src/a.py", True),
        ("src/*.py", "src/a.md", False),
        ("src", "src/*.py", True),
        ("src/*.py", "src/*.md", False),
        ("src/*.py", "src/**/*.py", True),
        ("docs/*.md", "src/*.md", False),
        ("skills/meta/do/", "skills/**/SKILL.md", True),
        ("src/sub", "src/*/x.py", True),
        ("src/sub/deep/x.py", "src/*", True),
        ("src/sub", "src/*/x/*.py", True),
        ("docs/sub", "src/*/x.py", False),
        ("skills/meta/do", "skills/*/SKILL.md", False),
    ],
)
def test_patterns_overlap_is_symmetric(a: str, b: str, expected: bool) -> None:
    assert lib.patterns_overlap(a, b) is expected
    assert lib.patterns_overlap(b, a) is expected


def test_parse_porcelain_z_keeps_both_sides_of_a_rename() -> None:
    raw = " M src/a.py\0R  new.py\0old.py\0?? docs/new file.md\0"
    assert lib.parse_porcelain_z(raw) == ["src/a.py", "new.py", "old.py", "docs/new file.md"]


# ---------------------------------------------------------------------------
# Ledger: collisions, TTL, PID liveness
# ---------------------------------------------------------------------------


def test_claim_collision_refuses_second_holder_and_writes_nothing(repo: Path) -> None:
    common = repo / ".git"
    first = lib.make_claim(common, repo, "w1", ["src/*.py"])
    assert first["ok"]
    second = lib.make_claim(common, repo, "w2", ["src/a.py"])
    assert not second["ok"]
    assert second["conflicts"][0]["holder"] == "w1"
    assert second["conflicts"][0]["overlaps"] == [{"pattern": "src/a.py", "claimed": "src/*.py"}]
    claims, _ = lib.list_claims(common)
    assert [c["holder"] for c in claims] == ["w1"]
    events = (lib.ledger_dir(common) / lib.EVENTS_NAME).read_text().splitlines()
    assert any(json.loads(line)["event"] == "claim-collision" for line in events)


def test_disjoint_globs_do_not_collide_and_same_holder_extends(repo: Path) -> None:
    common = repo / ".git"
    assert lib.make_claim(common, repo, "w1", ["src/*.py"])["ok"]
    assert lib.make_claim(common, repo, "w2", ["src/*.md"])["ok"]
    extended = lib.make_claim(common, repo, "w1", ["docs/"])
    assert extended["ok"]
    assert extended["claim"]["paths"] == ["docs/", "src/*.py"]
    claims, _ = lib.list_claims(common)
    assert sorted(c["holder"] for c in claims) == ["w1", "w2"]


def test_allow_overlap_records_the_shared_claim(repo: Path) -> None:
    common = repo / ".git"
    lib.make_claim(common, repo, "w1", ["src/"])
    result = lib.make_claim(common, repo, "w2", ["src/a.py"], allow_overlap=True)
    assert result["ok"] and result["conflicts"]


def test_ttl_expiry_prunes_the_claim_and_frees_its_paths(repo: Path) -> None:
    common = repo / ".git"
    lib.make_claim(common, repo, "w1", ["src/"], ttl_s=60, now=1000.0)
    live, pruned = lib.list_claims(common, now=1059.0)
    assert [c["holder"] for c in live] == ["w1"] and pruned == []
    live, pruned = lib.list_claims(common, now=1060.0)
    assert live == []
    assert pruned[0]["reason"] == "ttl-expired"
    assert lib.make_claim(common, repo, "w2", ["src/"], now=1061.0)["ok"]


def test_dead_pid_claim_is_pruned_before_a_new_claim(repo: Path) -> None:
    common = repo / ".git"
    lib.make_claim(common, repo, "gone", ["src/"], pid=_dead_pid())
    result = lib.make_claim(common, repo, "w2", ["src/a.py"])
    assert result["ok"]
    assert result["pruned"] == [{"claim_id": result["pruned"][0]["claim_id"], "holder": "gone", "reason": "pid-dead"}]


def test_live_pid_claim_survives_and_other_host_pid_is_not_probed(repo: Path) -> None:
    common = repo / ".git"
    lib.make_claim(common, repo, "alive", ["src/"], pid=os.getpid())
    lib.make_claim(common, repo, "remote", ["docs/"], pid=_dead_pid(), host="other-host")
    live, pruned = lib.list_claims(common)
    assert sorted(c["holder"] for c in live) == ["alive", "remote"] and pruned == []


def test_extending_without_pid_keeps_the_tracked_pid(repo: Path) -> None:
    common = repo / ".git"
    lib.make_claim(common, repo, "w1", ["src/"], pid=os.getpid())
    extended = lib.make_claim(common, repo, "w1", ["docs/"])
    assert extended["claim"]["pid"] == os.getpid()


def test_release_removes_only_the_named_holder(repo: Path) -> None:
    common = repo / ".git"
    lib.make_claim(common, repo, "w1", ["src/"])
    lib.make_claim(common, repo, "w2", ["docs/"])
    assert len(lib.release_claims(common, holder="w1", worktree=repo)) == 1
    claims, _ = lib.list_claims(common)
    assert [c["holder"] for c in claims] == ["w2"]


def test_concurrent_claims_on_one_path_admit_exactly_one_holder(repo: Path) -> None:
    def claim(i: int) -> int:
        return _cli(repo, "claim", "--holder", f"w{i}", "src/a.py").returncode

    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(claim, range(6)))
    assert sorted(codes) == [0, 1, 1, 1, 1, 1]


# ---------------------------------------------------------------------------
# CLI and worktree visibility
# ---------------------------------------------------------------------------


def test_claim_without_pid_survives_the_claiming_process(repo: Path) -> None:
    assert _cli(repo, "claim", "--holder", "w1", "src/").returncode == 0
    listed = json.loads(_cli(repo, "list", "--json").stdout)
    assert [c["holder"] for c in listed["claims"]] == ["w1"]
    assert listed["claims"][0]["pid"] is None


def test_claims_are_visible_and_collide_across_worktrees(repo: Path, tmp_path: Path) -> None:
    other = tmp_path / "wt2"
    _git(repo, "worktree", "add", "-q", str(other), "-b", "feature/two")
    made = _cli(repo, "claim", "--holder", "w1", "--json", "src/*.py")
    assert made.returncode == 0, made.stderr
    listed = json.loads(_cli(other, "list", "--json").stdout)
    assert [c["holder"] for c in listed["claims"]] == ["w1"]
    assert listed["claims"][0]["worktree"] == str(repo.resolve())
    refused = _cli(other, "claim", "--holder", "w2", "src/a.py")
    assert refused.returncode == 1
    assert "collision: holder=w1" in refused.stderr
    checked = _cli(other, "check", "--holder", "w2", "src/a.py")
    assert checked.returncode == 1 and "claimed: src/a.py by holder=w1" in checked.stdout
    assert lib.find_git_layout(other)[1] == (repo / ".git").resolve()


def test_holder_defaults_to_the_branch_name(repo: Path) -> None:
    result = _cli(repo, "claim", "--json", "src/")
    assert json.loads(result.stdout)["claim"]["holder"] == "main"


def test_cli_reports_bad_patterns_as_input_errors(repo: Path) -> None:
    result = _cli(repo, "claim", "--holder", "w1", "../outside.py")
    assert result.returncode == 2
    assert "may not contain '..'" in result.stderr


def test_cli_outside_a_repository_is_an_input_error(tmp_path: Path) -> None:
    result = _cli(tmp_path, "list")
    assert result.returncode == 2 and "not inside a git checkout" in result.stderr


def test_reconcile_flags_inline_python_mutation_outside_the_claim(repo: Path) -> None:
    (repo / "docs" / "dirty-before.md").write_text("pre-existing\n")
    assert _cli(repo, "claim", "--holder", "w1", "src/").returncode == 0
    subprocess.run(
        [
            sys.executable,
            "-c",
            "from pathlib import Path\n"
            "for p in ('src/a.py', 'docs/b.md'):\n"
            "    Path(p).write_text(Path(p).read_text().replace('a', 'A').replace('b', 'B'))\n",
        ],
        cwd=repo,
        check=True,
    )
    advisory = _cli(repo, "reconcile", "--json")
    assert advisory.returncode == 0
    payload = json.loads(advisory.stdout)
    assert payload["out_of_scope"] == ["docs/b.md"]
    strict = _cli(repo, "reconcile", "--strict")
    assert strict.returncode == 1 and "out-of-scope: docs/b.md" in strict.stdout
