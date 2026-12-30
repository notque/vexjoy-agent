"""skill-eval.py ships a skill edit only on evidence, and the gate accepts only the exact text that was tested."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.script_loader import load_script_module

SCRIPT = Path(__file__).resolve().parents[1] / "skill-eval.py"
skill_eval = load_script_module(SCRIPT, "skill_eval")
CHECK = "import sys; sys.exit('good' not in open(sys.argv[1]).read())"
OLD = "# Greet\n\n## Say hello\n\nHello.\n"
NEW = OLD + "\n## Wave\n\nWave too.\n"


class Lab:
    def __init__(self, tmp: Path) -> None:
        self.repo, self.runs, self.store = tmp / "repo", tmp / "runs", tmp / "store"
        clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        ids = {f"GIT_{r}_{f}": "t@localhost" for r in ("AUTHOR", "COMMITTER") for f in ("NAME", "EMAIL")}
        self.env = {**clean, **ids, "VEXJOY_SKILL_EVAL_DIR": str(self.runs), "VEXJOY_SKILL_CASES": str(self.store)}
        self.skill = self.repo / "skills" / "x" / "greet" / "SKILL.md"
        self.skill.parent.mkdir(parents=True)
        self.skill.write_text(OLD, encoding="utf-8")
        self.cases([{"id": i, "task": f"greet {i}", "check": CHECK} for i in "abc"])
        for args in (("init", "-q", "-b", "main"), ("add", "-A"), ("commit", "-qm", "x"), ("checkout", "-qb", "work")):
            subprocess.run(["git", "-C", str(self.repo), *args], env=self.env, check=True, capture_output=True)

    def cases(self, cases: list[dict]) -> None:
        path = self.store / "greet.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"cases": cases}), encoding="utf-8")

    def __call__(self, command: str, *args: str) -> subprocess.CompletedProcess[str]:
        name = () if command in {"gate", "audit"} else ("--skill", "greet")
        extra = ("--base", "main") if command == "gate" else ()
        extra = ("--base", "main", "--model", "m") if command == "start" else extra
        cmd = [sys.executable, str(SCRIPT), "--repo", str(self.repo), command, *name, *extra, *args]
        return subprocess.run(cmd, env=self.env, capture_output=True, text=True, timeout=60, check=False)

    @property
    def state(self) -> dict:
        return json.loads(sorted(self.runs.glob("greet-*/state.json"))[-1].read_text(encoding="utf-8"))

    def answer(self, old: str, new: str) -> None:
        """One letter per case: g is a good answer, b a bad one, - none."""
        words = {"g": "good", "b": "bad"}
        for index, case in enumerate(self.state["cases"]):
            for arm in case["arms"].values():
                mark = (old if arm["arm"] == "old" else new)[index]
                if mark in words:
                    (Path(arm["box"]) / "answer.md").write_text(words[mark], encoding="utf-8")

    def run(self, old: str, new: str) -> subprocess.CompletedProcess[str]:
        assert self("start").returncode == 0
        self.answer(old, new)
        assert self("collect").returncode == 0
        return self("verdict")


@pytest.fixture
def lab(tmp_path: Path) -> Lab:
    return Lab(tmp_path)


def test_an_edit_that_helps_ships_and_opens_the_gate(lab: Lab) -> None:
    assert lab("gate").returncode == 0, "nothing changed"
    lab.skill.write_text(NEW, encoding="utf-8")
    assert lab("gate").returncode == 1
    proc = lab.run("gbb", "ggb")
    assert proc.returncode == 0 and "SHIP" in proc.stdout
    assert lab("gate").returncode == 0
    lab.skill.write_text(NEW + "One more line.\n", encoding="utf-8")
    assert "no A/B eval covers this exact text" in lab("gate").stdout


def test_a_regression_is_dropped_and_keeps_the_gate_shut(lab: Lab) -> None:
    lab.skill.write_text(NEW, encoding="utf-8")
    proc = lab.run("gbb", "bgg")
    assert proc.returncode == 1 and "regressed on a" in proc.stdout
    proc = lab("gate")
    assert proc.returncode == 1 and "said drop" in proc.stdout


def test_longer_with_zero_lift_is_dropped(lab: Lab) -> None:
    lab.skill.write_text(NEW, encoding="utf-8")
    proc = lab.run("ggb", "ggb")
    assert proc.returncode == 1 and "zero lift" in proc.stdout


def test_a_section_with_zero_lift_can_go(lab: Lab) -> None:
    lab.skill.write_text(NEW, encoding="utf-8")
    assert lab("start", "--ablate", "Nope").returncode == 2
    assert lab("start", "--ablate", "Wave").returncode == 0
    lab.answer("ggb", "ggb")
    lab("collect")
    assert lab("verdict").returncode == 0
    lab.skill.write_text(OLD + "\n", encoding="utf-8")
    assert lab("gate").returncode == 0, "the ablated text is the one that was tested"


def test_a_failed_ablation_keeps_the_record_of_the_current_text(lab: Lab) -> None:
    lab.skill.write_text(NEW, encoding="utf-8")
    lab.run("gbb", "ggb")
    lab("start", "--ablate", "Wave")
    lab.answer("ggb", "gbb")
    lab("collect")
    assert lab("verdict").returncode == 1
    assert lab("gate").returncode == 0


def test_a_missing_answer_fails_its_case(lab: Lab) -> None:
    lab.skill.write_text(NEW, encoding="utf-8")
    proc = lab.run("ggg", "gg-")
    assert proc.returncode == 1 and "regressed on c" in proc.stdout


def test_a_run_in_which_nothing_passed_proves_nothing(lab: Lab) -> None:
    lab.skill.write_text(OLD[:-2], encoding="utf-8")
    assert lab.run("---", "---").returncode == 2


def test_judges_decide_and_every_pick_is_needed(lab: Lab) -> None:
    lab.cases([{"id": i, "task": "t", "judge": "clearer"} for i in "abc"])
    lab.skill.write_text(NEW, encoding="utf-8")
    lab("start")
    lab.answer("ggg", "ggg")
    assert lab("judge", "--case", "a", "--judge", "1", "--pick", "P", "--why", "w").returncode == 2, "not collected"
    assert lab("collect").stdout.count("JUDGE") == 6
    assert lab("verdict").returncode == 2
    for case in lab.state["cases"]:
        new = next(label for label, arm in case["arms"].items() if arm["arm"] == "new")
        for judge in ("1", "2"):
            pick = "tie" if judge == "2" else new
            assert lab("judge", "--case", case["id"], "--judge", judge, "--pick", pick, "--why", "w").returncode == 0
    proc = lab("verdict")
    assert proc.returncode == 0 and "judges 3 new, 0 old, 3 tie" in proc.stdout
    assert not list(lab.runs.glob("j-*")) and not list(lab.runs.glob("b-*")), "answers are cleaned up"


def test_prompts_do_not_say_which_version_they_carry(lab: Lab) -> None:
    lab.skill.write_text(NEW, encoding="utf-8")
    out = lab("start").stdout
    for line in out.splitlines()[:-1]:
        path = Path(line.split(": ", 1)[1])
        text = path.read_text(encoding="utf-8")
        assert "check" not in text and " old" not in text and " new" not in text and "greet-" not in text
    assert {arm["arm"] for case in lab.state["cases"] for arm in case["arms"].values()} == {"old", "new"}


@pytest.mark.parametrize("cases", [[], [{"id": "a", "task": "t"}] * 3, [{"id": i, "task": "t"} for i in "abc"]])
def test_weak_cases_are_refused(lab: Lab, cases: list[dict]) -> None:
    lab.cases(cases)
    lab.skill.write_text(NEW, encoding="utf-8")
    assert lab("start").returncode == 2


def test_an_unchanged_skill_has_nothing_to_test(lab: Lab) -> None:
    assert lab("start").returncode == 2


def test_audit_names_what_needs_work(lab: Lab) -> None:
    long = lab.repo / "skills" / "x" / "long" / "SKILL.md"
    long.parent.mkdir()
    long.write_text("# L\n\n## Small\n\na\n\n## Huge\n" + "line\n" * 220, encoding="utf-8")
    out = lab("audit").stdout
    assert "greet (5 lines): never evaluated" in out
    assert "no eval cases; 227 lines: try `start --ablate 'Huge'`" in out
    assert out.index("- long") < out.index("- greet")
    lab.skill.write_text(NEW, encoding="utf-8")
    lab.run("gbb", "ggb")
    assert "- greet" not in lab("audit").stdout
    record = lab.store / "results" / "greet.json"
    record.write_text(record.read_text(encoding="utf-8").replace('"date": "20', '"date": "19'), encoding="utf-8")
    assert "over 90 days old" in lab("audit").stdout
    lab.skill.write_text(OLD, encoding="utf-8")
    assert "text changed since its last eval" in lab("audit").stdout


def _cases(*results: tuple[bool, bool]) -> list[dict]:
    return [
        {"id": str(i), "arms": {"P": {"arm": "old", "passed": o}, "Q": {"arm": "new", "passed": n}}}
        for i, (o, n) in enumerate(results)
    ]


@pytest.mark.parametrize(
    ("results", "picks", "grew", "ship"),
    [
        ([(True, True)], ["new"], True, True),
        ([(True, True)], ["old"], False, False),
        ([(True, True)], ["new", "old"], True, False),
        ([(True, True)], ["new", "old"], False, True),
        ([(True, False), (False, True)], ["new"], False, False),
        ([(False, True)], [], True, True),
    ],
)
def test_decide(results: list, picks: list[str], grew: bool, ship: bool) -> None:
    assert skill_eval.decide(_cases(*results), [{"arm": p} for p in picks], grew)[0] is ship


def test_removing_a_section_takes_its_subsections() -> None:
    text = "# A\n## B\nb\n### C\nc\n## D\nd\n"
    assert skill_eval.without_section(text, "B") == "# A\n## D\nd\n"


def test_a_step_before_start_says_what_to_run(lab: Lab) -> None:
    proc = lab("collect")
    assert proc.returncode == 2 and "run `start` first" in proc.stdout + proc.stderr


@pytest.fixture
def robot(lab: Lab, tmp_path: Path) -> Path:
    """A fake `claude`: answers well only with the new text, and judges by what the answers say."""
    fake = tmp_path / "bin" / "claude"
    fake.parent.mkdir()
    fake.write_text(
        "#!/bin/bash\ncat > /dev/null\necho x >> " + str(tmp_path / "calls") + "\n"
        "if [ -f judge.txt ]; then grep -q good P.md && echo 'P: better' || echo '**Q** better'; exit 0; fi\n"
        "grep -q Wave skill/SKILL.md && echo good > answer.md || echo bad > answer.md\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    lab.env["PATH"] = f"{fake.parent}{os.pathsep}{os.environ['PATH']}"
    lab.cases([{"id": i, "task": f"greet {i}", "check": CHECK, "judge": "warmer"} for i in "abc"])
    lab.skill.write_text(NEW, encoding="utf-8")
    assert lab("start").returncode == 0
    return fake


@pytest.mark.skipif(sys.platform == "win32", reason="the fake CLI is a shell script")
def test_run_answers_judges_and_decides(lab: Lab, robot: Path, tmp_path: Path) -> None:
    proc = lab("run")
    assert proc.returncode == 0 and "checks +3 -0, judges 6 new, 0 old, 0 tie" in proc.stdout, proc.stdout + proc.stderr
    assert (tmp_path / "calls").read_text(encoding="utf-8").count("x") == 12
    assert lab("gate").returncode == 0


@pytest.mark.skipif(sys.platform == "win32", reason="the fake CLI is a shell script")
def test_run_takes_a_tie(lab: Lab, robot: Path) -> None:
    text = robot.read_text(encoding="utf-8")
    robot.write_text(text.replace("'P: better'", "'Tie: same'").replace("'**Q** better'", "'tie'"), encoding="utf-8")
    assert "judges 0 new, 0 old, 6 tie" in lab("run").stdout


@pytest.mark.skipif(sys.platform == "win32", reason="the fake CLI is a shell script")
def test_run_stops_when_an_agent_fails_or_a_judge_gives_no_pick(lab: Lab, robot: Path) -> None:
    good = robot.read_text(encoding="utf-8")
    robot.write_text("#!/bin/bash\nexit 5\n", encoding="utf-8")
    proc = lab("run")
    assert proc.returncode == 2 and "exit 5" in proc.stderr
    robot.write_text(good.replace("'P: better'", "'Perhaps'").replace("'**Q** better'", "'Perhaps'"), encoding="utf-8")
    proc = lab("run")
    assert proc.returncode == 2 and "gave no pick" in proc.stderr
    robot.write_text(good, encoding="utf-8")
    assert lab("run").returncode == 0, "a second try keeps the answers"


def test_wrong_input_is_named(lab: Lab) -> None:
    lab.skill.write_text(NEW, encoding="utf-8")
    proc = lab("start", "--base", "nowhere")
    assert proc.returncode == 2 and "failed" in proc.stderr
    with pytest.raises(skill_eval.UsageError, match="no section named 'Nope'"):
        skill_eval.without_section(OLD, "Nope")
    lab("start")
    lab.answer("ggg", "ggg")
    lab("collect")
    proc = lab("judge", "--case", "zzz", "--judge", "1", "--pick", "P", "--why", "w")
    assert proc.returncode == 2 and "no judged case zzz" in proc.stderr
    assert "1 changed skills" in lab("gate").stdout


def test_the_default_repo_is_the_one_that_holds_the_script() -> None:
    cmd = [sys.executable, str(SCRIPT), "audit"]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=True).stdout
    assert re.search(r": [1-9]\d* skills need a look", out)


def test_runs_live_outside_home_and_in_a_folder_of_our_own(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    """An agent loads each AGENTS.md above its folder, so a run under home tests that file and not the skill."""
    monkeypatch.delenv("VEXJOY_SKILL_EVAL_DIR", raising=False)
    monkeypatch.setattr(skill_eval.tempfile, "gettempdir", lambda: "/elsewhere")
    assert skill_eval._runs().parent == Path("/elsewhere")
    monkeypatch.setenv("VEXJOY_SKILL_EVAL_DIR", str(lab.runs))
    monkeypatch.setattr(skill_eval.os, "getuid", lambda: -1, raising=False)
    lab.skill.write_text(NEW, encoding="utf-8")
    start = ["--repo", str(lab.repo), "start", "--skill", "greet", "--base", "main", "--model", "m"]
    assert skill_eval.main(start) == 2 and not list(lab.runs.glob("greet-*"))


def test_the_order_of_files_does_not_change_the_digest() -> None:
    assert skill_eval.digest({"a": "1", "b": "2"}) == skill_eval.digest({"b": "2", "a": "1"})


def test_a_skill_without_cases_is_told_to_write_them(lab: Lab) -> None:
    lab.skill.write_text(NEW, encoding="utf-8")
    (lab.store / "greet.json").unlink()
    proc = lab("start")
    assert proc.returncode == 2 and f"no cases: write {lab.store / 'greet.json'} first" in proc.stderr


def test_cases_and_results_stay_out_of_the_repo(lab: Lab) -> None:
    lab.skill.write_text(NEW, encoding="utf-8")
    assert lab.run("gbb", "ggb").returncode == 0
    status = ["git", "-C", str(lab.repo), "status", "--porcelain"]
    assert subprocess.run(status, env=lab.env, capture_output=True, text=True, check=True).stdout.split() == [
        "M",
        "skills/x/greet/SKILL.md",
    ]


def test_a_machine_without_cases_skips_the_gate_and_says_so(lab: Lab) -> None:
    lab.skill.write_text(NEW, encoding="utf-8")
    assert lab("gate").returncode == 1
    shutil.rmtree(lab.store)
    proc = lab("gate")
    assert proc.returncode == 0 and "skipped" in proc.stdout


def test_answers_and_judges_cannot_read_the_installed_rules(tmp_path: Path) -> None:
    """Judges once marked a new text down because the live one said something else."""
    calls = []
    real = load_script_module(SCRIPT.with_name("external-agent.py"), "external_agent")
    agent = SimpleNamespace(command=real.command, _call=lambda cmd, *_a: calls.append(cmd) or (0, "x"))
    (tmp_path / "task.txt").write_text("t", encoding="utf-8")
    skill_eval._ask(agent, tmp_path, tmp_path / "task.txt", "m")
    (cmd,) = calls
    assert "Bash" not in " ".join(cmd) and cmd[cmd.index("--tools") + 1] == "Read,Write"
    assert cmd[-3:] == ["--disable-slash-commands", "--disallowedTools", "Read(~/**)"]


@pytest.mark.parametrize("marker", ["CODEX_HOME", "ANTIGRAVITY_AGENT", "FACTORY_SESSION_ID"])
def test_run_never_starts_claude_from_another_harness(lab: Lab, marker: str) -> None:
    lab.skill.write_text(NEW, encoding="utf-8")
    assert lab("start").returncode == 0
    lab.env = {k: v for k, v in lab.env.items() if not k.startswith("CLAUDE")} | {marker: "1"}
    proc = lab("run")
    assert proc.returncode == 2 and "starts Claude, and this is" in proc.stderr
    assert not list(lab.runs.glob("greet-*/**/answer.md"))


def test_a_longer_name_with_the_same_start_is_another_skill(lab: Lab) -> None:
    lab.skill.write_text(NEW, encoding="utf-8")
    assert lab("start").returncode == 0
    (own,) = lab.runs.glob("greet-*/state.json")
    other = lab.runs / "greet-zz" / "state.json"
    other.parent.mkdir()
    other.write_text(
        own.read_text(encoding="utf-8").replace('"skill": "greet"', '"skill": "greet-zz"'), encoding="utf-8"
    )
    args = SimpleNamespace(skill="greet")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("VEXJOY_SKILL_EVAL_DIR", str(lab.runs))
        assert skill_eval._load(args)["skill"] == "greet"
