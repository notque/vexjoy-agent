"""Tests for scripts/rules-compiler.py."""

from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "rules-compiler.py"
_SPEC = importlib.util.spec_from_file_location("rules_compiler", SCRIPT)
assert _SPEC and _SPEC.loader
rc_mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(rc_mod)


# ---------------------------------------------------------------------------
# Contradiction detection
# ---------------------------------------------------------------------------


class TestValidateRules:
    def test_no_semicolons_does_not_self_contradict(self) -> None:
        rules = [
            {
                "name": "omit-semis",
                "category": "style",
                "rule": "Use no semicolons at the end of TypeScript statements.",
                "repos_observed": ["repo-a", "repo-b"],
            }
        ]
        issues = rc_mod.validate_rules(rules)
        assert issues == []

    def test_real_semicolon_contradiction_detected(self) -> None:
        rules = [
            {
                "name": "omit-semis",
                "category": "style",
                "rule": "Use no semicolons in frontend files.",
                "repos_observed": ["repo-a"],
            },
            {
                "name": "require-semis",
                "category": "style",
                "rule": "Always terminate statements with semicolons.",
                "repos_observed": ["repo-b"],
            },
        ]
        issues = rc_mod.validate_rules(rules)
        assert any(i["issue"] == "contradiction" for i in issues)

    def test_camelcase_vs_snakecase_contradiction_detected(self) -> None:
        rules = [
            {
                "name": "camel",
                "category": "naming",
                "rule": "Use camelCase for all local variables.",
                "repos_observed": ["repo-a"],
            },
            {
                "name": "snake",
                "category": "naming",
                "rule": "Use snake_case for all local variables.",
                "repos_observed": ["repo-b"],
            },
        ]
        issues = rc_mod.validate_rules(rules)
        assert any(i["issue"] == "contradiction" for i in issues)


# ---------------------------------------------------------------------------
# cmd_compile
# ---------------------------------------------------------------------------


class TestCmdCompile:
    def test_missing_input_dir_exits_1(self, tmp_path: Path, capsys) -> None:
        rc = rc_mod.cmd_compile(
            argparse.Namespace(
                input_dir=str(tmp_path / "does-not-exist"),
                output=str(tmp_path / "out.json"),
            )
        )
        assert rc == 1
        assert "ERROR" in capsys.readouterr().err

    def test_compiles_dedupes_scores_and_writes_utf8(self, tmp_path: Path, capsys) -> None:
        in_dir = tmp_path / "in"
        in_dir.mkdir()
        (in_dir / "repos.json").write_text(
            json.dumps({"username": "alice", "repos_fetched": 4}),
            encoding="utf-8",
        )
        (in_dir / "files-1.json").write_text(json.dumps({"files_sampled": 12}), encoding="utf-8")
        (in_dir / "pr-reviews.json").write_text(json.dumps({"reviews_fetched": 7}), encoding="utf-8")
        (in_dir / "patterns.json").write_text(
            json.dumps(
                {
                    "rules": [
                        {
                            "name": "r1",
                            "category": "style",
                            "rule": "Use no semicolons — keep code clean.",
                            "repos_observed": ["a", "b", "c"],
                            "review_signals": 2,
                        },
                        {
                            "name": "r1-dup",
                            "category": "style",
                            "rule": "Use no semicolons — keep code clean.",
                            "repos_observed": ["a"],
                        },
                        {
                            "name": "r2",
                            "category": "testing",
                            "rule": "Write targeted unit tests for every fix.",
                            "repos_observed": ["a"],
                        },
                    ]
                }
            ),
            encoding="utf-8",
        )
        out_file = tmp_path / "compiled.json"
        rc = rc_mod.cmd_compile(argparse.Namespace(input_dir=str(in_dir), output=str(out_file)))
        assert rc == 0
        compiled = json.loads(out_file.read_text(encoding="utf-8"))
        assert compiled["username"] == "alice"
        assert compiled["metadata"] == {"repos_analyzed": 4, "files_sampled": 12, "reviews_mined": 7}
        assert compiled["total_rules"] == 2
        assert compiled["rules"][0]["name"] == "r1"
        assert compiled["rules"][0]["confidence"] == "high"
        assert compiled["rules"][1]["confidence"] == "low"

    @pytest.mark.parametrize("bad_patterns", ["{broken", '"string"', '{"rules": "not-a-list"}', "[123]"])
    def test_invalid_patterns_json_exits_1(self, tmp_path: Path, bad_patterns: str) -> None:
        in_dir = tmp_path / "in"
        in_dir.mkdir()
        (in_dir / "patterns.json").write_text(bad_patterns, encoding="utf-8")
        rc = rc_mod.cmd_compile(argparse.Namespace(input_dir=str(in_dir), output=str(tmp_path / "out.json")))
        assert rc == 1


# ---------------------------------------------------------------------------
# cmd_validate & cmd_format
# ---------------------------------------------------------------------------


class TestCmdValidateAndFormat:
    def test_validate_passes_and_rejects_corrupt_json(self, tmp_path: Path, capsys) -> None:
        in_dir = tmp_path / "in"
        in_dir.mkdir()
        (in_dir / "compiled-rules.json").write_text(
            json.dumps(
                {
                    "rules": [
                        {
                            "name": "good",
                            "category": "testing",
                            "rule": "Write deterministic tests without sleep.",
                            "repos_observed": ["r1"],
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        out_file = tmp_path / "report.json"
        rc = rc_mod.cmd_validate(argparse.Namespace(input_dir=str(in_dir), output=str(out_file)))
        assert rc == 0
        report = json.loads(out_file.read_text(encoding="utf-8"))
        assert report["verdict"] == "PASS"

        (in_dir / "compiled-rules.json").write_text("{corrupt", encoding="utf-8")
        assert rc_mod.cmd_validate(argparse.Namespace(input_dir=str(in_dir), output=None)) == 1

    def test_format_writes_utf8_outputs_and_guards_non_dict(self, tmp_path: Path) -> None:
        compiled = tmp_path / "compiled.json"
        compiled.write_text(
            json.dumps(
                {
                    "username": "alice",
                    "metadata": {"repos_analyzed": 2, "files_sampled": 5, "reviews_mined": 1},
                    "rules": [
                        {
                            "name": "utf8-rule",
                            "category": "style",
                            "confidence": "high",
                            "rule": "Use em-dash — sparingly in docs.",
                            "repos_observed": ["r1", "r2"],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        out_md = tmp_path / "rules.md"
        out_json = tmp_path / "rules.json"
        rc = rc_mod.cmd_format(
            argparse.Namespace(input=str(compiled), output_md=str(out_md), output_json=str(out_json))
        )
        assert rc == 0
        assert "utf8-rule" in out_md.read_text(encoding="utf-8")
        assert json.loads(out_json.read_text(encoding="utf-8"))["total_rules"] == 1

        bad = tmp_path / "bad.json"
        bad.write_text("[]", encoding="utf-8")
        assert rc_mod.cmd_format(argparse.Namespace(input=str(bad), output_md=None, output_json=None)) == 1
