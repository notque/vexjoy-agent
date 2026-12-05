"""Unit tests for scripts/generate-agy-plugin.py."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "generate-agy-plugin.py"

spec = importlib.util.spec_from_file_location("generate_agy_plugin", SCRIPT_PATH)
assert spec is not None and spec.loader is not None
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def _make_fake_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "hooks").mkdir(parents=True)
    (repo / "skills" / "meta" / "do").mkdir(parents=True)
    (repo / "skills" / "shared-patterns").mkdir(parents=True)
    (repo / "skills" / "kb").mkdir(parents=True)
    (repo / "skills" / "voice-shared").mkdir(parents=True)

    (repo / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
    (repo / "scripts" / "agy-hooks-allowlist.txt").write_text(
        "SessionStart: session_init.py failure=open\n",
        encoding="utf-8",
    )
    (repo / "skills" / "meta" / "do" / "SKILL.md").write_text("# do\n", encoding="utf-8")
    (repo / "skills" / "shared-patterns" / "note.md").write_text("helper\n", encoding="utf-8")
    return repo


def test_discover_public_skills_excludes_support_dirs(tmp_path: Path) -> None:
    repo = _make_fake_repo(tmp_path)
    skills = mod.discover_public_skills(repo / "skills")
    names = [name for name, _ in skills]
    assert names == ["meta/do"]


def test_generate_plugin_copy_and_check(tmp_path: Path) -> None:
    repo = _make_fake_repo(tmp_path)
    dest = tmp_path / "plugins"

    ok, _ = mod.generate_plugin(dest=dest, mode="copy", repo_root=repo)
    assert ok

    plugin_dir = dest / "vexjoy-agent"
    assert (plugin_dir / "plugin.json").is_file()
    plugin_data = json.loads((plugin_dir / "plugin.json").read_text(encoding="utf-8"))
    assert plugin_data["name"] == "vexjoy-agent"

    assert (plugin_dir / "hooks.json").is_file()
    assert (plugin_dir / "rules" / "AGENTS.md").read_text(encoding="utf-8") == "# Agents\n"
    assert (plugin_dir / "skills" / "meta" / "do" / "SKILL.md").is_file()
    assert not (plugin_dir / "skills" / "shared-patterns").exists()

    sidecar = json.loads((plugin_dir / "sidecars" / "auto-dream" / "sidecar.json").read_text(encoding="utf-8"))
    assert sidecar["builtin"] == "schedule"
    assert "agentapi new-conversation" in sidecar["action"]["command"]

    ok_check, msgs = mod.generate_plugin(dest=dest, check=True, repo_root=repo)
    assert ok_check, msgs


def test_generate_plugin_symlink_and_dry_run(tmp_path: Path) -> None:
    repo = _make_fake_repo(tmp_path)
    dest = tmp_path / "plugins"

    ok_dry, msgs_dry = mod.generate_plugin(dest=dest, dry_run=True, repo_root=repo)
    assert ok_dry
    assert any("[dry-run]" in m for m in msgs_dry)
    assert not (dest / "vexjoy-agent").exists()

    ok_sym, _ = mod.generate_plugin(dest=dest, mode="symlink", repo_root=repo)
    assert ok_sym
    skill_link = dest / "vexjoy-agent" / "skills" / "meta" / "do"
    assert skill_link.is_symlink()
