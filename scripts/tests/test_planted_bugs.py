"""planted-bugs.py refuses changed code whose tests miss a planted bug."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

SCRIPT = Path(__file__).resolve().parents[1] / "planted-bugs.py"
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="sandboxes use symlinks")

OLD = "def big(n):\n    return n > 10\n"
CODE = OLD + "\n\ndef small(n):\n    return n < 3\n"
STRONG = """import sys
sys.path.insert(0, "scripts")
import size
def test_big():
    assert size.big(11)
def test_small():
    assert size.small(2) is True and size.small(3) is False
"""
WEAK = STRONG.replace("assert size.small(2) is True and size.small(3) is False", "size.small(2)")


class Repo:
    def __init__(self, root: Path) -> None:
        self.root = root / "repo"
        clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env = {
            **clean,
            **{f"GIT_{r}_{f}": "t@localhost" for r in ("AUTHOR", "COMMITTER") for f in ("NAME", "EMAIL")},
        }
        (self.root / "scripts" / "tests").mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.write("scripts/size.py", OLD)
        self.commit()

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-C", str(self.root), *args], env=self.env, check=True, capture_output=True)

    def write(self, path: str, text: str) -> None:
        (self.root / path).write_text(text, encoding="utf-8")

    def commit(self) -> None:
        self.git("add", "-A")
        self.git("commit", "-qm", "x")

    def __call__(self, *args: str) -> subprocess.CompletedProcess[str]:
        cmd = [sys.executable, str(SCRIPT), "--base", "main", "--repo", str(self.root), "--workers", "2", *args]
        return subprocess.run(cmd, env=self.env, capture_output=True, text=True, timeout=300, check=False)


def _module():
    sys.path.insert(0, str(SCRIPT.parent))
    from lib.script_loader import load_script_module

    return load_script_module(SCRIPT, "planted_bugs")


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    made = Repo(tmp_path)
    made.git("checkout", "-q", "-b", "work")
    return made


def test_strong_tests_pass(repo: Repo) -> None:
    repo.write("scripts/size.py", CODE)
    repo.write("scripts/tests/test_size.py", STRONG)
    repo.commit()
    proc = repo()
    assert proc.returncode == 0, proc.stdout
    assert "0 bugs planted" not in proc.stdout


def test_a_test_that_checks_nothing_is_refused_and_names_the_line(repo: Repo) -> None:
    repo.write("scripts/size.py", CODE)
    repo.write("scripts/tests/test_size.py", WEAK)
    proc = repo()
    assert proc.returncode == 1 and "scripts/size.py:6: tests miss this bug" in proc.stdout
    assert "scripts/size.py:2:" not in proc.stdout, "line 2 did not change"


def test_code_without_tests_is_refused(repo: Repo) -> None:
    repo.write("scripts/new.py", CODE)
    proc = repo()
    assert proc.returncode == 1 and "no test covers this file" in proc.stdout


def test_red_tests_are_refused(repo: Repo) -> None:
    repo.write("scripts/size.py", CODE)
    repo.write("scripts/tests/test_size.py", STRONG + "def test_red():\n    assert 0\n")
    proc = repo()
    assert proc.returncode == 1 and "do not pass without a planted bug" in proc.stdout


def test_exempt_line_needs_a_reason(repo: Repo) -> None:
    repo.write("scripts/tests/test_size.py", WEAK)
    repo.write("scripts/size.py", CODE.replace("n < 3", "n < 3  # planted-bug: ok - shown to nobody"))
    proc = repo()
    assert "exempt scripts/size.py:6" in proc.stderr and "size.py:6: tests miss" not in proc.stdout
    repo.write("scripts/size.py", CODE.replace("n < 3", "n < 3  # planted-bug: ok"))
    assert "size.py:6: tests miss" in repo().stdout


def test_no_code_change_passes(repo: Repo) -> None:
    repo.write("notes.md", "hello\n")
    repo.commit()
    proc = repo()
    assert proc.returncode == 0 and "0 files" in proc.stdout


def test_the_real_file_is_never_edited(repo: Repo) -> None:
    repo.write("scripts/size.py", CODE)
    repo.write("scripts/tests/test_size.py", STRONG)
    repo()
    assert (repo.root / "scripts/size.py").read_text(encoding="utf-8") == CODE


def test_unknown_base_is_an_error(repo: Repo) -> None:
    assert (
        repo("--base", "nowhere").returncode != 0
        and "planted-bugs: git merge-base failed" in repo("--base", "nope").stderr
    )


def test_how_much_text_is_shown_is_not_a_bug(repo: Repo) -> None:
    repo.write("scripts/size.py", OLD + "\n\ndef tail(text):\n    return text[-800:]\n")
    repo.write(
        "scripts/tests/test_size.py",
        STRONG.split("def test_small")[0] + "def test_tail():\n    assert size.tail('a')\n",
    )
    assert "-801" not in repo().stdout


def test_hook_with_a_named_test_elsewhere_is_found(repo: Repo) -> None:
    repo.write("scripts/tests/test_other.py", "# covers scripts/size.py\n" + STRONG)
    repo.write("scripts/size.py", CODE)
    assert "tests: scripts/tests/test_other.py" in repo("--list").stdout


def test_cap_limits_the_bugs_and_json_reports_them(repo: Repo) -> None:
    repo.write("scripts/size.py", CODE)
    repo.write("scripts/tests/test_size.py", STRONG)
    report = json.loads(repo("--cap", "1", "--json").stdout)
    assert report == {"files": 1, "planted": 1, "problems": []}


def test_defaults_and_limits_are_not_bugs_but_the_rest_of_the_line_is(repo: Repo) -> None:
    planted = _module()
    numbers, flags = planted.tuning(
        "add(default=40)\nadd(default=1)\nrun(timeout=60)\nx = t[-800:]\ny = t[2:]\n"
        "add(required=True)\nrun(check=True)\nadd(default=40, n=5)\n"
        "WAIT_SECONDS = 60\nWAIT = 60\ndef f(size=60, *, n=1): pass\ndef g(a, timeout=60): pass\nrun(text=False)\n"
    )
    assert numbers == {1, 3, 4, 9, 12} and flags == {6, 13}


def test_an_exit_code_of_zero_is_not_planted_as_none(tmp_path: Path) -> None:
    planted = _module()
    text = "def main():\n    return 0\n\n\ndef count():\n    return 0\n\n\nrun(text=True)\nrun(text=False)\n"
    (tmp_path / "x.py").write_text(text, encoding="utf-8")
    bugs, _ = planted.plan(tmp_path, "x.py", set(range(1, 11)), 99, 0)
    nones = [b.line for b in bugs if "`None`" in b.description]
    assert nones == [6] and not [b for b in bugs if b.line in {9, 10} and "` -> `" in b.description]


def test_which_files_are_code_and_which_tests_cover_a_hook(tmp_path: Path) -> None:
    planted = _module()
    assert planted.is_code("a/b.py") and not planted.is_code("a/test_b.py") and not planted.is_code("a/conftest.py")
    folder = tmp_path / "hooks" / "tests"
    folder.mkdir(parents=True)
    name, tests = next(iter(planted.TEST_OVERRIDES.items()))
    for file in (*tests, "test_plain.py"):
        (folder / file).write_text("", encoding="utf-8")
    assert planted.tests_for(tmp_path, f"hooks/{name}") == [f"hooks/tests/{t}" for t in tests]
    assert planted.tests_for(tmp_path, "hooks/plain.py") == ["hooks/tests/test_plain.py"]


def test_a_comment_above_exempts_a_long_line(repo: Repo) -> None:
    repo.write("scripts/tests/test_size.py", WEAK)
    repo.write("scripts/size.py", CODE.replace("    return n < 3", "    # planted-bug: ok - why\n    return n < 3"))
    proc = repo()
    assert "exempt scripts/size.py:7" in proc.stderr and "size.py:7: tests miss" not in proc.stdout


def test_a_new_file_is_checked_from_its_first_line(repo: Repo) -> None:
    repo.write("scripts/new.py", "LIMIT = 7\n")
    repo.write("scripts/tests/test_new.py", "def test_nothing():\n    assert 'new'\n")
    assert "scripts/new.py:1: tests miss" in repo().stdout


def test_one_changed_line_is_checked_alone(repo: Repo) -> None:
    repo.write("scripts/size.py", OLD.replace("10", "20"))
    repo.write("scripts/tests/test_size.py", STRONG.split("def test_big")[0] + "def test_big():\n    size.big(11)\n")
    out = repo().stdout
    assert "scripts/size.py:2: tests miss" in out and "size.py:1:" not in out


def test_a_comment_above_a_function_exempts_all_of_it(repo: Repo) -> None:
    repo.write("scripts/tests/test_size.py", WEAK)
    repo.write("scripts/size.py", CODE.replace("def small", "# planted-bug: ok - why\ndef small"))
    proc = repo()
    assert "exempt scripts/size.py:7" in proc.stderr and proc.returncode == 0


def test_a_cleanup_option_is_not_planted(repo: Repo) -> None:
    text = OLD + "\n\ndef small(n, add=dict):\n    add(required=True)\n    return n\n"
    repo.write("scripts/size.py", text)
    repo.write("scripts/tests/test_size.py", STRONG.split("def test_small")[0])
    assert "`True` -> `False`" not in repo().stdout


@pytest.mark.parametrize("setting", ["diff.noprefix", "diff.mnemonicPrefix", "core.quotePath"])
@pytest.mark.parametrize("name", ["size.py", "si ze.py", "siz\u00e9.py"])
def test_no_git_setting_or_file_name_hides_a_change(tmp_path: Path, setting: str, name: str) -> None:
    repo = Repo(tmp_path)
    repo.write(f"scripts/{name}", "# old\n" + OLD)
    repo.commit()
    repo.git("config", setting, "true")
    repo.git("checkout", "-qb", "work")
    repo.write(f"scripts/{name}", CODE)
    repo.commit()
    assert f"scripts/{name}" in repo("--list").stdout


def test_a_name_git_must_quote_is_refused_not_skipped(tmp_path: Path) -> None:
    repo = Repo(tmp_path)
    repo.git("checkout", "-qb", "work")
    repo.write('scripts/a"b.py', CODE)
    repo.commit()
    proc = repo("--list")
    assert proc.returncode != 0 and "rename it" in proc.stderr


def test_one_path_can_be_checked_alone(repo: Repo) -> None:
    repo.write("scripts/size.py", CODE)
    repo.write("scripts/other.py", CODE)
    out = repo("--list", "--path", "scripts/other.py").stdout
    assert "scripts/other.py" in out and "scripts/size.py" not in out


def test_a_boolean_that_is_the_answer_is_planted(repo: Repo) -> None:
    repo.write("scripts/size.py", OLD + "\n\ndef ready():\n    return True\n")
    repo.write(
        "scripts/tests/test_size.py", STRONG.split("def test_small")[0] + "def test_ready():\n    size.ready()\n"
    )
    assert "scripts/size.py:6: tests miss this bug: `True` -> `False`" in repo().stdout


def test_no_workers_means_one(repo: Repo) -> None:
    repo.write("scripts/size.py", CODE)
    repo.write("scripts/tests/test_size.py", STRONG)
    assert repo("--workers", "0", "--cap", "2").returncode == 0


def test_machines_share_the_bugs_and_miss_none(repo: Repo) -> None:
    repo.write("scripts/size.py", CODE)
    repo.write("scripts/tests/test_size.py", WEAK)
    repo.write("scripts/more.py", CODE)
    repo.write("scripts/tests/test_more.py", WEAK.replace("size", "more"))
    whole = json.loads(repo("--json").stdout)
    parts = [json.loads(repo("--json", "--shard", f"{k}/3").stdout) for k in (1, 2, 3)]
    assert whole["planted"] > 3
    assert sorted(p for part in parts for p in part["problems"]) == sorted(whole["problems"])
    counts = [part["planted"] for part in parts]
    assert sum(counts) == whole["planted"] and max(counts) - min(counts) <= 1


def test_a_part_with_no_bugs_passes_and_says_which_part_it_was(repo: Repo) -> None:
    repo.write("scripts/size.py", CODE)
    repo.write("scripts/tests/test_size.py", STRONG)
    proc = repo("--shard", "99/99")
    assert proc.returncode == 0
    assert "0 bugs planted, 0 problems (part 99 of 99)" in proc.stdout
    assert "part" not in repo("--cap", "1").stdout.splitlines()[-1]


@pytest.mark.parametrize("text", ["0/4", "5/4", "1", "1/0", "a/b", "1/4x"])
def test_a_part_that_does_not_exist_is_refused(repo: Repo, text: str) -> None:
    proc = repo("--shard", text)
    assert proc.returncode == 2
    assert "is not K/N" in proc.stderr


def test_ci_runs_every_part() -> None:
    jobs = yaml.safe_load((SCRIPT.parent.parent / ".github/workflows/test.yml").read_text(encoding="utf-8"))["jobs"]
    parts = jobs["planted-bugs-shard"]["strategy"]["matrix"]["shard"]
    command = jobs["planted-bugs-shard"]["steps"][-1]["run"]
    assert parts == list(range(1, len(parts) + 1))
    assert command.endswith("--shard ${{ matrix.shard }}/" + str(len(parts)))
    assert jobs["planted-bugs"]["needs"] == "planted-bugs-shard" and jobs["planted-bugs"]["if"] == "always()"
