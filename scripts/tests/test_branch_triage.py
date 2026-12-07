"""Tests for scripts/branch-triage.py on throwaway git repos; decisions calls are mocked."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "branch-triage.py"
_spec = importlib.util.spec_from_file_location("branch_triage", SCRIPT)
assert _spec is not None and _spec.loader is not None
bt = importlib.util.module_from_spec(_spec)
sys.modules["branch_triage"] = bt
_spec.loader.exec_module(bt)

OLD = "2026-01-01T00:00:00+00:00"
NOW = time.time()


def git(cwd: Path, *args: str, date: str = OLD) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_DATE": date,
        "GIT_COMMITTER_DATE": date,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env=env).stdout


def commit(cwd: Path, path: str, text: str, msg: str, date: str = OLD) -> str:
    (cwd / path).parent.mkdir(parents=True, exist_ok=True)
    (cwd / path).write_text(text)
    git(cwd, "add", path)
    git(cwd, "commit", "-q", "-m", msg, date=date)
    return git(cwd, "rev-parse", "HEAD").strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True, capture_output=True)
    git(work, "symbolic-ref", "HEAD", "refs/heads/main")
    commit(work, "README.md", "hello\n", "init")
    commit(work, "a.txt", "a\n", "add a")
    git(work, "push", "-q", "origin", "main")
    git(work, "remote", "set-head", "origin", "main")
    monkeypatch.setattr(bt, "gh_prs", lambda _repo: [])
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "t")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@example.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "t")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@example.invalid")
    return work


def branch(work: Path, name: str, path: str, text: str, msg: str, date: str = OLD, base: str = "main") -> str:
    git(work, "checkout", "-q", "-b", name, base)
    sha = commit(work, path, text, msg, date)
    git(work, "checkout", "-q", "main")
    return sha


def classes(work: Path) -> dict[str, str]:
    data = bt.gather(bt.Git(work), recent_days=3, now=NOW)
    return {t.label: t.cls for t in data["targets"]}


def test_ancestor_is_merged(repo):
    git(repo, "branch", "old", "HEAD~1")
    assert classes(repo)["old"] == "MERGED"


def test_merged_pr_head_is_merged(repo, monkeypatch):
    sha = branch(repo, "squashed", "b.txt", "b\n", "add b")
    monkeypatch.setattr(
        bt, "gh_prs", lambda _r: [{"number": 7, "state": "MERGED", "headRefName": "x", "headRefOid": sha}]
    )
    data = bt.gather(bt.Git(repo), recent_days=3, now=NOW)
    t = next(t for t in data["targets"] if t.label == "squashed")
    assert t.cls == "MERGED" and "#7" in t.reasons[0]


def test_merge_tree_identical_is_merged(repo):
    branch(repo, "dup", "a.txt", "a2\n", "change a")
    commit(repo, "a.txt", "a2\n", "same change on main")
    git(repo, "push", "-q", "origin", "main")
    assert classes(repo)["dup"] == "MERGED"


def test_worktree_branch_is_protected(repo, tmp_path):
    branch(repo, "wip", "w.txt", "w\n", "wip")
    git(repo, "worktree", "add", "-q", str(tmp_path / "wt"), "wip")
    assert classes(repo)["wip"] == "PROTECTED"


def test_recent_commit_is_protected(repo):
    recent = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(NOW - 3600))
    branch(repo, "fresh", "f.txt", "f\n", "fresh", date=recent)
    assert classes(repo)["fresh"] == "PROTECTED"


def test_backup_name_and_open_pr_protected_on_both_sides(repo, monkeypatch):
    branch(repo, "backup-x", "x.txt", "x\n", "x")
    branch(repo, "feat/open", "o.txt", "o\n", "o")
    git(repo, "push", "-q", "origin", "feat/open")
    monkeypatch.setattr(
        bt, "gh_prs", lambda _r: [{"number": 3, "state": "OPEN", "headRefName": "feat/open", "headRefOid": ""}]
    )
    c = classes(repo)
    assert c["backup-x"] == c["feat/open"] == c["origin/feat/open"] == "PROTECTED"


def test_gh_unavailable_protects_remote(repo, monkeypatch):
    branch(repo, "r", "r.txt", "r\n", "r")
    git(repo, "push", "-q", "origin", "r")
    monkeypatch.setattr(bt, "gh_prs", lambda _r: None)
    c = classes(repo)
    assert c["origin/r"] == "PROTECTED" and c["r"] == "PROTECTED"  # protection is by name


def test_unmerged_evidence(repo):
    branch(repo, "feat/new", "a.txt", "a changed\n", "change a")
    git(repo, "checkout", "-q", "feat/new")
    commit(repo, "c.txt", "new file\n", "add c")
    git(repo, "checkout", "-q", "main")
    data = bt.gather(bt.Git(repo), recent_days=3, now=NOW)
    t = next(t for t in data["targets"] if t.label == "feat/new")
    assert t.cls == "UNMERGED"
    ev = data["tips"][t.sha]
    assert ev["commits_ahead"] == 2
    assert ev["subjects"] == ["add c", "change a"]
    by_path = {f["path"]: f for f in ev["files"]}
    assert by_path["c.txt"]["on_main"] == "not on main"
    assert by_path["a.txt"]["on_main"] == "differs from main"
    assert "new file" in ev["_diff"]


def test_identical_file_marked_and_excluded_from_diff(repo):
    branch(repo, "part", "a.txt", "a2\n", "change a")
    git(repo, "checkout", "-q", "part")
    commit(repo, "d.txt", "dd\n", "add d")
    git(repo, "checkout", "-q", "main")
    commit(repo, "a.txt", "a2\n", "main took a")
    git(repo, "push", "-q", "origin", "main")
    data = bt.gather(bt.Git(repo), recent_days=3, now=NOW)
    t = next(t for t in data["targets"] if t.label == "part")
    ev = data["tips"][t.sha]
    assert {f["path"]: f["on_main"] for f in ev["files"]}["a.txt"] == "already identical on main"
    assert "a.txt" not in ev["_diff"] and "d.txt" in ev["_diff"]


def test_sensitive_hunks_dropped():
    diff = "diff --git a/.env b/.env\n+SECRET=1\ndiff --git a/x.py b/x.py\n+ok\n"
    out = bt.strip_sensitive_hunks(diff)
    assert "SECRET" not in out and "+ok" in out


def test_refuses_repo_that_forbids_git(tmp_path, monkeypatch):
    (tmp_path / "AGENTS.md").write_text("# Prod\n\nRun no git command in this tree. Not `status`.\n")
    calls = []
    monkeypatch.setattr(bt.Git, "run", lambda _self, *a, **_k: calls.append(a))
    assert bt.main(["--repo", str(tmp_path)]) == 3
    assert calls == []


def fake_eval(answer_for):
    """Mock decisions: answer_for(key) -> option; same answer both orders."""

    def _eval(state, questions):
        answers = {}
        for qid, q in questions.items():
            key = qid.split("__")[0]
            if q["type"] == "choice":
                pick = answer_for(key, state)
                probs = {o: (0.9 if o == pick else 0.1 / 3) for o in q["criteria"]}
                answers[qid] = {"choice": pick, "probabilities": probs, "confidence": 0.8}
            else:
                answers[qid] = {"noul": 0.1}
        return {"answers": answers, "_meta": {"provider": "gemini"}, "usage": {"input_tokens": 100}}

    return _eval


def test_combine_order_disagreement_is_unsure():
    f = {"choice": "salvage", "probabilities": {"salvage": 0.7, "no_value": 0.3}}
    r = {"choice": "no_value", "probabilities": {"salvage": 0.4, "no_value": 0.6}}
    assert bt.combine(f, r)[0] == "unsure"
    low = {"choice": "no_value", "probabilities": {"no_value": 0.55, "salvage": 0.45}}
    assert bt.combine(low, low)[0] == "unsure"
    assert bt.combine(None, r)[0] == "unjudged"


def setup_mixed(repo):
    git(repo, "branch", "merged-old", "HEAD~1")
    branch(repo, "scratch", "s.txt", "s\n", "scratch test")
    git(repo, "push", "-q", "origin", "scratch")
    branch(repo, "good", "g.txt", "g\n", "real feature")


def by_subject(key, state):
    subj = state["branches"][key]["subjects"][0]
    return "salvage" if "real feature" in subj else "no_value"


def test_dry_run_deletes_nothing(repo, tmp_path, capsys):
    setup_mixed(repo)
    before = git(repo, "for-each-ref")
    rc = bt.main(["--repo", str(repo), "--backup-dir", str(tmp_path / "bk")], evaluate=fake_eval(by_subject), now=NOW)
    assert rc == 0
    assert git(repo, "for-each-ref") == before
    assert not (tmp_path / "bk").exists()
    assert "DRY RUN" in capsys.readouterr().out


def test_apply_backs_up_then_deletes(repo, tmp_path):
    setup_mixed(repo)
    origin = repo.parent / "origin.git"
    bk = tmp_path / "bk"
    seen_bundle = []
    real_delete = bt.delete_targets

    def spy(g, targets, bundled):
        seen_bundle.append(sorted(bk.glob("*.bundle")))  # bundle exists before any delete
        return real_delete(g, targets, bundled)

    bt.delete_targets = spy
    try:
        rc = bt.main(["--repo", str(repo), "--apply", "--backup-dir", str(bk)], evaluate=fake_eval(by_subject), now=NOW)
    finally:
        bt.delete_targets = real_delete
    assert rc == 0
    assert seen_bundle and len(seen_bundle[0]) == 1
    bundle = seen_bundle[0][0]
    assert oct(bundle.stat().st_mode & 0o777) == "0o600"
    heads = git(repo, "for-each-ref", "--format=%(refname)", "refs/heads")
    assert "refs/heads/good" in heads and "refs/heads/main" in heads
    assert "refs/heads/scratch" not in heads and "refs/heads/merged-old" not in heads
    assert "scratch" not in subprocess.run(["git", "-C", str(origin), "branch"], capture_output=True, text=True).stdout
    report = json.loads(next(bk.glob("*-report.json")).read_text())
    row = next(r for r in report["targets"] if r["label"] == "scratch")
    assert row["outcome"] == "deleted" and row["restore"].startswith(f"git fetch {bundle}")
    assert row["last_subject"] == "scratch test" and row["commits_ahead"] == 1
    # restore works from the bundle
    git(repo, "fetch", "-q", str(bundle), "refs/heads/scratch:refs/heads/scratch")
    assert "refs/heads/scratch" in git(repo, "for-each-ref", "--format=%(refname)", "refs/heads")


def test_unjudged_and_over_budget_are_kept(repo, tmp_path):
    setup_mixed(repo)

    def boom(state, questions):
        raise RuntimeError("down")

    rc = bt.main(["--repo", str(repo), "--apply", "--backup-dir", str(tmp_path / "bk")], evaluate=boom, now=NOW)
    assert rc == 0
    heads = git(repo, "for-each-ref", "--format=%(refname)", "refs/heads")
    assert "refs/heads/scratch" in heads and "refs/heads/good" in heads
    assert "refs/heads/merged-old" not in heads  # merged needs no judgment

    git(repo, "branch", "-q", "other", "scratch")
    j = bt.Judge({"m": 1}, max_run_tokens=10, timeout=1, evaluate=fake_eval(by_subject))
    data = bt.gather(bt.Git(repo), recent_days=3, now=NOW)
    res = j.run(data["tips"])
    assert all(r["judgment"] == "unjudged" for r in res.values()) and j.requests == []


def test_value_noul_vetoes_delete(repo):
    branch(repo, "maybe", "m.txt", "m\n", "maybe")
    data = bt.gather(bt.Git(repo), recent_days=3, now=NOW)

    def ev(state, questions):
        out = fake_eval(lambda _k, _s: "unsure")(state, questions)
        if len(questions) == 4:  # detail pass: delete answer but the value Noul is high
            for qid, q in questions.items():
                if q["type"] == "choice":
                    out["answers"][qid] = {
                        "choice": "no_value",
                        "probabilities": {o: (0.9 if o == "no_value" else 0.03) for o in q["criteria"]},
                    }
                elif qid.endswith("__value"):
                    out["answers"][qid] = {"noul": 0.85}
        return out

    res = bt.Judge(data["main"], max_run_tokens=50_000, timeout=1, evaluate=ev).run(data["tips"])
    (r,) = res.values()
    assert r["judgment"] == "unsure" and "veto" in r["detail"]


def test_one_fate_per_name():
    t_local = bt.Target("x", "local", "a" * 40, cls="UNMERGED")
    t_remote = bt.Target("x", "remote", "b" * 40, cls="UNMERGED")
    data = {"targets": [t_local, t_remote]}
    bt.build_plan(data, {"a" * 40: {"judgment": "salvage"}, "b" * 40: {"judgment": "superseded"}})
    assert t_local.verdict == t_remote.verdict == "keep"


def test_amended_twin_with_other_patch_is_unmerged(repo):
    """Same author time and subject but a different patch (amend) is not on main."""
    branch(repo, "am", "a.txt", "branch version\n", "feat am")
    commit(repo, "z.txt", "z\n", "main diverges")
    commit(repo, "a.txt", "main version\n", "feat am")  # same OLD author time and subject
    git(repo, "push", "-q", "origin", "main")
    assert classes(repo)["am"] == "UNMERGED"


def test_screen_delete_needs_low_value_noul(repo):
    branch(repo, "s1", "s.txt", "s\n", "scratch")
    data = bt.gather(bt.Git(repo), recent_days=3, now=NOW)

    def ev(state, questions):
        out = fake_eval(lambda _k, _s: "no_value")(state, questions)
        for qid in questions:
            if qid.endswith("__value"):
                out["answers"][qid] = {"noul": 0.6}
        return out

    calls = []

    def spy(state, questions):
        calls.append(len(questions))
        return ev(state, questions)

    res = bt.Judge(data["main"], max_run_tokens=50_000, timeout=1, evaluate=spy).run(data["tips"])
    (r,) = res.values()
    assert "veto" in r["screen"] and calls == [3, 4]  # vetoed screen delete went on to the detail pass


def test_rewritten_history_twins(repo):
    """A branch whose commits sit on main under new SHAs is MERGED; extra commits stay UNMERGED evidence."""
    git(repo, "checkout", "-q", "-b", "rw", "main")
    commit(repo, "a.txt", "v1\n", "feat rw")
    git(repo, "checkout", "-q", "-b", "rw2", "rw")
    commit(repo, "n.txt", "new\n", "only on rw2")
    git(repo, "checkout", "-q", "main")
    commit(repo, "z.txt", "z\n", "main diverges")
    git(repo, "cherry-pick", "rw")  # same author time and subject, new SHA
    commit(repo, "a.txt", "v2\n", "main moves on")
    git(repo, "push", "-q", "origin", "main")
    data = bt.gather(bt.Git(repo), recent_days=3, now=NOW)
    by = {t.label: t for t in data["targets"]}
    assert by["rw"].cls == "MERGED" and "new SHA" in by["rw"].reasons[0]
    assert by["rw2"].cls == "UNMERGED"
    ev = data["tips"][by["rw2"].sha]
    assert ev["commits_ahead"] == 1 and ev["subjects"] == ["only on rw2"]
    assert "pre-rewrite" in ev["note"] and [f["path"] for f in ev["files"]] == ["n.txt"]
    assert "new" in ev["_diff"] and "v1" not in ev["_diff"]
