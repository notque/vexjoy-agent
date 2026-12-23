"""A copy that holds only older repo versions is outdated, not user-edited (vexinstall.stale)."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

from scripts.tests.vexinstall_support import Env, commit_all, git, gitutil, world

# The support module puts scripts/ on sys.path.
stale = importlib.import_module("vexinstall.stale")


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


def test_no_history_keeps_the_copy_and_says_why(world: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Git missing, slow, or not a repo: the copy stays."""
    _install(world)
    _drift_to_known_version(world)
    monkeypatch.setattr(gitutil, "path_history", lambda *_a: None)
    res = world.run("sync", "--target", "claude")
    _ok(res)
    warning = next(line for line in res.out if "hooks not updated" in line)
    assert "no git history" in warning and "user-edited" not in warning
    assert _hook(world).read_text() == "# version two\n"


def test_a_version_of_another_file_is_an_edit(world: Env) -> None:
    _install(world)
    _write(_hook(world), _source(world, "h2.py").read_text())
    state = stale.inspect(_hook(world).parent, world.repo / "hooks", None)
    assert state is not None and state.edited == ("h1.py",)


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
