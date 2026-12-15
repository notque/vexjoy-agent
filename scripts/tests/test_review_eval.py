"""Tests for scripts/review_eval.py: the agent-driven review eval state machine (offline, no model calls)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("review_eval", REPO / "scripts" / "review_eval.py")
re_ = importlib.util.module_from_spec(spec)
spec.loader.exec_module(re_)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """A repo with a bug PR, a healthy PR, and a later fix commit that must not leak into packets."""
    repo = tmp_path / "proj"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "commit.gpgsign", "false")
    (repo / "pay.py").write_text("def refund(x):\n    return x\n")
    (repo / "REVIEW.md").write_text("old rules\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    base1 = _git(repo, "rev-parse", "HEAD")
    (repo / "pay.py").write_text("def refund(x):\n    return x * 2\n")
    _git(repo, "commit", "-qam", "double refunds")
    head1 = _git(repo, "rev-parse", "HEAD")
    (repo / "util.py").write_text("def ok():\n    return 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "add util")
    head2 = _git(repo, "rev-parse", "HEAD")
    (repo / "pay.py").write_text("def refund(x):\n    return x  # FIXED-SECRET-MARKER\n")
    _git(repo, "commit", "-qam", "fix double refund")
    (repo / "REVIEW.md").write_text("new working-copy rules\n")
    eval_dir = repo / ".claude" / "code-review" / "eval"
    eval_dir.mkdir(parents=True)
    cases = {
        "cases": [
            {
                "name": "pr-1",
                "base": base1,
                "head": head1,
                "expected_findings": [
                    {"file": "pay.py", "line": 2, "severity": "important", "summary": "refund doubles the amount"}
                ],
            },
            {"name": "pr-2", "base": head1, "head": head2, "expected_findings": []},
        ]
    }
    (eval_dir / "cases.json").write_text(json.dumps(cases))
    monkeypatch.setenv("REVIEW_EVAL_ROOT", str(tmp_path / "runs-root"))
    return repo


def _run(repo: Path, *args: str) -> int:
    return re_.main(["--repo", str(repo), *args])


def _write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data))


def test_full_loop_scores_caught_and_noise(setup, capsys):
    repo = setup
    assert _run(repo, "prepare", "--run", "r1", "--reviewer", "test") == 0
    run_dir = re_.set_dir(repo) / "runs" / "r1"
    capsys.readouterr()
    assert _run(repo, "next", "--run", "r1") == 0
    assert capsys.readouterr().out.strip().splitlines()[-1].endswith("pr-2/packet.md")
    assert len(re_.pending(run_dir, "review")) == 2

    _write(
        run_dir / "cases" / "pr-1" / "review.json",
        {"case": "pr-1", "findings": [{"file": "pay.py", "line": 2, "severity": "HIGH", "summary": "refund doubled"}]},
    )
    _write(
        run_dir / "cases" / "pr-2" / "review.json",
        {"case": "pr-2", "findings": [{"file": "util.py", "line": 1, "severity": "nit", "summary": "name it better"}]},
    )
    assert _run(repo, "judge-packets", "--run", "r1") == 0
    jp = (run_dir / "judge" / "pr-1" / "packet.md").read_text()
    assert "refund doubles the amount" in jp and "expected 0: comments [0]" in jp
    assert not (run_dir / "judge" / "pr-2").exists()  # healthy PR needs no judge

    assert _run(repo, "score", "--run", "r1") == 2  # judge output missing
    assert "[judges_missing]" in capsys.readouterr().err
    _write(
        run_dir / "judge" / "pr-1" / "judge.json", {"case": "pr-1", "expected": [{"index": 0, "matched_comment": 0}]}
    )
    capsys.readouterr()
    assert _run(repo, "score", "--run", "r1") == 0
    out = capsys.readouterr().out
    assert "Caught: 1 of 1 findings (100%), 1 raised as important" in out
    assert "Noise: 1 extra comments on healthy PRs, 0 important" in out
    events = [json.loads(x)["event"] for x in (run_dir / "events.jsonl").read_text().splitlines()]
    assert events[0] == "prepare_start" and events[-1] == "scored"


def test_packets_hide_expected_and_future_history(setup):
    repo = setup
    _run(repo, "prepare", "--run", "r1")
    cdir = re_.set_dir(repo) / "runs" / "r1" / "cases" / "pr-1"
    packet = (cdir / "packet.md").read_text()
    assert "refund doubles" not in packet
    snap = cdir / "repo"
    log = _git(snap, "log", "--all", "--format=%s")
    assert log.splitlines() == ["double refunds", "base"]
    assert "FIXED-SECRET-MARKER" not in (snap / "pay.py").read_text()
    # working-copy REVIEW.md sits beside the snapshot, never inside the diff under review
    assert (cdir / "REVIEW.md").read_text() == "new working-copy rules\n"
    assert (snap / "REVIEW.md").read_text() == "old rules\n"
    assert str(cdir / "REVIEW.md") in packet
    assert _git(snap, "diff", "--name-only", "HEAD~1", "HEAD") == "pay.py"
    assert "x * 2" in _git(snap, "diff", "HEAD~1", "HEAD")
    assert _run(repo, "cleanup", "--run", "r1") == 0
    assert not snap.exists() and (cdir / "packet.md").exists()


def test_bad_review_output_is_rejected(setup, capsys):
    repo = setup
    _run(repo, "prepare", "--run", "r1")
    run_dir = re_.set_dir(repo) / "runs" / "r1"
    _write(
        run_dir / "cases" / "pr-1" / "review.json",
        {"case": "pr-1", "findings": [{"file": "a", "summary": "s", "severity": "meh"}]},
    )
    _write(run_dir / "cases" / "pr-2" / "review.json", {"case": "pr-2", "findings": []})
    assert _run(repo, "judge-packets", "--run", "r1") == 2
    err = capsys.readouterr().err
    assert "[reviews_missing]" in err and "pr-1" in err and "not important or nit" in err


def test_judge_rejects_double_match(setup):
    path = setup / "j.json"
    _write(path, {"case": "c", "expected": [{"index": 0, "matched_comment": 0}, {"index": 1, "matched_comment": 0}]})
    with pytest.raises(re_.EvalError, match="matched twice"):
        re_.validate_judge(path, "c", 2, 1)


def test_bad_cases_rejected(tmp_path):
    (tmp_path / "cases.json").write_text(json.dumps({"cases": [{"name": "x", "base": "abc", "head": "def"}]}))
    with pytest.raises(re_.EvalError, match="full 40-char SHA"):
        re_.load_cases(tmp_path)


def test_test_split_is_stable_and_explicit_keys_win():
    names = [f"pr-{i}" for i in range(60)]
    picked = [n for n in names if re_.is_test_case({"name": n}, 25)]
    assert picked == [n for n in names if re_.is_test_case({"name": n}, 25)]
    assert 10 < len(picked) < 30
    assert not any(re_.is_test_case({"name": n}, 5) for n in names)
    assert re_.is_test_case({"name": "a", "split": "test"}, 0)
    assert not re_.is_test_case({"name": picked[0], "split": "tune"}, 25)


def _fake_score(run: str, caught: int, noise: int, review_md: str = "a", names=("a",)) -> dict:
    t = {
        "bug_cases": 3,
        "healthy_cases": 3,
        "expected": 5,
        "caught": caught,
        "caught_important": caught,
        "extras": noise,
        "extras_important": 0,
    }
    z = dict.fromkeys(t, 0)
    return {
        "run": run,
        "created": run,
        "reviewer": "x",
        "inputs": {
            "cases_sha256": "c",
            "review_md_sha256": review_md,
            "review_skill_sha256": "s",
            "case_names": list(names),
        },
        "tune": t,
        "test": z,
        "rows": [],
    }


def test_compare_uses_chance_band(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("REVIEW_EVAL_ROOT", str(tmp_path))
    repo = tmp_path / "proj"
    for run, caught, noise, md in (("r1", 3, 4, "a"), ("r2", 4, 4, "a"), ("r3", 4, 0, "b")):
        d = tmp_path / "proj" / "runs" / run
        d.mkdir(parents=True)
        _write(d / "score.json", _fake_score(run, caught, noise, md))
    assert re_.main(["--repo", str(repo), "compare", "r2", "r3"]) == 0
    out = capsys.readouterr().out
    assert "Changed inputs: review_md_sha256" in out
    assert "caught: 4 -> 4 (+0, within chance)" in out
    assert "noise: 4 -> 0 (-4, more than chance)" in out
    assert "Unreliable" not in out


def test_wilson_bounds():
    lo, hi = re_.wilson(5, 10)
    assert 0.2 < lo < 0.5 < hi < 0.8
    assert re_.wilson(0, 0) == (0.0, 0.0)


def _review(run_dir: Path, name: str, findings: list[dict]) -> None:
    _write(run_dir / "cases" / name / "review.json", {"case": name, "findings": findings})


F1 = {"file": "pay.py", "line": 2, "severity": "important", "summary": "refund doubled"}


def test_resume_relists_invalid_and_stale(setup, capsys):
    repo = setup
    _run(repo, "prepare", "--run", "r1")
    run_dir = re_.set_dir(repo) / "runs" / "r1"
    (run_dir / "cases" / "pr-1" / "review.json").write_text("{not json")
    _review(run_dir, "pr-2", [])
    assert [p.parent.name for p in re_.pending(run_dir, "review")] == ["pr-1"]  # invalid output is relisted

    _review(run_dir, "pr-1", [F1])
    assert _run(repo, "score", "--run", "r1") == 2
    assert "[judge_packets_missing]" in capsys.readouterr().err

    assert _run(repo, "judge-packets", "--run", "r1") == 0
    jdir = run_dir / "judge" / "pr-1"
    _write(jdir / "judge.json", {"case": "pr-1", "expected": [{"index": 0, "matched_comment": 0}]})
    assert re_.pending(run_dir, "judge") == []

    _review(run_dir, "pr-1", [{**F1, "summary": "re-reviewed"}, F1])  # re-review: comment indexes shift
    assert [p.parent.name for p in re_.pending(run_dir, "judge")] == ["pr-1"]
    assert _run(repo, "judge-packets", "--run", "r1") == 0
    assert not (jdir / "judge.json").exists()
    assert "stale judgments removed: 1" in capsys.readouterr().out


def test_cases_changed_after_prepare_refuses(setup, capsys):
    repo = setup
    _run(repo, "prepare", "--run", "r1")
    run_dir = re_.set_dir(repo) / "runs" / "r1"
    _review(run_dir, "pr-1", [F1])
    _review(run_dir, "pr-2", [])
    cases_path = repo / ".claude" / "code-review" / "eval" / "cases.json"
    cases_path.write_text(cases_path.read_text().replace("refund doubles", "refund triples"))
    assert _run(repo, "judge-packets", "--run", "r1") == 2
    assert "[cases_changed]" in capsys.readouterr().err


def test_chance_band_ignores_other_inputs(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("REVIEW_EVAL_ROOT", str(tmp_path))
    repo = tmp_path / "proj"
    rows = (
        ("r0", 0, 20, "a", ("x",)),  # a 1-case sample with a wild swing: must not set the band
        ("r0b", 9, 0, "a", ("x",)),
        ("r1", 3, 4, "a", ("a",)),
        ("r2", 3, 5, "a", ("a",)),
        ("r3", 4, 0, "b", ("a",)),
    )
    for run, caught, noise, md, names in rows:
        d = repo / "runs" / run
        d.mkdir(parents=True)
        _write(d / "score.json", _fake_score(run, caught, noise, md, names))
    assert re_.main(["--repo", str(repo), "compare", "r2", "r3"]) == 0
    out = capsys.readouterr().out
    assert "caught: 3 -> 4 (+1, more than chance)" in out
    assert "across 2 runs" in out
