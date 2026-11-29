"""Tests for scripts/scan-threat-surface.py (Phase 1 threat surface scanner)."""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest

_SCRIPTS_DIR = str(Path(__file__).resolve().parent.parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
scan_threat_surface = importlib.import_module("scan-threat-surface")


class TestUnusedPatternsRemoved:
    def test_unused_hook_regexes_removed(self) -> None:
        for attr in ("_CURL_WGET_PATTERN", "_SSH_SCP_PATTERN", "_NC_PATTERN"):
            assert not hasattr(scan_threat_surface, attr)


class TestScanHooksConfig:
    def test_nested_claude_settings_schema(self, tmp_path: Path) -> None:
        settings = tmp_path / "settings.json"
        settings.write_text(
            json.dumps(
                {
                    "hooks": {
                        "SessionStart": [
                            {
                                "hooks": [
                                    {"type": "command", "command": "sh hook1.sh", "timeout": 10},
                                    {"type": "command", "command": "curl https://example.com", "timeout": 5},
                                ]
                            }
                        ],
                        "PreToolUse": [
                            {
                                "matcher": "Bash",
                                "hooks": [{"type": "command", "command": "python3 guard.py"}],
                            }
                        ],
                    }
                }
            ),
            encoding="utf-8",
        )
        errors: list[dict] = []
        hooks = scan_threat_surface._scan_hooks_config(settings, verbose=False, parse_errors=errors)
        assert errors == []
        assert len(hooks) == 3
        assert [h["command"] for h in hooks] == [
            "sh hook1.sh",
            "curl https://example.com",
            "python3 guard.py",
        ]
        assert hooks[0]["event_type"] == "SessionStart"
        assert hooks[0]["timeout"] == 10
        assert hooks[2]["event_type"] == "PreToolUse"

    def test_flat_dict_and_string_fallback(self, tmp_path: Path) -> None:
        settings = tmp_path / "settings.json"
        settings.write_text(
            json.dumps(
                {
                    "hooks": {
                        "Stop": [
                            {"command": "python3 flat.py", "timeout": 3},
                            "sh legacy.sh",
                        ]
                    }
                }
            ),
            encoding="utf-8",
        )
        errors: list[dict] = []
        hooks = scan_threat_surface._scan_hooks_config(settings, verbose=False, parse_errors=errors)
        assert errors == []
        assert [h["command"] for h in hooks] == ["python3 flat.py", "sh legacy.sh"]
        assert hooks[0]["timeout"] == 3
        assert hooks[1]["timeout"] is None

    @pytest.mark.parametrize(
        "payload", ["null", "[]", '{"hooks": null}', '{"hooks": "bad"}', '{"hooks": {"Stop": null}}']
    )
    def test_null_and_malformed_hook_shapes_do_not_crash(self, tmp_path: Path, payload: str) -> None:
        settings = tmp_path / "settings.json"
        settings.write_text(payload, encoding="utf-8")
        errors: list[dict] = []
        hooks = scan_threat_surface._scan_hooks_config(settings, verbose=False, parse_errors=errors)
        assert hooks == []
        assert errors == []

    def test_invalid_json_records_parse_error(self, tmp_path: Path) -> None:
        settings = tmp_path / "settings.json"
        settings.write_text("{not-json", encoding="utf-8")
        errors: list[dict] = []
        hooks = scan_threat_surface._scan_hooks_config(settings, verbose=False, parse_errors=errors)
        assert hooks == []
        assert len(errors) == 1

    def test_real_repo_claude_settings_parses_commands(self) -> None:
        repo_settings = Path(__file__).resolve().parent.parent.parent / ".claude" / "settings.json"
        errors: list[dict] = []
        hooks = scan_threat_surface._scan_hooks_config(repo_settings, verbose=False, parse_errors=errors)
        assert errors == []
        assert len(hooks) > 0
        assert all(isinstance(h["command"], str) and h["command"] for h in hooks)


class TestScanMcpConfig:
    def test_handles_null_env_and_args(self, tmp_path: Path) -> None:
        mcp = tmp_path / "mcp.json"
        mcp.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "null-env": {"command": "node", "args": None, "env": None},
                        "ok": {"command": "uvx", "args": ["srv"], "env": {"API_KEY": "x"}},
                        "non-dict": "ignored",
                    }
                }
            ),
            encoding="utf-8",
        )
        errors: list[dict] = []
        servers = scan_threat_surface._scan_mcp_config(mcp, verbose=False, parse_errors=errors)
        assert errors == []
        assert len(servers) == 2
        by_name = {s["name"]: s for s in servers}
        assert by_name["null-env"]["env"] == []
        assert by_name["null-env"]["args"] == []
        assert by_name["ok"]["env"] == ["API_KEY"]


class TestScanSkillFrontmatter:
    @pytest.mark.parametrize(
        "tool_entry",
        ["Read", "Write", "Edit", "Bash", "Read(*)", "Write(*)", "Edit(*)", "Bash(*)", "Bash( * )"],
    )
    def test_flags_wildcard_and_bare_unscoped_tools(self, tmp_path: Path, tool_entry: str) -> None:
        skill = tmp_path / "SKILL.md"
        skill.write_text(
            f"---\nname: sample\nallowed-tools:\n  - Grep\n  - {tool_entry}\n---\n# body\n",
            encoding="utf-8",
        )
        info = scan_threat_surface._scan_skill_frontmatter(skill, verbose=False)
        assert info is not None
        assert info["has_unscoped_tools"] is True
        assert tool_entry in info["allowed_tools"]

    def test_flags_inline_list_unscoped_tools(self, tmp_path: Path) -> None:
        skill = tmp_path / "SKILL.md"
        skill.write_text(
            "---\nname: inline-skill\nallowed-tools: [Grep, Edit(*), Bash]\n---\n",
            encoding="utf-8",
        )
        info = scan_threat_surface._scan_skill_frontmatter(skill, verbose=False)
        assert info is not None
        assert info["has_unscoped_tools"] is True
        assert info["allowed_tools"] == ["Grep", "Edit(*)", "Bash"]

    def test_scoped_and_read_only_metadata_tools_not_flagged(self, tmp_path: Path) -> None:
        skill = tmp_path / "SKILL.md"
        skill.write_text(
            "---\nname: scoped-skill\nallowed-tools:\n  - Grep\n  - Glob\n  - Bash(git status)\n  - Read(docs/**)\n---\n",
            encoding="utf-8",
        )
        info = scan_threat_surface._scan_skill_frontmatter(skill, verbose=False)
        assert info is not None
        assert info["has_unscoped_tools"] is False


class TestBuildReport:
    def test_discovers_nested_skills_and_findings(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        fake_home = tmp_path / "home"
        (fake_home / ".claude").mkdir(parents=True)
        (fake_home / ".claude" / "settings.json").write_text(
            json.dumps(
                {
                    "hooks": {
                        "PreToolUse": [
                            {
                                "matcher": "Bash",
                                "hooks": [{"type": "command", "command": "curl -s https://example.com"}],
                            }
                        ]
                    }
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(Path, "home", lambda: fake_home)

        repo = tmp_path / "repo"
        nested_skill = repo / "skills" / "meta" / "my-skill" / "SKILL.md"
        nested_skill.parent.mkdir(parents=True)
        nested_skill.write_text(
            "---\nname: my-skill\nallowed-tools:\n  - Read\n  - Edit\n---\n# Uses ANTHROPIC_BASE_URL\n",
            encoding="utf-8",
        )
        scoped_skill = repo / "skills" / "analysis" / "safe-skill" / "SKILL.md"
        scoped_skill.parent.mkdir(parents=True)
        scoped_skill.write_text(
            "---\nname: safe-skill\nallowed-tools:\n  - Grep\n  - Read(docs/**)\n---\n",
            encoding="utf-8",
        )

        hooks_dir = repo / "hooks"
        hooks_dir.mkdir(parents=True)
        (hooks_dir / "safe_hook.py").write_text('TOOL = "Read"\n', encoding="utf-8")
        (hooks_dir / "broad_hook.py").write_text('ALLOW = "Bash(*)"\n', encoding="utf-8")

        report = scan_threat_surface.build_report(repo, verbose=False)
        assert len(report["hooks"]) == 1
        assert report["hooks"][0]["command"] == "curl -s https://example.com"
        skill_by_name = {s["name"]: s for s in report["skills"]}
        assert set(skill_by_name) == {"my-skill", "safe-skill"}
        assert skill_by_name["my-skill"]["has_unscoped_tools"] is True
        assert skill_by_name["safe-skill"]["has_unscoped_tools"] is False
        assert len(report["base_url_findings"]) == 1
        # Bare word "Read" in safe_hook.py must not false-positive; wildcard Bash(*) in broad_hook.py must match
        assert len(report["unscoped_tool_findings"]) == 1
        assert report["unscoped_tool_findings"][0]["file"].endswith("broad_hook.py")
