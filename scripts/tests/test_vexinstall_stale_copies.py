"""A copy that holds only older repo versions is outdated, not user-edited (vexinstall.stale)."""

from __future__ import annotations

import importlib
import os
from pathlib import Path

import pytest

from scripts.tests.vexinstall_support import Env, commit_all, git, gitutil, world

# The support module puts scripts/ on sys.path.
stale = importlib.import_module("vexinstall.stale")


@pytest.fixture(autouse=True)
def _no_git_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    """A busy host can make any git call take over the 3 s a sync allows."""
    monkeypatch.setattr(gitutil, "_QUICK_S", 60)
    monkeypatch.setattr(gitutil, "_QUICK_WALK_S", 60)


def _hook(env: Env, name: str = "h1.py") -> Path:
    return env.root("claude") / "hooks" / name


def _source(env: Env, name: str = "h1.py") -> Path:
    return env.repo / "hooks" / name


def _write(path: Path, text: str) -> None:
    path.write_bytes(text.encode())


def _ok(res) -> None:
    assert res.code == 0, (res.out, res.err)


def _install(env: Env) -> None:
    _ok(env.run("apply", "--target", "claude", "--mode", "copy"))


def _upstream(env: Env, text: str, name: str = "h1.py") -> None:
    _write(_source(env, name), text)
    commit_all(env.repo, f"change {name}")


def _drift_to_known_version(env: Env) -> None:
    """The installed copy gets a version by hand that the repo commits later, then moves past."""
    _write(_hook(env), "# version two\n")
    _upstream(env, "# version two\n")
    _upstream(env, "# version three\n")


@pytest.mark.parametrize("command", ["apply", "sync"])
def test_copy_of_an_older_repo_version_is_updated(world: Env, command: str) -> None:
    _install(world)
    _drift_to_known_version(world)
    _ok(world.run(command, "--target", "claude"))
    assert _hook(world).read_text() == "# version three\n"


def test_crlf_copy_of_an_older_repo_version_is_updated(world: Env) -> None:
    _install(world)
    _write(_hook(world), "# version two\r\n")
    _upstream(world, "# version two\n")
    _upstream(world, "# version three\n")
    _ok(world.run("sync", "--target", "claude"))
    assert _hook(world).read_text() == "# version three\n"


def test_added_file_survives_two_updates_in_a_row(world: Env) -> None:
    """A file the repo never shipped moves into the new copy and never freezes the dir."""
    _install(world)
    mine = _hook(world, "lib/mine.py")
    _write(mine, "# mine\n")
    for text in ("# version two\n", "# version three\n"):
        _upstream(world, text)
        _ok(world.run("sync", "--target", "claude"))
        assert _hook(world).read_text() == text
        assert mine.read_text() == "# mine\n"
    plan = world.run("plan", "--target", "claude").data["targets"]["claude"]
    assert not [a for a in plan["actions"] if a["dest"].endswith("hooks")], "an up-to-date copy needs no action"


def test_a_file_the_repo_dropped_is_not_carried(world: Env) -> None:
    _install(world)
    _write(_hook(world, "mine.py"), "# mine\n")
    git(world.repo, "rm", "-q", "hooks/h3.py")
    commit_all(world.repo, "drop h3")
    _ok(world.run("sync", "--target", "claude"))
    assert not _hook(world, "h3.py").exists()
    assert _hook(world, "mine.py").is_file()


def test_real_edit_keeps_the_copy_and_warns(world: Env) -> None:
    _install(world)
    _write(_hook(world), "# my own change\n")
    _upstream(world, "# version two\n")
    res = world.run("apply", "--target", "claude", "--mode", "copy")
    _ok(res)
    assert _hook(world).read_text() == "# my own change\n"
    warning = next(line for line in res.err if "hooks not updated" in line)
    assert "h1.py" in warning and "h2.py" not in warning
    sync = world.run("sync", "--target", "claude")
    assert any("hooks not updated" in line for line in sync.out), "sync warns on stdout, which reaches the session"


@pytest.mark.parametrize(("history", "cause"), [({}, "no git history"), (None, "git log failed or was too slow")])
def test_a_copy_that_cannot_be_compared_stays_and_says_why(
    world: Env, monkeypatch: pytest.MonkeyPatch, history: dict | None, cause: str
) -> None:
    _install(world)
    _drift_to_known_version(world)
    monkeypatch.setattr(gitutil, "path_history", lambda *_a: history)
    res = world.run("sync", "--target", "claude")
    _ok(res)
    warning = next(line for line in res.out if "hooks not updated" in line)
    assert cause in warning and "user-edited" not in warning
    assert _hook(world).read_text() == "# version two\n"


def test_following_the_warning_ends_it(world: Env) -> None:
    """An edit put back on top of the current version is not out of date."""
    _install(world)
    _write(_hook(world), "# my own change\n")
    _upstream(world, "# version two\n")
    hooks = _hook(world).parent
    hooks.rename(hooks.with_name("hooks-mine"))
    _ok(world.run("apply", "--target", "claude", "--mode", "copy"))
    _write(_hook(world), "# my own change\n")
    res = world.run("sync", "--target", "claude")
    _ok(res)
    assert not any("hooks not updated" in line for line in res.out + res.err)
    assert _hook(world).read_text() == "# my own change\n"
    checks = {f["check"] for f in world.run("doctor", "--target", "claude").data["findings"]}
    assert "hooks-not-updated" not in checks


def test_a_version_of_another_file_is_an_edit(world: Env) -> None:
    _install(world)
    _write(_hook(world), _source(world, "h2.py").read_text())
    state = stale.inspect(_hook(world).parent, world.repo / "hooks", None)
    assert isinstance(state, stale.CopyState) and state.edited == ("h1.py",)


def test_doctor_names_a_fix_that_works_when_edits_hold_a_hook_back(world: Env) -> None:
    _install(world)
    _write(_hook(world), "# my own change\n")
    settings = world.repo / ".claude" / "settings.json"
    settings.write_text(settings.read_text().replace("hooks/h2.py", "hooks/h4.py"))
    _upstream(world, "# hook h4\n", "h4.py")
    _ok(world.run("sync", "--target", "claude"))
    findings = world.run("doctor", "--target", "claude").data["findings"]
    missing = [f for f in findings if f["check"] == "hook-file-missing"]
    held = [f for f in findings if f["check"] == "hooks-not-updated"]
    assert missing and held
    assert all("move" in f["detail"] and "h1.py" in f["detail"] for f in missing + held)
    hooks = _hook(world).parent
    hooks.rename(hooks.with_name("hooks-mine"))
    _ok(world.run("apply", "--target", "claude", "--mode", "copy"))
    after = {f["check"] for f in world.run("doctor", "--target", "claude").data["findings"]}
    assert not after & {"hook-file-missing", "hooks-not-updated"}


def test_file_copy_of_an_older_version_is_updated(world: Env) -> None:
    """A per-entry target installs single files; the same rule holds."""
    _ok(world.run("apply", "--target", "codex", "--mode", "copy"))
    dest = world.root("codex") / "hooks" / "h1.py"
    _write(dest, "# version two\n")
    _upstream(world, "# version two\n")
    _upstream(world, "# version three\n")
    _ok(world.run("sync", "--target", "codex"))
    assert dest.read_text() == "# version three\n"


def test_edit_to_a_hook_the_repo_dropped_is_kept(world: Env) -> None:
    _install(world)
    _write(_hook(world, "h3.py"), "# my h3\n")
    git(world.repo, "rm", "-q", "hooks/h3.py")
    commit_all(world.repo, "drop h3")
    _upstream(world, "# version two\n")  # a second difference, so the history decides
    res = world.run("sync", "--target", "claude")
    _ok(res)
    assert _hook(world, "h3.py").read_text() == "# my h3\n"
    assert any("matches no repo version: h3.py" in line for line in res.out)


def test_a_deleted_hook_comes_back_and_the_plan_says_so(world: Env) -> None:
    _install(world)
    _hook(world, "h2.py").unlink()
    actions = world.run("plan", "--target", "claude").data["targets"]["claude"]["actions"]
    reason = next(a["reason"] for a in actions if a["dest"].endswith("hooks"))
    assert "missing h2.py" in reason and "older" not in reason
    _ok(world.run("sync", "--target", "claude"))
    assert _hook(world, "h2.py").is_file()


@pytest.mark.parametrize(
    ("mine", "theirs"),
    [("tool/mine.py", "tool"), ("tool", "tool/x.py"), ("Mine.py", "mine.py")],
    ids=["dir-vs-file", "file-vs-dir", "case"],
)
def test_an_added_file_that_clashes_with_a_new_repo_path_holds_the_copy(world: Env, mine: str, theirs: str) -> None:
    _install(world)
    dest = _hook(world, mine)
    dest.parent.mkdir(exist_ok=True)
    _write(dest, "# mine\n")
    _source(world, theirs).parent.mkdir(exist_ok=True)
    _upstream(world, "# theirs\n", theirs)
    res = world.run("sync", "--target", "claude")
    _ok(res)
    assert dest.read_text() == "# mine\n"
    assert any("hooks not updated" in line and mine in line for line in res.out)


def test_a_git_repo_inside_the_copy_holds_it(world: Env) -> None:
    """Copying the files one by one would leave .git, and any unpushed commit in it, behind."""
    _install(world)
    nested = _hook(world, "myrepo")
    nested.mkdir()
    _write(nested / "m.py", "# mine\n")
    git(nested, "init", "-q")
    _upstream(world, "# version two\n")
    res = world.run("sync", "--target", "claude")
    _ok(res)
    assert (nested / ".git").is_dir()
    assert any("myrepo/.git" in line for line in res.out)


def test_a_git_repo_around_unchanged_files_holds_the_copy(world: Env) -> None:
    """The tree hash skips .git, so this copy still equals its ledger hash."""
    _install(world)
    hooks = _hook(world).parent
    git(hooks, "init", "-q")
    _upstream(world, "# version two\n")
    res = world.run("sync", "--target", "claude")
    _ok(res)
    assert (hooks / ".git").is_dir()
    assert any("hooks not updated" in line and ".git: a git repo" in line for line in res.out)


def test_a_version_that_never_reached_this_history_is_not_an_edit(world: Env) -> None:
    """A sync on a branch places bytes that a squash merge then leaves out of the main history."""
    _install(world)
    _write(_hook(world, "mine.py"), "# mine\n")
    _write(_source(world), "# work in progress\n")
    _ok(world.run("sync", "--target", "claude"))
    assert _hook(world).read_text() == "# work in progress\n"
    _upstream(world, "# version two\n")
    _ok(world.run("sync", "--target", "claude"))
    assert _hook(world).read_text() == "# version two\n"
    assert _hook(world, "mine.py").is_file()


def test_a_link_inside_the_copy_holds_it(world: Env) -> None:
    _install(world)
    target = world.work / "mine.py"
    _write(target, "# mine\n")
    link = _hook(world, "mine.py")
    try:
        os.symlink(target, link)
    except OSError:
        pytest.skip("host cannot create symlinks")
    _upstream(world, "# version two\n")
    _ok(world.run("sync", "--target", "claude"))
    assert link.is_symlink()


def test_the_warning_names_the_dir_to_move_when_a_profile_splits_the_hooks(
    world: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Moving one hook aside does not help: the whole old copy is what stays."""
    _install(world)
    _write(_hook(world, "mine.py"), "# mine\n")
    prof = world.work / "profile.yaml"
    prof.write_text("disabled:\n  hooks:\n    - h3.py\n", encoding="utf-8")
    monkeypatch.setenv("VEXJOY_INSTALL_PROFILE", str(prof))
    _write(_source(world, "run.log"), "ignored\n")
    (world.repo / ".git" / "info" / "exclude").write_text("*.log\n", encoding="utf-8")
    res = world.run("sync", "--target", "claude")
    assert not any("hooks not updated" in line for line in res.out), "the source has not changed yet"
    _upstream(world, "# version two\n")
    hooks = _hook(world).parent
    res = world.run("sync", "--target", "claude")
    _ok(res)
    assert any(f"hooks not updated: {hooks}: " in line for line in res.out)
    hooks.rename(hooks.with_name("hooks-mine"))
    res = world.run("apply", "--target", "claude", "--mode", "copy")
    _ok(res)
    assert not any("hooks not updated" in line for line in res.err)
    assert _hook(world).read_text() == "# version two\n" and not _hook(world, "h3.py").exists()


def test_many_changed_copies_need_one_history_walk(world: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """The session sync is killed after 18 s, so its cost must not grow with the number of changed copies."""
    _install(world)
    for name in ("alpha", "beta", "gamma", "delta"):
        with (world.skills("claude") / name / "SKILL.md").open("ab") as fh:
            fh.write(b"edited\n")
    walks: list[tuple[str, ...]] = []
    real = gitutil._git

    def counted(root: Path, *args: str, timeout: float = 60, **kw) -> str | None:
        if args[0] == "log":
            walks.append(args)
        return real(root, *args, timeout=timeout, **kw)

    monkeypatch.setattr(gitutil, "_git", counted)
    _ok(world.run("sync", "--target", "claude"))
    assert len(walks) == 1


def test_an_added_file_alone_needs_no_history_walk(world: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    _install(world)
    _write(_hook(world, "mine.py"), "# mine\n")
    monkeypatch.setattr(gitutil, "path_history", lambda *_a: pytest.fail("walked history"))
    res = world.run("sync", "--target", "claude")
    _ok(res)
    assert not any("engine error" in line for line in res.err)


def test_history_ignores_the_git_dir_a_git_hook_exports(world: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Git sets GIT_DIR when post-merge runs in a linked worktree."""
    with monkeypatch.context() as hook_env:
        hook_env.setenv("GIT_DIR", str(world.work / "nowhere"))
        history = gitutil.path_history(world.repo / "hooks")
    assert history is not None and "h1.py" in history
