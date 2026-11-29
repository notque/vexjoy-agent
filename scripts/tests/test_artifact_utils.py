"""Tests for scripts/artifact-utils.py."""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "artifact-utils.py"
_SPEC = importlib.util.spec_from_file_location("artifact_utils", SCRIPT)
assert _SPEC and _SPEC.loader
au = importlib.util.module_from_spec(_SPEC)
sys.modules["artifact_utils"] = au
_SPEC.loader.exec_module(au)


def _create_args(**overrides) -> argparse.Namespace:
    defaults = {
        "schema": "research-artifact",
        "step": "RESEARCH",
        "phase": 1,
        "status": "complete",
        "outputs": ["content.md"],
        "verdict": None,
        "metrics": None,
        "inputs": None,
        "files_changed": None,
        "ttl": None,
        "tags": None,
        "error": None,
        "parent": None,
    }
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


def _valid_manifest(**overrides) -> dict:
    data = {
        "schema": "research-artifact",
        "step": "RESEARCH",
        "phase": 1,
        "status": "complete",
        "outputs": ["content.md"],
        "timestamp": "2026-11-29T12:00:00Z",
    }
    data.update(overrides)
    return data


def _write_json(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# create-manifest
# ---------------------------------------------------------------------------


class TestCreateManifest:
    def test_valid_manifest_round_trips_through_validate(self, tmp_path: Path, capsys) -> None:
        rc = au.create_manifest(
            _create_args(
                schema="verdict",
                step="VALIDATE",
                verdict="PASS",
                metrics='{"score": 0.95}',
                ttl="24h",
                tags=["ci"],
            )
        )
        assert rc == 0
        manifest = json.loads(capsys.readouterr().out)
        assert manifest["schema"] == "verdict"
        assert manifest["verdict"] == "PASS"
        assert manifest["metrics"] == {"score": 0.95}

        manifest_file = _write_json(tmp_path / "manifest.json", manifest)
        assert au.validate_manifest(argparse.Namespace(manifest_file=str(manifest_file))) == 0

    def test_rejects_negative_phase(self, capsys) -> None:
        rc = au.create_manifest(_create_args(phase=-1))
        assert rc == 2
        assert "non-negative" in capsys.readouterr().err

    def test_rejects_invalid_ttl(self, capsys) -> None:
        rc = au.create_manifest(_create_args(ttl="forever"))
        assert rc == 2
        assert "invalid ttl" in capsys.readouterr().err

    def test_rejects_non_dict_metrics(self, capsys) -> None:
        rc = au.create_manifest(_create_args(metrics="[1, 2, 3]"))
        assert rc == 2
        assert "metrics must be an object" in capsys.readouterr().err

    def test_rejects_incomplete_error_object(self, capsys) -> None:
        rc = au.create_manifest(_create_args(error='{"type": "io"}'))
        assert rc == 2
        err = capsys.readouterr().err
        assert "message" in err
        assert "recoverable" in err

    def test_accepts_complete_error_object(self, capsys) -> None:
        rc = au.create_manifest(
            _create_args(
                status="failed",
                error='{"type": "io", "message": "disk full", "recoverable": true}',
            )
        )
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert out["error"]["recoverable"] is True


# ---------------------------------------------------------------------------
# validate-manifest
# ---------------------------------------------------------------------------


class TestValidateManifest:
    @pytest.mark.parametrize("bad_phase", [True, False])
    def test_rejects_bool_phase(self, bad_phase: bool) -> None:
        res = au._validate_manifest_data(_valid_manifest(phase=bad_phase))
        assert not res.valid
        assert any("phase" in e and "bool" in e for e in res.errors)

    def test_rejects_non_integer_float_and_negative_phase(self) -> None:
        assert not au._validate_manifest_data(_valid_manifest(phase=1.5)).valid
        assert not au._validate_manifest_data(_valid_manifest(phase=-2)).valid
        assert au._validate_manifest_data(_valid_manifest(phase=0)).valid

    def test_missing_file_returns_2(self, tmp_path: Path) -> None:
        rc = au.validate_manifest(argparse.Namespace(manifest_file=str(tmp_path / "missing.json")))
        assert rc == 2

    def test_directory_path_returns_2(self, tmp_path: Path) -> None:
        rc = au.validate_manifest(argparse.Namespace(manifest_file=str(tmp_path)))
        assert rc == 2

    def test_invalid_utf8_returns_2(self, tmp_path: Path) -> None:
        bad = tmp_path / "bad.json"
        bad.write_bytes(b"\xff\xfe\xfd")
        rc = au.validate_manifest(argparse.Namespace(manifest_file=str(bad)))
        assert rc == 2

    def test_invalid_json_returns_1(self, tmp_path: Path) -> None:
        bad = tmp_path / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        rc = au.validate_manifest(argparse.Namespace(manifest_file=str(bad)))
        assert rc == 1


# ---------------------------------------------------------------------------
# validate-chain & STEP_FAMILIES
# ---------------------------------------------------------------------------


class TestValidateChain:
    def test_valid_generation_chain_passes(self, tmp_path: Path) -> None:
        spec = _write_json(
            tmp_path / "chain.json",
            [
                {"step": "ADR", "schema": "decision-record"},
                {"step": "RESEARCH", "schema": "research-artifact"},
                {"step": "COMPILE", "schema": "structured-corpus"},
                {"step": "GENERATE", "schema": "generation-artifact"},
                {"step": "VALIDATE", "schema": "verdict"},
                {"step": "OUTPUT", "schema": "pipeline-summary"},
            ],
        )
        assert au.validate_chain(argparse.Namespace(pipeline_spec=str(spec))) == 0

    def test_terminal_step_wrong_schema_rejected(self, tmp_path: Path, capsys) -> None:
        spec = _write_json(
            tmp_path / "bad-terminal.json",
            [
                {"step": "ADR", "schema": "decision-record"},
                {"step": "OUTPUT", "schema": "verdict"},
            ],
        )
        rc = au.validate_chain(argparse.Namespace(pipeline_spec=str(spec)))
        assert rc == 1
        assert "pipeline-summary" in capsys.readouterr().err

    def test_transparent_step_wrong_declared_schema_rejected(self, tmp_path: Path, capsys) -> None:
        spec = _write_json(
            tmp_path / "bad-transparent.json",
            [
                {"step": "ADR", "schema": "decision-record"},
                {"step": "PLAN", "schema": "decision-record"},
                {"step": "EXECUTE", "schema": "execution-report"},
                {"step": "VALIDATE", "schema": "generation-artifact"},
                {"step": "OUTPUT", "schema": "pipeline-summary"},
            ],
        )
        rc = au.validate_chain(argparse.Namespace(pipeline_spec=str(spec)))
        assert rc == 1
        assert "verdict" in capsys.readouterr().err

    def test_execute_validate_refine_passes(self, tmp_path: Path) -> None:
        """REFINE after transparent VALIDATE can consume VALIDATE's verdict schema."""
        spec = _write_json(
            tmp_path / "exec-val-refine.json",
            [
                {"step": "ADR", "schema": "decision-record"},
                {"step": "PLAN", "schema": "decision-record"},
                {"step": "EXECUTE", "schema": "execution-report"},
                {"step": "VALIDATE", "schema": "verdict"},
                {"step": "REFINE", "schema": "generation-artifact"},
                {"step": "OUTPUT", "schema": "pipeline-summary"},
            ],
        )
        assert au.validate_chain(argparse.Namespace(pipeline_spec=str(spec))) == 0

    def test_transparent_guard_passes_primary_flow_to_execute(self, tmp_path: Path) -> None:
        spec = _write_json(
            tmp_path / "guard-pass.json",
            [
                {"step": "ADR", "schema": "decision-record"},
                {"step": "PLAN", "schema": "decision-record"},
                {"step": "GUARD", "schema": "safety-record"},
                {"step": "EXECUTE", "schema": "execution-report"},
                {"step": "VALIDATE", "schema": "verdict"},
                {"step": "OUTPUT", "schema": "pipeline-summary"},
            ],
        )
        assert au.validate_chain(argparse.Namespace(pipeline_spec=str(spec))) == 0

    def test_incompatible_consumer_after_transparent_step_rejected(self, tmp_path: Path) -> None:
        """GENERATE consumes structured-corpus/decision-record, not research-artifact or verdict."""
        spec = _write_json(
            tmp_path / "bad-after-transparent.json",
            [
                {"step": "ADR", "schema": "decision-record"},
                {"step": "RESEARCH", "schema": "research-artifact"},
                {"step": "VALIDATE", "schema": "verdict"},
                {"step": "GENERATE", "schema": "generation-artifact"},
                {"step": "OUTPUT", "schema": "pipeline-summary"},
            ],
        )
        assert au.validate_chain(argparse.Namespace(pipeline_spec=str(spec))) == 1

    def test_step_families_synced_with_step_menu(self) -> None:
        assert au._resolve_family_for_step("RANK") == "comparison-evaluation"
        assert au._resolve_family_for_step("RETRY") == "orchestration"
        assert au._resolve_family_for_step("NORMALIZE") == "structuring"
        assert au._resolve_family_for_step("EXTRACT") == "structuring"

    def test_directory_and_invalid_utf8_return_2(self, tmp_path: Path) -> None:
        assert au.validate_chain(argparse.Namespace(pipeline_spec=str(tmp_path))) == 2
        bad = tmp_path / "bad.json"
        bad.write_bytes(b"\x80\x81")
        assert au.validate_chain(argparse.Namespace(pipeline_spec=str(bad))) == 2
