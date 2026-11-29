"""Tests for manage-accounts.py — covers _upsert_managed_block, cmd_add, cmd_list."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "manage-accounts.py"
SPEC = importlib.util.spec_from_file_location("manage_accounts", SCRIPT)
ma = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ma)


@pytest.fixture(autouse=True)
def _fake_default_config(tmp_path, monkeypatch):
    """Point ~/.claude at a temp dir so no test links to the real one."""
    default = tmp_path / "dot-claude"
    for entry in ma.SHARED_ENTRIES:
        (default / entry).mkdir(parents=True)
    monkeypatch.setattr(ma, "DEFAULT_CONFIG", default)
    return default


# ---------------------------------------------------------------------------
# _upsert_managed_block
# ---------------------------------------------------------------------------

HEADER = "# managed-start"
FOOTER = "# managed-end"


def test_upsert_inserts_into_empty_file(tmp_path):
    f = tmp_path / "config.fish"
    block = f"{HEADER}\nfunction c1\nend\n{FOOTER}\n"
    changed = ma._upsert_managed_block(f, block, HEADER, FOOTER)
    assert changed
    assert "function c1" in f.read_text()


def test_upsert_replaces_existing_block(tmp_path):
    f = tmp_path / "config.fish"
    f.write_text(f"# existing\n{HEADER}\nfunction c1\nend\n{FOOTER}\n# after\n", encoding="utf-8")
    new_block = f"{HEADER}\nfunction c1\nend\nfunction c2\nend\n{FOOTER}\n"
    changed = ma._upsert_managed_block(f, new_block, HEADER, FOOTER)
    assert changed
    content = f.read_text()
    assert "function c2" in content
    assert "# existing" in content
    assert "# after" in content


def test_upsert_returns_false_when_unchanged(tmp_path):
    f = tmp_path / "config.fish"
    block = f"{HEADER}\nfunction c1\nend\n{FOOTER}\n"
    f.write_text(block, encoding="utf-8")
    changed = ma._upsert_managed_block(f, block, HEADER, FOOTER)
    assert not changed


def test_upsert_appends_when_only_header_present(tmp_path):
    """Partial marker (header only, footer missing) → safe append, not corruption."""
    f = tmp_path / "config.fish"
    f.write_text(f"# existing\n{HEADER}\n# orphaned\n", encoding="utf-8")
    block = f"{HEADER}\nfunction c1\nend\n{FOOTER}\n"
    changed = ma._upsert_managed_block(f, block, HEADER, FOOTER)
    assert changed
    content = f.read_text()
    # Original content preserved; new block appended
    assert "# existing" in content
    assert f"{HEADER}\nfunction c1\nend\n{FOOTER}" in content


def test_upsert_appends_when_footer_before_header(tmp_path):
    """Corrupted order (footer before header) → safe append."""
    f = tmp_path / "config.fish"
    f.write_text(f"{FOOTER}\n{HEADER}\n", encoding="utf-8")
    block = f"{HEADER}\nfunction c1\nend\n{FOOTER}\n"
    changed = ma._upsert_managed_block(f, block, HEADER, FOOTER)
    assert changed


def test_upsert_replaces_block_when_earlier_unrelated_footer_precedes_header(tmp_path):
    """An earlier unrelated footer line must not prevent replacing our managed block."""
    f = tmp_path / "config.fish"
    f.write_text(f"# other tool\n{FOOTER}\n{HEADER}\nold\n{FOOTER}\n# after\n", encoding="utf-8")
    block = f"{HEADER}\nnew\n{FOOTER}\n"
    changed = ma._upsert_managed_block(f, block, HEADER, FOOTER)
    assert changed
    content = f.read_text(encoding="utf-8")
    assert content == f"# other tool\n{FOOTER}\n{HEADER}\nnew\n{FOOTER}\n# after\n"
    assert content.count(HEADER) == 1


def test_upsert_creates_parent_dirs(tmp_path):
    f = tmp_path / "deep" / "nested" / "config.fish"
    block = f"{HEADER}\nstuff\n{FOOTER}\n"
    ma._upsert_managed_block(f, block, HEADER, FOOTER)
    assert f.exists()


# ---------------------------------------------------------------------------
# cmd_add
# ---------------------------------------------------------------------------


def _make_args(**kwargs):
    """Build a minimal Namespace for testing."""
    import argparse

    return argparse.Namespace(**kwargs)


def test_cmd_add_creates_account(tmp_path, monkeypatch):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path)
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts.json")
    # Prevent auto install-aliases from touching the real shell config
    monkeypatch.setattr(ma, "_do_install_aliases", lambda *_a, **_kw: 0)

    rc = ma.cmd_add(_make_args(name="work", alias="cwork"))
    assert rc == 0
    registry = json.loads((tmp_path / "accounts.json").read_text())
    assert "work" in registry
    assert registry["work"]["alias"] == "cwork"
    assert (tmp_path / "work").is_dir()


def test_cmd_add_rejects_duplicate_name(tmp_path, monkeypatch):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path)
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts.json")
    monkeypatch.setattr(ma, "_do_install_aliases", lambda *_a, **_kw: 0)

    ma.cmd_add(_make_args(name="work", alias="c1"))
    rc = ma.cmd_add(_make_args(name="work", alias="c2"))
    assert rc == 1


def test_cmd_add_rejects_duplicate_alias(tmp_path, monkeypatch):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path)
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts.json")
    monkeypatch.setattr(ma, "_do_install_aliases", lambda *_a, **_kw: 0)

    ma.cmd_add(_make_args(name="work", alias="c1"))
    rc = ma.cmd_add(_make_args(name="personal", alias="c1"))
    assert rc == 1


def test_cmd_add_rejects_invalid_names(tmp_path, monkeypatch):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path)
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts.json")
    monkeypatch.setattr(ma, "_do_install_aliases", lambda *_a, **_kw: 0)

    for bad in ("", "foo/bar", ".hidden"):
        rc = ma.cmd_add(_make_args(name=bad, alias=None))
        assert rc == 1


def test_cmd_add_auto_assigns_alias(tmp_path, monkeypatch):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path)
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts.json")
    monkeypatch.setattr(ma, "_do_install_aliases", lambda *_a, **_kw: 0)

    ma.cmd_add(_make_args(name="work", alias=None))
    ma.cmd_add(_make_args(name="personal", alias=None))
    registry = json.loads((tmp_path / "accounts.json").read_text())
    aliases = {v["alias"] for v in registry.values()}
    assert aliases == {"c1", "c2"}


# ---------------------------------------------------------------------------
# cmd_list
# ---------------------------------------------------------------------------


def test_cmd_list_shows_default_account(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path)
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts.json")

    ma.cmd_list(_make_args())
    out = capsys.readouterr().out
    assert "(default)" in out
    assert "No managed accounts" in out


def test_cmd_list_shows_managed_accounts(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path)
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts.json")
    monkeypatch.setattr(ma, "_do_install_aliases", lambda *_a, **_kw: 0)

    (tmp_path / "work").mkdir()
    (tmp_path / "accounts.json").write_text(
        json.dumps({"work": {"alias": "cwork", "config_dir": str(tmp_path / "work")}}),
        encoding="utf-8",
    )

    ma.cmd_list(_make_args())
    out = capsys.readouterr().out
    assert "cwork" in out
    assert "work" in out
    assert "(default)" in out


def test_cmd_list_flags_missing_config_dir(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path)
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts.json")

    (tmp_path / "accounts.json").write_text(
        json.dumps({"ghost": {"alias": "c1", "config_dir": str(tmp_path / "ghost")}}),
        encoding="utf-8",
    )

    ma.cmd_list(_make_args())
    out = capsys.readouterr().out
    assert "missing" in out


# ---------------------------------------------------------------------------
# cmd_check
# ---------------------------------------------------------------------------


def test_cmd_check_passes_when_credentials_present(tmp_path, monkeypatch):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path)
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts.json")

    cfg = tmp_path / "work"
    cfg.mkdir()
    (cfg / "credentials.json").write_text("{}", encoding="utf-8")
    ma._link_shared(cfg)
    (tmp_path / "accounts.json").write_text(
        json.dumps({"work": {"alias": "cwork", "config_dir": str(cfg)}}),
        encoding="utf-8",
    )

    rc = ma.cmd_check(_make_args())
    assert rc == 0


def test_cmd_check_fails_when_credentials_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path)
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts.json")

    cfg = tmp_path / "work"
    cfg.mkdir()
    (tmp_path / "accounts.json").write_text(
        json.dumps({"work": {"alias": "cwork", "config_dir": str(cfg)}}),
        encoding="utf-8",
    )

    rc = ma.cmd_check(_make_args())
    assert rc == 1


def test_cmd_check_fails_when_dir_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path)
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts.json")

    (tmp_path / "accounts.json").write_text(
        json.dumps({"ghost": {"alias": "c1", "config_dir": str(tmp_path / "ghost")}}),
        encoding="utf-8",
    )

    rc = ma.cmd_check(_make_args())
    assert rc == 1


# ---------------------------------------------------------------------------
# _fish_alias_block / _bash_alias_block
# ---------------------------------------------------------------------------


def test_fish_alias_block_uses_set_lx():
    accounts = {"work": {"alias": "cwork", "config_dir": "/tmp/work"}}
    block = ma._fish_alias_block(accounts)
    assert "set -lx CLAUDE_CONFIG_DIR" in block
    assert "function cwork" in block
    assert 'claude --dangerously-skip-permissions --chrome --remote-control --system-prompt="." $argv' in block


def test_bash_alias_block_inlines_env():
    accounts = {"work": {"alias": "cwork", "config_dir": "/tmp/work"}}
    block = ma._bash_alias_block(accounts)
    assert "alias cwork=" in block
    assert "CLAUDE_CONFIG_DIR" in block
    assert 'claude --dangerously-skip-permissions --chrome --remote-control --system-prompt="."' in block


_TWO = {
    "max1": {"alias": "cm1", "config_dir": "/tmp/max1"},
    "max2": {"alias": "cm2", "config_dir": "/tmp/max2"},
}


@pytest.mark.parametrize("builder", ["_fish_alias_block", "_bash_alias_block"])
def test_every_alias_has_chrome_flag(builder):
    block = getattr(ma, builder)(_TWO)
    claude_lines = [ln for ln in block.splitlines() if "claude --" in ln]
    assert len(claude_lines) == 3  # cm0 + two accounts
    assert all("--chrome" in ln for ln in claude_lines)


@pytest.mark.parametrize("builder", ["_fish_alias_block", "_bash_alias_block"])
def test_cm0_clears_config_dir_and_never_sets_it(builder):
    block = getattr(ma, builder)(_TWO)
    cm0 = next(ln for ln in block.splitlines() if "cm0" in ln)
    if builder == "_fish_alias_block":
        body = block.split("function cm0\n")[1].split("end\n")[0]
    else:
        body = cm0
    assert "env -u CLAUDE_CONFIG_DIR claude" in body
    assert "CLAUDE_CONFIG_DIR=" not in body
    assert "set -lx" not in body
    assert "--chrome" in body


@pytest.mark.parametrize("builder", ["_fish_alias_block", "_bash_alias_block"])
def test_cm0_present_with_no_accounts(builder):
    assert "cm0" in getattr(ma, builder)({})


def test_existing_aliases_keep_config_dir():
    fish = ma._fish_alias_block(_TWO)
    assert 'set -lx CLAUDE_CONFIG_DIR "/tmp/max1"' in fish
    assert fish.count("set -lx CLAUDE_CONFIG_DIR") == 2
    bash = ma._bash_alias_block(_TWO)
    assert 'alias cm2=\'CLAUDE_CONFIG_DIR="/tmp/max2" claude ' in bash


def test_cmd_add_rejects_reserved_cm0_alias(tmp_path, monkeypatch):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path / "acc")
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "acc" / "accounts.json")
    assert ma.cmd_add(_make_args(name="x", alias="cm0")) == 1


# ---------------------------------------------------------------------------
# Integration: add → check alias in block
# ---------------------------------------------------------------------------


def test_add_then_install_aliases_dry_run(tmp_path, monkeypatch):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path)
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts.json")
    captured = []
    monkeypatch.setattr(ma, "_do_install_aliases", lambda shell, dry_run: captured.append((shell, dry_run)) or 0)

    ma.cmd_add(_make_args(name="work", alias="cwork"))
    assert len(captured) == 1
    assert captured[0][1] is False  # dry_run=False on auto-install


# ---------------------------------------------------------------------------
# _link_shared / cmd_link
# ---------------------------------------------------------------------------


def test_cmd_add_links_shared_dirs(tmp_path, monkeypatch, _fake_default_config):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path)
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts.json")
    monkeypatch.setattr(ma, "_do_install_aliases", lambda *_a, **_kw: 0)

    assert ma.cmd_add(_make_args(name="work", alias="c1")) == 0
    for entry in ma.SHARED_ENTRIES:
        link = tmp_path / "work" / entry
        assert link.is_symlink()
        assert link.resolve() == (_fake_default_config / entry).resolve()


def test_link_shared_replaces_empty_dir_and_is_idempotent(tmp_path):
    cfg = tmp_path / "acct"
    (cfg / "skills").mkdir(parents=True)
    assert ma._link_shared(cfg) == []
    assert (cfg / "skills").is_symlink()
    assert ma._link_shared(cfg) == []


def test_link_shared_merges_synced_skills(tmp_path, _fake_default_config):
    """skills/synced/<uuid>/ written by Claude Code moves into the shared dir."""
    cfg = tmp_path / "acct"
    (cfg / "skills" / "synced" / "uuid-b" / "pdf").mkdir(parents=True)
    (_fake_default_config / "skills" / "synced" / "uuid-a").mkdir(parents=True)
    assert ma._link_shared(cfg) == []
    assert (cfg / "skills").is_symlink()
    assert (_fake_default_config / "skills" / "synced" / "uuid-a").is_dir()
    assert (_fake_default_config / "skills" / "synced" / "uuid-b" / "pdf").is_dir()


def test_link_shared_keeps_conflicting_entries(tmp_path, _fake_default_config):
    cfg = tmp_path / "acct"
    (cfg / "skills").mkdir(parents=True)
    (cfg / "skills" / "mine").write_text("account copy", encoding="utf-8")
    (_fake_default_config / "skills" / "mine").write_text("shared copy", encoding="utf-8")
    problems = ma._link_shared(cfg)
    assert len(problems) == 1 and "conflict" in problems[0]
    assert (cfg / "skills" / "mine").read_text() == "account copy"
    assert (cfg / "agents").is_symlink()


def test_cmd_link_all_accounts_and_check(tmp_path, monkeypatch):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path)
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts.json")
    reg = {}
    for name in ("max1", "max2"):
        cfg = tmp_path / name
        cfg.mkdir()
        (cfg / "credentials.json").write_text("{}", encoding="utf-8")
        reg[name] = {"alias": f"c{name[-1]}", "config_dir": str(cfg)}
    (tmp_path / "accounts.json").write_text(json.dumps(reg), encoding="utf-8")

    assert ma.cmd_check(_make_args()) == 1
    assert ma.cmd_link(_make_args(name=None)) == 0
    assert ma.cmd_check(_make_args()) == 0
    assert ma.cmd_link(_make_args(name="nope")) == 1


# ---------------------------------------------------------------------------
# _is_safe_ident / name and alias validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_name",
    ["has space", "semi;colon", "dollar$(cmd)", "single'quote", "1startsdigit"],
    ids=["space", "semicolon", "dollar-subshell", "single-quote", "leading-digit"],
)
def test_cmd_add_rejects_unsafe_names(tmp_path, monkeypatch, bad_name):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path)
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts.json")
    monkeypatch.setattr(ma, "_do_install_aliases", lambda *_a, **_kw: 0)

    rc = ma.cmd_add(_make_args(name=bad_name, alias=None))
    assert rc == 1
    reg_file = tmp_path / "accounts.json"
    assert not reg_file.exists() or bad_name not in json.loads(reg_file.read_text())


@pytest.mark.parametrize(
    "bad_alias",
    ["back`tick", "single'quote"],
    ids=["backtick", "single-quote"],
)
def test_cmd_add_rejects_unsafe_aliases(tmp_path, monkeypatch, bad_alias):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path)
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts.json")
    monkeypatch.setattr(ma, "_do_install_aliases", lambda *_a, **_kw: 0)

    rc = ma.cmd_add(_make_args(name="ok", alias=bad_alias))
    assert rc == 1


@pytest.mark.parametrize("good_name", ["work-2", "team_b"])
def test_cmd_add_accepts_safe_names(tmp_path, monkeypatch, good_name):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path)
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts.json")
    monkeypatch.setattr(ma, "_do_install_aliases", lambda *_a, **_kw: 0)

    rc = ma.cmd_add(_make_args(name=good_name, alias="cm9"))
    assert rc == 0
    reg = json.loads((tmp_path / "accounts.json").read_text())
    assert good_name in reg


def test_cmd_add_accepts_safe_alias(tmp_path, monkeypatch):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path)
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts.json")
    monkeypatch.setattr(ma, "_do_install_aliases", lambda *_a, **_kw: 0)

    rc = ma.cmd_add(_make_args(name="work", alias="cm9"))
    assert rc == 0
    reg = json.loads((tmp_path / "accounts.json").read_text())
    assert reg["work"]["alias"] == "cm9"


# ---------------------------------------------------------------------------
# _shell_safe_entry: alias writers skip unsafe stored entries
# ---------------------------------------------------------------------------


def _unsafe_registry(safe_alias: str, safe_cfg: str) -> dict:
    """Build a registry with one safe and one unsafe entry."""
    return {
        "good": {"alias": safe_alias, "config_dir": safe_cfg},
        "bad": {"alias": "semi;colon", "config_dir": "/tmp/bad"},
    }


@pytest.mark.parametrize("builder", ["_fish_alias_block", "_bash_alias_block"])
def test_alias_writer_skips_unsafe_alias(builder, capsys):
    reg = _unsafe_registry("cg", "/tmp/good")
    block = getattr(ma, builder)(reg)
    assert "cg" in block
    assert "semi;colon" not in block
    assert "warning:" in capsys.readouterr().err


@pytest.mark.parametrize("builder", ["_fish_alias_block", "_bash_alias_block"])
def test_alias_writer_skips_unsafe_config_dir(builder, capsys):
    reg = {
        "good": {"alias": "cg", "config_dir": "/tmp/good"},
        "bad": {"alias": "cb", "config_dir": '/tmp/bad"quote'},
    }
    block = getattr(ma, builder)(reg)
    assert "cg" in block
    assert "cb" not in block
    assert "warning:" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# cmd_remove, empty-accounts alias refresh, symlink checks, atomic save, EXDEV
# ---------------------------------------------------------------------------


def test_cmd_remove_last_account_clears_stale_alias_to_cm0_only(tmp_path, monkeypatch):
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: fake_home))
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path / "accounts")
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts" / "accounts.json")

    assert ma.cmd_add(_make_args(name="work", alias="cwork")) == 0
    bashrc = fake_home / ".bashrc"
    assert "alias cwork=" in bashrc.read_text(encoding="utf-8")
    assert "alias cm0=" in bashrc.read_text(encoding="utf-8")

    assert ma.cmd_remove(_make_args(name="work")) == 0
    updated = bashrc.read_text(encoding="utf-8")
    assert "alias cwork=" not in updated
    assert "alias cm0=" in updated


def test_install_aliases_empty_accounts_leaves_missing_rc_alone(tmp_path, monkeypatch):
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: fake_home))
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path / "accounts")
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts" / "accounts.json")

    assert ma._do_install_aliases(shell="bash", dry_run=False) == 0
    assert not (fake_home / ".bashrc").exists()


def test_cmd_check_rejects_dangling_and_wrong_target_symlinks(tmp_path, monkeypatch, _fake_default_config):
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", tmp_path)
    monkeypatch.setattr(ma, "REGISTRY", tmp_path / "accounts.json")

    cfg = tmp_path / "work"
    cfg.mkdir()
    (cfg / "credentials.json").write_text("{}", encoding="utf-8")
    ma._link_shared(cfg)
    (tmp_path / "accounts.json").write_text(
        json.dumps({"work": {"alias": "cwork", "config_dir": str(cfg)}}),
        encoding="utf-8",
    )
    assert ma.cmd_check(_make_args()) == 0

    # Replace skills symlink with a dangling symlink
    (cfg / "skills").unlink()
    (cfg / "skills").symlink_to(tmp_path / "does-not-exist")
    assert ma.cmd_check(_make_args()) == 1

    # Replace skills symlink with a valid dir at the WRONG location
    wrong_dir = tmp_path / "wrong-skills"
    wrong_dir.mkdir()
    (cfg / "skills").unlink()
    (cfg / "skills").symlink_to(wrong_dir)
    assert ma.cmd_check(_make_args()) == 1


def test_save_registry_sets_owner_only_permissions(tmp_path, monkeypatch):
    import os
    import stat

    accounts_root = tmp_path / "acc"
    reg_file = accounts_root / "accounts.json"
    monkeypatch.setattr(ma, "ACCOUNTS_ROOT", accounts_root)
    monkeypatch.setattr(ma, "REGISTRY", reg_file)

    ma.save_registry({"work": {"alias": "c1", "config_dir": str(accounts_root / "work")}})
    assert json.loads(reg_file.read_text(encoding="utf-8"))["work"]["alias"] == "c1"
    if os.name != "nt":
        assert stat.S_IMODE(accounts_root.stat().st_mode) == 0o700
        assert stat.S_IMODE(reg_file.stat().st_mode) == 0o600


def test_merge_into_falls_back_to_shutil_move_on_exdev(tmp_path, monkeypatch):
    import errno

    dest = tmp_path / "dest"
    src = tmp_path / "src"
    dest.mkdir()
    src.mkdir()
    (dest / "item.txt").write_text("payload", encoding="utf-8")

    def raise_exdev(self, target):
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(Path, "rename", raise_exdev)
    ma._merge_into(dest, src)
    assert not (dest / "item.txt").exists()
    assert (src / "item.txt").read_text(encoding="utf-8") == "payload"
