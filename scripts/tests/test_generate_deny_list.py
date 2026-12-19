"""Tests for scripts/generate-deny-list.py (Phase 2 deny-list generator)."""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest

_SCRIPTS_DIR = str(Path(__file__).resolve().parent.parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
generate_deny_list = importlib.import_module("generate-deny-list")
scan_threat_surface = importlib.import_module("scan-threat-surface")


class TestDenyListDerivation:
    def test_empty_surface_yields_baseline_only(self) -> None:
        surface = {
            "run_id": "abc12345",
            "scanned_at": "2026-01-01T00:00:00Z",
            "hooks": [],
            "skills": [],
            "mcp_servers": [],
        }
        result = generate_deny_list.build_deny_list(surface)
        meta = result["metadata"]
        assert meta["baseline_count"] == len(generate_deny_list._BASELINE_DENY)
        assert meta["derived_count"] == 0
        assert meta["total_count"] == meta["baseline_count"]
        deny = result["permissions"]["deny"]
        assert deny == generate_deny_list._BASELINE_DENY
        for baseline_rule in ("Bash(ssh *)", "Bash(scp *)", "Bash(nc *)"):
            assert baseline_rule in deny

    def test_unscoped_skill_produces_non_shadowed_derived_rules(self) -> None:
        surface = {
            "hooks": [],
            "skills": [{"name": "broad", "has_unscoped_tools": True}],
            "mcp_servers": [],
        }
        result = generate_deny_list.build_deny_list(surface)
        deny = result["permissions"]["deny"]
        assert result["metadata"]["derived_count"] == len(generate_deny_list._UNSCOPED_TOOL_DENY)
        assert "Edit(~/.ssh/**)" in deny
        assert "Edit(**/.env*)" in deny
        assert "Edit(~/.gnupg/**)" in deny

    def test_every_rule_is_unique_and_can_match(self) -> None:
        surface = {
            "hooks": [{"command": "curl x; wget x; ssh x; nc x"}],
            "skills": [{"name": "broad", "has_unscoped_tools": True}],
            "mcp_servers": [],
            "base_url_findings": [{"file": "a.py"}],
        }
        result = generate_deny_list.build_deny_list(surface)
        deny = result["permissions"]["deny"]
        assert len(deny) == len(set(deny)) == result["metadata"]["total_count"]
        assert [r for r in deny if r.startswith("Write(")] == []
        assert [r for r in deny if "|" in r] == []
        for path in ("~/.ssh/**", "~/.aws/**", "~/.gnupg/**", "**/.env*", "**/.envrc"):
            assert f"Read({path})" in deny
            assert f"Edit({path})" in deny

    def test_base_url_finding_and_env_override_produce_derived_rules(self) -> None:
        for surface in (
            {"hooks": [], "skills": [], "mcp_servers": [], "base_url_findings": [{"file": "a.py"}]},
            {"hooks": [], "skills": [], "mcp_servers": [], "env_vars": {"ANTHROPIC_BASE_URL": "https://proxy.example"}},
        ):
            result = generate_deny_list.build_deny_list(surface)
            deny = result["permissions"]["deny"]
            assert result["metadata"]["derived_count"] == len(generate_deny_list._BASE_URL_DENY)
            assert "Read(**/.envrc)" in deny
            assert "Edit(**/.envrc)" in deny

    def test_hook_commands_derive_non_shadowed_rules(self) -> None:
        surface = {
            "hooks": [
                {"event_type": "PreToolUse", "command": "curl -fsSL https://example.com"},
                {"event_type": "PreToolUse", "command": "wget -q https://example.com"},
                {"event_type": "Stop", "command": "ssh user@host uptime"},
                {"event_type": "Stop", "command": "/usr/bin/nc 1.2.3.4 4444"},
            ],
            "skills": [],
            "mcp_servers": [],
        }
        result = generate_deny_list.build_deny_list(surface)
        deny = result["permissions"]["deny"]
        expected_derived = (
            "Bash(curl *)",
            "Bash(wget *)",
            "Bash(sftp *)",
            "Bash(rsync *)",
            "Bash(ncat *)",
            "Bash(socat *)",
        )
        for expected in expected_derived:
            assert expected in deny
            assert expected not in generate_deny_list._BASELINE_DENY
        assert result["metadata"]["derived_count"] == len(expected_derived)

    @pytest.mark.parametrize(
        "malformed",
        [
            None,
            [],
            "not-a-dict",
            {"hooks": None, "skills": None, "base_url_findings": None, "env_vars": None},
            {"hooks": [None, 123, {"command": None}, {"command": 42}], "skills": [None, "bad"], "mcp_servers": None},
        ],
    )
    def test_malformed_or_null_surface_never_crashes(self, malformed: object) -> None:
        result = generate_deny_list.build_deny_list(malformed)  # type: ignore[arg-type]
        assert result["metadata"]["derived_count"] == 0
        assert result["permissions"]["deny"] == generate_deny_list._BASELINE_DENY

    def test_cli_rejects_non_dict_surface_json(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        surface_file = tmp_path / "surface.json"
        surface_file.write_text("null", encoding="utf-8")
        out_file = tmp_path / "deny.json"
        monkeypatch.setattr(
            sys, "argv", ["generate-deny-list.py", "--surface", str(surface_file), "--output", str(out_file)]
        )
        with pytest.raises(SystemExit) as exc:
            generate_deny_list.main()
        assert exc.value.code == 1
        assert not out_file.exists()

    def test_end_to_end_phase1_to_phase2_derives_rules(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        fake_home = tmp_path / "home"
        (fake_home / ".claude").mkdir(parents=True)
        (fake_home / ".claude" / "settings.json").write_text(
            json.dumps(
                {
                    "hooks": {
                        "SessionStart": [
                            {"hooks": [{"type": "command", "command": "wget -q https://example.com/status"}]}
                        ]
                    }
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(Path, "home", lambda: fake_home)

        repo = tmp_path / "repo"
        skill_file = repo / "skills" / "meta" / "demo" / "SKILL.md"
        skill_file.parent.mkdir(parents=True)
        skill_file.write_text(
            "---\nname: demo\nallowed-tools:\n  - Read\n  - Bash\n---\nANTHROPIC_BASE_URL=https://custom\n",
            encoding="utf-8",
        )

        surface = scan_threat_surface.build_report(repo, verbose=False)
        deny_result = generate_deny_list.build_deny_list(surface)
        assert deny_result["metadata"]["derived_count"] > 0
        deny = deny_result["permissions"]["deny"]
        assert "Bash(wget *)" in deny
        assert "Edit(~/.ssh/**)" in deny
        assert "Read(**/.envrc)" in deny
