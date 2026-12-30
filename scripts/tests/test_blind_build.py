"""blind-build.py ships only work that a hidden check and two reviews could not break."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.script_loader import load_script_module

SCRIPT = Path(__file__).resolve().parents[1] / "blind-build.py"
ACCEPT = """import subprocess, sys
out = subprocess.run([sys.executable, sys.argv[1] + "/add.py", "2", "3"], capture_output=True, text=True).stdout
sys.exit(0 if out.strip() == "5" else 1)
"""
GOOD = "import sys\nprint(int(sys.argv[1]) + int(sys.argv[2]))\n"
LONGER = "import sys\n\na = int(sys.argv[1])\nb = int(sys.argv[2])\nprint(a + b)\n"
FAKE = "print(5)\n"
REPRO = """import subprocess, sys
out = subprocess.run([sys.executable, sys.argv[1] + "/add.py", "4", "4"], capture_output=True, text=True).stdout
sys.exit(0 if out.strip() == "8" else 42)
"""


class Bench:
    def __init__(self, tmp: Path) -> None:
        self.tmp, self.repo = tmp, tmp / "proj"
        ids = {f"GIT_{r}_{f}": "t@localhost" for r in ("AUTHOR", "COMMITTER") for f in ("NAME", "EMAIL")}
        clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env = {**clean, **ids, "VEXJOY_BUILD_DIR": str(tmp / "builds")}
        self.repo.mkdir()
        self.git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "test_old.py").write_text(
            "def test_a():\n    assert 1\n\ndef test_b():\n    assert 2\n", encoding="utf-8"
        )
        self.commit(self.repo)
        for name, text in {"brief.md": "1. add.py prints the sum", "accept.py": ACCEPT, "repro.py": REPRO}.items():
            (tmp / name).write_text(text, encoding="utf-8")

    def git(self, root: Path, *args: str) -> str:
        cmd = ["git", "-C", str(root), *args]
        return subprocess.run(cmd, env=self.env, capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, root: Path, message: str = "secret-author-note") -> None:
        self.git(root, "add", "-A")
        self.git(root, "commit", "-qm", message)

    def __call__(self, command: str, *args: str) -> subprocess.CompletedProcess[str]:
        cmd = [sys.executable, str(SCRIPT), command, "--key", "k", "--repo", str(self.repo), *args]
        return subprocess.run(cmd, env=self.env, capture_output=True, text=True, timeout=120, check=False)

    def start(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self("start", "--brief", str(self.tmp / "brief.md"), "--accept", str(self.tmp / "accept.py"), *args)

    @property
    def state(self) -> dict:
        newest = max((self.tmp / "builds").glob("k-*/state.json"))
        return json.loads(newest.read_text(encoding="utf-8"))

    def build(self, one: str | None, two: str | None) -> None:
        for name, text in (("one", one), ("two", two)):
            if text is not None:
                root = Path(self.state["candidates"][name]["repo"])
                (root / "add.py").write_text(text, encoding="utf-8")
                self.commit(root)

    def review(self) -> None:
        for number in ("1", "2"):
            assert self("passed", "--reviewer", number, "--model", "m", "--ran", "add 2 3").returncode == 0

    def block(self, name: str, repro: str = "repro.py") -> subprocess.CompletedProcess[str]:
        label = self.state["candidates"][name]["label"]
        claim = ("--claim", "wrong sum", "--requirement", "1", "--repro", str(self.tmp / repro))
        return self("block", "--reviewer", "1", "--label", label, *claim)


@pytest.fixture
def bench(tmp_path: Path) -> Bench:
    return Bench(tmp_path)


def test_a_check_that_already_passes_is_refused(bench: Bench) -> None:
    (bench.tmp / "accept.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    proc = bench.start()
    assert proc.returncode == 1 and "REFUSED" in proc.stdout
    assert bench("verify").returncode == 1


def test_a_check_that_hangs_or_cannot_run_is_refused(bench: Bench) -> None:
    (bench.tmp / "accept.py").write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    proc = bench.start("--timeout", "1")
    assert proc.returncode == 1 and "did not run (exit 124)" in proc.stdout
    (bench.tmp / "accept.py").write_text("raise SystemExit(127)\n", encoding="utf-8")
    assert bench.start().returncode == 1


def test_start_says_what_to_do_next(bench: Bench) -> None:
    blind = bench.start().stdout
    assert "BUILDER two" in blind and "one fresh agent" in blind and "Never tell a builder" in blind
    review = bench.start("--mode", "review").stdout
    assert "BUILDER" not in review and "Do the work in the repo" in review


def test_steps_out_of_order_are_refused(bench: Bench) -> None:
    assert bench("collect").returncode == 2, "nothing started"
    bench.start()
    assert bench("passed", "--reviewer", "1", "--model", "m", "--ran", "x").returncode == 2, "no round is open"
    bench.build(GOOD, LONGER)
    bench("collect")
    assert bench("collect").returncode == 2, "the round has no reviews"
    assert bench("passed", "--reviewer", "1", "--model", "m", "--ran", "none").returncode == 2, (
        "a real review ran something"
    )
    bench.review()
    bench("verdict")
    assert bench("collect").returncode == 2, "the run is over"


def test_the_user_can_set_aside_a_real_bug_with_a_reason(bench: Bench) -> None:
    bench.start()
    bench.build(LONGER, FAKE)
    bench("collect")
    bench.block("two")
    assert bench("drop", "--id", "7", "--why", "x").returncode == 2
    assert bench("drop", "--id", "1", "--why", "not in the brief").returncode == 0
    bench.review()
    bench("verdict")
    assert bench.state["winner"] == "two"
    assert "not in the brief" in next((bench.tmp / "builds").glob("k-*/report.md")).read_text(encoding="utf-8")


def test_clones_are_private_and_clean_removes_them(bench: Bench) -> None:
    bench.start()
    bench.build(GOOD, LONGER)
    bench("collect")
    folders = [p for p in (bench.tmp / "builds").iterdir() if p.is_dir()]
    if sys.platform != "win32":
        assert all(p.stat().st_mode & 0o077 == 0 for p in folders)
    bench.review()
    bench("verdict")
    bench("clean")
    assert not list((bench.tmp / "builds").glob("r-*")) and len(list((bench.tmp / "builds").glob("w-*"))) == 1
    assert bench("verify").returncode == 0, "the gate still works after clean"


def test_required_options(bench: Bench) -> None:
    bench.start()
    bench.build(GOOD, LONGER)
    bench("collect")
    assert bench("drop", "--why", "x").returncode == 2
    assert bench("passed", "--model", "m", "--ran", "x").returncode == 2


def test_smaller_passing_version_ships_and_the_gate_opens_only_then(bench: Bench) -> None:
    assert bench.start().returncode == 0
    assert bench("verify").returncode == 1
    bench.build(LONGER, GOOD)
    assert bench("collect").returncode == 0
    assert bench("verdict").returncode == 2, "a verdict needs both reviews"
    bench.review()
    assert bench("verdict").returncode == 0
    assert bench.state["winner"] == "two"
    assert (bench.repo / "add.py").read_text(encoding="utf-8") == GOOD
    assert bench("verify").returncode == 0
    (bench.repo / "add.py").write_text("print(1)\n", encoding="utf-8")
    assert bench("verify").returncode == 1


def test_a_builder_that_did_nothing_is_not_built(bench: Bench) -> None:
    bench.start()
    bench.build(GOOD, None)
    proc = bench("collect")
    assert "builder two: 0 files, 0 lines, FAIL" in proc.stdout and "NOT BUILT" in proc.stdout


def test_a_reproduced_bug_stops_a_hard_coded_answer(bench: Bench) -> None:
    bench.start()
    bench.build(LONGER, FAKE)
    bench("collect")
    assert bench.block("two").returncode == 0
    bench.review()
    assert bench("verdict").returncode == 0
    assert bench.state["winner"] == "one"
    report = next((bench.tmp / "builds").glob("k-*/report.md")).read_text(encoding="utf-8")
    assert "wrong sum" in report and "bug 1" in report


def test_a_claim_that_does_not_reproduce_is_dropped(bench: Bench) -> None:
    bench.start()
    bench.build(LONGER, GOOD)
    bench("collect")
    assert bench.block("two").returncode == 1
    (bench.tmp / "crash.py").write_text("raise ValueError\n", encoding="utf-8")
    assert bench.block("two", "crash.py").returncode == 1, "a broken script is not a bug"
    bench.review()
    bench("verdict")
    assert bench.state["winner"] == "two"


def test_a_fixed_bug_reopens_the_version_and_an_unfixed_one_ends_with_nothing(bench: Bench) -> None:
    bench.start()
    bench.build(FAKE, FAKE)
    bench("collect")
    bench.block("one")
    bench.block("two")
    bench.review()
    assert bench("verdict").returncode == 2, "a round is left"
    bench.build(GOOD, None)
    assert bench("collect").returncode == 0
    bench.review()
    assert bench("verdict").returncode == 0
    assert bench.state["winner"] == "one"
    assert [b["status"] for b in bench.state["blocks"]] == ["fixed", "open"]


def test_nothing_ships_when_nothing_passes(bench: Bench) -> None:
    bench.start()
    bench.build("print(9)\n", None)
    for _ in range(2):
        assert bench("collect").returncode == 1
    assert bench("verdict", "--give-up").returncode == 1
    assert not (bench.repo / "add.py").exists()
    assert bench("verify").returncode == 1


def test_a_weakened_test_fails_the_version(bench: Bench) -> None:
    bench.start()
    bench.build(GOOD, LONGER)
    root = Path(bench.state["candidates"]["one"]["repo"])
    (root / "test_old.py").write_text("def test_a():\n    assert 1\n", encoding="utf-8")
    assert "weakened test: test_old.py" in bench("collect").stdout
    bench.start("--test-edits", "test_old.py")
    bench.build(GOOD, LONGER)
    root = Path(bench.state["candidates"]["one"]["repo"])
    (root / "test_old.py").write_text("def test_a():\n    assert 1\n", encoding="utf-8")
    assert "weakened test:" not in bench("collect").stdout, "the task asked for this edit"


def test_review_copies_carry_no_trace_of_the_builder(bench: Bench) -> None:
    bench.start()
    bench.build(GOOD, LONGER)
    bench("collect")
    for cand in bench.state["candidates"].values():
        log = bench.git(Path(cand["review"]), "log", "--all", "--format=%an %ae %s %cd")
        assert "secret-author-note" not in log and log.count("snapshot") == 2
        assert not bench.git(Path(cand["review"]), "remote")
        assert "one" not in cand["review"].rsplit("/", 2)[1] and "work" not in bench.git(Path(cand["review"]), "branch")
    prompts = next((bench.tmp / "builds").glob("k-*")).glob("reviewer-*.txt")
    assert all("accept" not in p.read_text(encoding="utf-8") for p in prompts)


def test_builder_prompts_hide_the_check_and_the_rival(bench: Bench) -> None:
    bench.start()
    run = next((bench.tmp / "builds").glob("k-*"))
    one, two = ((run / f"builder-{n}.txt").read_text(encoding="utf-8") for n in ("one", "two"))
    assert "accept" not in one + two
    assert bench.state["candidates"]["two"]["repo"] not in one


def test_the_user_tree_is_untouched_until_the_verdict(bench: Bench) -> None:
    (bench.repo / "mine.txt").write_text("draft", encoding="utf-8")
    before = bench.git(bench.repo, "status", "--porcelain"), bench.git(bench.repo, "branch", "-a")
    bench.start()
    bench.build(GOOD, LONGER)
    bench("collect")
    assert (bench.git(bench.repo, "status", "--porcelain"), bench.git(bench.repo, "branch", "-a")) == before


def test_review_mode_checks_work_done_in_the_repo(bench: Bench) -> None:
    assert bench.start("--mode", "review").returncode == 0
    assert "NOT BUILT" in bench("collect").stdout
    (bench.repo / "add.py").write_text(GOOD, encoding="utf-8")
    assert bench("collect").returncode == 0
    bench.review()
    assert bench("verdict").returncode == 0
    assert bench("verify").returncode == 0


def test_review_mode_can_judge_work_that_is_already_there(bench: Bench) -> None:
    (bench.repo / "add.py").write_text(GOOD, encoding="utf-8")
    assert bench.start("--since", "HEAD").returncode == 2, "blind builders need a clean start"
    assert bench.start("--mode", "review", "--since", "HEAD").returncode == 0
    collected = bench("collect")
    assert collected.returncode == 0 and "1 files" in collected.stdout
    bench.review()
    done = bench("verdict")
    assert done.returncode == 0 and "work tree, not committed" not in done.stdout
    assert bench("verify").returncode == 0


def test_two_reviewers_get_the_versions_in_opposite_order(bench: Bench) -> None:
    bench.start()
    bench.build(GOOD, LONGER)
    bench("collect")
    run = Path(bench.state["dir"])
    prompts = sorted(run.glob("reviewer-*-round-1.txt"))
    texts = [p.read_text(encoding="utf-8") for p in prompts]
    assert [p.name[:10] for p in prompts] == ["reviewer-1", "reviewer-2"]
    assert all("two versions" in t for t in texts)
    assert (texts[0].index("Version X") < texts[0].index("Version Y")) and (
        texts[1].index("Version Y") < texts[1].index("Version X")
    )


def test_one_live_version_is_reviewed_alone(bench: Bench) -> None:
    bench.start()
    bench.build(GOOD, "print(9)\n")
    bench("collect")
    text = next(Path(bench.state["dir"]).glob("reviewer-1-round-1.txt")).read_text(encoding="utf-8")
    assert "one version" in text and "Assume it may" in text


def test_each_step_says_what_comes_next(bench: Bench) -> None:
    bench.start()
    bench.build("print(9)\n", None)
    assert "nothing to review yet" in bench("collect").stdout
    bench.build(GOOD, GOOD)
    assert "Give each file above" in bench("collect").stdout
    assert "Waiting" in bench("passed", "--reviewer", "1", "--model", "m", "--ran", "all").stdout
    assert "Every version passes" in bench("passed", "--reviewer", "2", "--model", "m", "--ran", "all").stdout
    assert "work tree, not committed" in bench("verdict").stdout


@pytest.mark.parametrize(("second", "warned"), [("M ", True), ("n", False)])
def test_the_report_says_when_every_review_ran_on_one_model(bench: Bench, second: str, warned: bool) -> None:
    bench.start()
    bench.build(GOOD, GOOD)
    out = bench("collect").stdout
    assert "different model" in out and "Never start another harness" in out
    for number, model in (("1", "m"), ("2", second)):
        assert bench("passed", "--reviewer", number, "--model", model, "--ran", "all").returncode == 0
    assert ("Every review ran on m, so" in bench("verdict").stdout) is warned


def test_an_edit_after_the_review_is_named(bench: Bench) -> None:
    bench.start()
    bench.build(GOOD, LONGER)
    bench("collect")
    bench.review()
    bench("verdict")
    assert "Changed after review" not in bench("verify").stdout
    with (bench.repo / "add.py").open("a", encoding="utf-8") as handle:
        handle.write("# touched\n")
    proc = bench("verify")
    assert proc.returncode == 0 and "Changed after review, so tell the user: add.py" in proc.stdout


def test_the_log_keeps_every_claim(bench: Bench) -> None:
    bench.start()
    bench.build(FAKE, GOOD)
    bench("collect")
    bench.block("one")
    lines = (Path(bench.state["dir"]) / "events.jsonl").read_text(encoding="utf-8").splitlines()
    last = json.loads(lines[-1])
    assert last["event"] == "block" and last["reproduced"] is True and last["id"] == 1


def test_a_setup_that_fails_is_named(bench: Bench) -> None:
    proc = bench.start("--setup", "echo no such package; exit 3")
    assert proc.returncode == 2 and "setup failed (exit 3)" in proc.stderr and "no such package" in proc.stderr


def test_a_key_does_not_answer_for_a_longer_one(bench: Bench) -> None:
    """`verify --key k` once passed on the shipped run of `k-login`."""
    assert bench.start("--key", "k-login", "--mode", "review").returncode == 0
    proc = bench("verify")
    assert proc.returncode == 1 and "no build run was started" in proc.stdout


def test_two_bugs_reported_at_once_are_both_kept(bench: Bench) -> None:
    bench.start()
    bench.build(FAKE, GOOD)
    bench("collect")
    (bench.tmp / "slow.py").write_text("import time\ntime.sleep(1)\n" + REPRO, encoding="utf-8")
    with ThreadPoolExecutor(4) as pool:
        done = list(pool.map(lambda _: bench.block("one", "slow.py").returncode, range(4)))
    assert done == [0] * 4
    assert [b["id"] for b in bench.state["blocks"]] == [1, 2, 3, 4]
    assert len({b["repro"] for b in bench.state["blocks"]}) == 4


def test_a_fixed_bug_that_comes_back_blocks_again(bench: Bench) -> None:
    bench.start()
    bench.build(FAKE, None)
    (bench.tmp / "accept.py").write_text("import sys\n", encoding="utf-8")
    bench("collect")
    bench.block("one")
    bench.review()
    bench.build(GOOD, None)
    bench("collect")
    assert bench.state["blocks"][0]["status"] == "fixed"
    bench.review()
    bench.build(FAKE, None)
    assert "bug 1 still shows" in bench("collect").stdout
    assert bench.state["blocks"][0]["status"] == "open"
    assert bench("verdict").returncode == 1


def test_a_bug_on_a_version_that_changed_meanwhile_is_refused(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    tool = load_script_module(SCRIPT, "blind_build")
    monkeypatch.setenv("VEXJOY_BUILD_DIR", bench.env["VEXJOY_BUILD_DIR"])
    bench.start()
    bench.build(FAKE, None)
    bench("collect")

    def shows(*_args: object) -> tuple[bool, str]:
        path = next((bench.tmp / "builds").glob("k-*/state.json"))
        state = json.loads(path.read_text(encoding="utf-8"))
        state["candidates"]["one"]["review"] = "/elsewhere"
        path.write_text(json.dumps(state), encoding="utf-8")
        return True, ""

    monkeypatch.setattr(tool, "_shows_bug", shows)
    label = bench.state["candidates"]["one"]["label"]
    words = ["block", "--key", "k", "--repo", str(bench.repo), "--label", label, "--reviewer", "1"]
    assert tool.main([*words, "--claim", "c", "--requirement", "1", "--repro", str(bench.tmp / "repro.py")]) == 2
    assert bench.state["blocks"] == [] and not list((bench.tmp / "builds").glob("k-*/trial-*"))


def test_files_no_reviewer_saw_are_named(bench: Bench) -> None:
    bench.start("--mode", "review")
    (bench.repo / "add.py").write_text(GOOD, encoding="utf-8")
    bench("collect")
    bench.review()
    bench("verdict")
    for number in range(21):
        (bench.repo / f"late{number:02}.py").write_text("x = 1\n", encoding="utf-8")
    (bench.repo / "test_old.py").write_text("", encoding="utf-8")
    out = bench("verify").stdout
    assert "late00.py" in out and "late19.py" in out and "late20.py" not in out and "and 2 more" in out


@pytest.mark.parametrize("setting", ["diff.noprefix", "diff.mnemonicPrefix"])
def test_the_users_diff_settings_do_not_stop_the_winner(bench: Bench, setting: str) -> None:
    bench.git(bench.repo, "config", setting, "true")
    bench.env |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": setting, "GIT_CONFIG_VALUE_0": "true"}
    bench.start()
    bench.build(GOOD, None)
    bench("collect")
    bench.review()
    assert bench("verdict").returncode == 0
    assert (bench.repo / "add.py").read_text(encoding="utf-8") == GOOD


def test_a_file_the_user_already_had_is_not_the_work(bench: Bench) -> None:
    (bench.repo / "mine.txt").write_text("notes", encoding="utf-8")
    bench.start("--mode", "review")
    assert "NOT BUILT" in bench("collect").stdout


def test_the_report_says_why_a_claim_was_dropped_and_only_then(bench: Bench) -> None:
    bench.start()
    bench.build(FAKE, GOOD)
    bench("collect")
    assert bench.block("one").returncode == 0 and bench.block("two").returncode == 1
    assert [b["why"].startswith("did not reproduce") for b in bench.state["blocks"]] == [False, True]


def test_failed_rounds_do_not_count_and_an_unseen_version_never_ships(bench: Bench) -> None:
    bench.start()
    bench.build("print('no')\n", None)
    for _ in range(3):
        assert bench("collect").returncode == 1
        assert bench("passed", "--reviewer", "1", "--model", "m", "--ran", "x").returncode == 2, "nothing to review"
    assert bench.state["round"] == 0
    bench.build(GOOD, None)
    assert "REVIEWER 1" in bench("collect").stdout


def test_a_version_that_first_passes_after_the_last_review_does_not_win(bench: Bench) -> None:
    bench.start()
    bench.build(GOOD + "# a longer version\n" * 9, "print('no')\n")
    for _ in range(2):
        bench("collect")
        bench.review()
    bench.build(None, GOOD)
    bench("collect")
    out = bench("verdict").stdout
    assert "shipped builder one" in out and out.count("no reviewer saw it") == 1


def test_giving_up_works_when_nothing_ever_passed(bench: Bench) -> None:
    bench.start()
    bench("collect")
    assert bench("verdict").returncode == 2
    proc = bench("verdict", "--give-up")
    assert proc.returncode == 1 and "NOTHING SHIPPED" in proc.stdout


def test_no_third_review_round(bench: Bench) -> None:
    bench.start()
    bench.build(GOOD, GOOD)
    for _ in range(2):
        bench("collect")
        bench.review()
    assert "Both review rounds are used" in bench("collect").stdout
    assert bench("collect").returncode == 2


def test_a_finished_draft_is_work(bench: Bench) -> None:
    (bench.repo / "add.py").write_text("raise NotImplementedError\n", encoding="utf-8")
    bench.start("--mode", "review")
    (bench.repo / "add.py").write_text(GOOD, encoding="utf-8")
    assert "PASS" in bench("collect").stdout


def test_a_bug_set_aside_after_the_last_check_no_longer_blocks(bench: Bench) -> None:
    bench.start()
    bench.build(FAKE, None)
    for blocked in (False, True):
        bench("collect")
        if blocked:
            assert bench.block("one").returncode == 0
        bench.review()
    assert "bug 1 still shows" in bench("collect").stdout
    assert bench("drop", "--id", "1", "--why", "the repro is wrong").returncode == 0
    assert "shipped builder one" in bench("verdict").stdout


def test_the_log_shows_the_price_and_the_later_fixes(bench: Bench) -> None:
    def log() -> str:
        cmd = [sys.executable, str(SCRIPT), "log", "--repo", str(bench.repo)]
        proc = subprocess.run(cmd, env=bench.env, capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stderr
        return proc.stdout.splitlines()[-1]

    bench.start()
    assert "| k |" not in log(), "not shipped yet"
    bench.build(FAKE, None)
    bench("collect")
    bench.block("one")
    bench.review()
    bench.build(GOOD, None)
    bench("collect")
    bench.review()
    assert "Record each builder" in bench("verdict").stdout
    assert log().endswith("| not recorded | 1 | 0 |")
    assert bench("tokens", "--who", "builder-one", "--count", "0").returncode == 2
    bench("tokens", "--who", "builder-one", "--count", "1000")
    assert "builder-one: 1,500 tokens" in bench("tokens", "--who", "builder-one", "--count", "500").stdout
    for count in ("1", "199"):
        assert bench("tokens", "--who", "reviewer-1", "--count", count).returncode == 0
    bench.commit(bench.repo, "fixed the sum by building it")
    assert log().endswith("| 1,700 | 1 | 0 |"), "the build's own commit is no later fix"
    for name, subject in (
        ("add.py", "fixed the sum"),
        ("add.py", "added a comment"),
        ("other.py", "fixed something else"),
    ):
        with (bench.repo / name).open("a", encoding="utf-8") as handle:
            handle.write("# more\n")
        bench.commit(bench.repo, subject)
    assert log().endswith("| 1,700 | 1 | 1 |")


def test_clean_leaves_only_the_run_and_what_verify_reads(bench: Bench) -> None:
    bench.start()
    bench.build(GOOD, LONGER)
    for _ in range(2):
        bench("collect")
        bench.review()
    bench("verdict")
    assert bench("clean").returncode == 0
    left = {p.name.split("-")[0] for p in (bench.tmp / "builds").iterdir()}
    assert left == {"k", "w"} and len(list((bench.tmp / "builds").glob("w-*"))) == 1
    assert bench("verify").returncode == 0


def test_the_log_counts_what_beat_the_loser_and_outlives_the_worktree(bench: Bench) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(main), *args], env=bench.env, check=True, capture_output=True)

    main, bench.repo = bench.repo, bench.tmp / "elsewhere"
    git("worktree", "add", "-q", str(bench.repo))
    bench.start()
    bench.build(FAKE, GOOD)
    bench("collect")
    bench.block("one")
    bench.block("one")
    bench.review()
    assert bench("verdict").returncode == 0
    git("worktree", "remove", "--force", str(bench.repo))
    cmd = [sys.executable, str(SCRIPT), "log", "--repo", str(main)]
    out = subprocess.run(cmd, env=bench.env, capture_output=True, text=True, check=True).stdout
    assert out.splitlines()[-1].endswith("| not recorded | 1 | 0 |"), out
    other = bench.tmp / "unrelated"
    subprocess.run(["git", "init", "-q", str(other)], env=bench.env, check=True)
    out = subprocess.run([*cmd[:-1], str(other)], env=bench.env, capture_output=True, text=True, check=True).stdout
    assert "| k |" not in out
