"""Tests for scripts/validate-entrypoints.py: entry parity, command frontmatter, plugin manifests."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "validate-entrypoints.py"


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _plugin(root: Path, name: str = "demo", version: str = "1.0.0", market_version: str = "1.0.0") -> None:
    base = f"plugins/{name}"
    _write(root, f"{base}/.claude-plugin/plugin.json", json.dumps({"name": name, "version": version}))
    _write(
        root,
        f"{base}/.claude-plugin/marketplace.json",
        json.dumps({"name": name, "plugins": [{"name": name, "source": "./", "version": market_version}]}),
    )
    _write(root, f"{base}/hooks/hooks.json", json.dumps({"modules": ["./demo.mjs"]}))
    _write(root, f"{base}/hooks/demo.mjs", "export default {};\n")


def _good_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    _write(root, "AGENTS.md", "# Rules\n")
    _write(root, "CLAUDE.md", "# Claude Code\n\n@AGENTS.md\n")
    _write(root, "commands/do.md", '---\ndescription: "Route a request."\n---\n\n# /do\n')
    _plugin(root)
    return root


def _run(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root)],
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_good_repo_passes(tmp_path: Path) -> None:
    result = _run(_good_repo(tmp_path))
    assert result.returncode == 0, result.stdout + result.stderr


def test_claude_md_without_agents_import_fails(tmp_path: Path) -> None:
    root = _good_repo(tmp_path)
    _write(root, "CLAUDE.md", "# Claude Code\n\nRules live in AGENTS.md.\n\n```\n@AGENTS.md\n```\n")
    result = _run(root)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "CLAUDE.md: no `@AGENTS.md` import line" in result.stdout


def test_missing_agents_md_fails(tmp_path: Path) -> None:
    root = _good_repo(tmp_path)
    (root / "AGENTS.md").unlink()
    result = _run(root)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "AGENTS.md: missing or empty" in result.stdout
    assert "import `@AGENTS.md` does not resolve" in result.stdout


def test_unresolved_import_line_fails(tmp_path: Path) -> None:
    root = _good_repo(tmp_path)
    _write(root, "CLAUDE.md", "@AGENTS.md\n@docs/gone.md\n")
    result = _run(root)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "CLAUDE.md:2: import `@docs/gone.md`" in result.stdout


def test_gemini_md_must_import_agents_when_present(tmp_path: Path) -> None:
    root = _good_repo(tmp_path)
    _write(root, "GEMINI.md", "# Gemini\n")
    result = _run(root)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "GEMINI.md: no `@AGENTS.md` import line" in result.stdout

    _write(root, "GEMINI.md", "# Gemini\n\n@AGENTS.md\n")
    assert _run(root).returncode == 0


def test_command_without_description_fails(tmp_path: Path) -> None:
    root = _good_repo(tmp_path)
    _write(root, "commands/empty.md", '---\ndescription: ""\n---\n')
    _write(root, "commands/bare.md", "# /bare\n")
    _write(root, "commands/open.md", "---\ndescription: x\n")
    result = _run(root)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "commands/empty.md: frontmatter has no non-empty description" in result.stdout
    assert "commands/bare.md: no frontmatter" in result.stdout
    assert "commands/open.md: frontmatter never closes" in result.stdout


def test_plugin_version_drift_fails(tmp_path: Path) -> None:
    root = _good_repo(tmp_path)
    _plugin(root, version="1.1.0", market_version="1.0.0")
    result = _run(root)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "version '1.0.0' != plugin.json version '1.1.0'" in result.stdout


def test_plugin_name_mismatch_and_missing_module_fail(tmp_path: Path) -> None:
    root = _good_repo(tmp_path)
    _write(root, "plugins/demo/.claude-plugin/plugin.json", json.dumps({"name": "other", "version": "1.0.0"}))
    (root / "plugins/demo/hooks/demo.mjs").unlink()
    result = _run(root)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "name 'other' does not match directory 'demo'" in result.stdout
    assert "module './demo.mjs' does not resolve" in result.stdout


def test_wrong_case_module_fails_on_every_os(tmp_path: Path) -> None:
    root = _good_repo(tmp_path)
    (root / "plugins/demo/hooks/demo.mjs").rename(root / "plugins/demo/hooks/Demo.mjs")
    result = _run(root)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "module './demo.mjs' does not resolve" in result.stdout


def test_invalid_plugin_json_fails(tmp_path: Path) -> None:
    root = _good_repo(tmp_path)
    _write(root, "plugins/demo/.claude-plugin/plugin.json", "{not json")
    result = _run(root)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "plugin.json: invalid JSON" in result.stdout


def test_real_repo_passes() -> None:
    result = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
