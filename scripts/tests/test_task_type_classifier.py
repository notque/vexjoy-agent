"""Tests for scripts/task-type-classifier.py."""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "task-type-classifier.py"
ARTIFACT_UTILS_SCRIPT = REPO_ROOT / "scripts" / "artifact-utils.py"

_SPEC = importlib.util.spec_from_file_location("task_type_classifier", SCRIPT)
assert _SPEC and _SPEC.loader
ttc = importlib.util.module_from_spec(_SPEC)
sys.modules["task_type_classifier"] = ttc
_SPEC.loader.exec_module(ttc)

_AU_SPEC = importlib.util.spec_from_file_location("artifact_utils_for_ttc", ARTIFACT_UTILS_SCRIPT)
assert _AU_SPEC and _AU_SPEC.loader
au = importlib.util.module_from_spec(_AU_SPEC)
sys.modules["artifact_utils_for_ttc"] = au
_AU_SPEC.loader.exec_module(au)


# ---------------------------------------------------------------------------
# Word-boundary keyword matching
# ---------------------------------------------------------------------------


class TestWordBoundaryClassification:
    def test_latest_does_not_match_test(self) -> None:
        res = ttc.classify_request("fetch the latest release notes")
        assert "test" not in res.keywords_matched
        assert res.task_type == ttc.DEFAULT_TASK_TYPE
        assert res.confidence == 0.0

    def test_fixture_does_not_match_fix(self) -> None:
        res = ttc.classify_request("load fixture snapshots from disk")
        assert "fix" not in res.keywords_matched
        assert res.task_type == ttc.DEFAULT_TASK_TYPE

    def test_upgrade_does_not_match_grade(self) -> None:
        res = ttc.classify_request("upgrade database driver")
        assert res.task_type == "migration"
        assert res.keywords_matched == ["upgrade"]

    def test_exact_keywords_and_multiword_phrases_match(self) -> None:
        res = ttc.classify_request("debug failing endpoint and find root cause")
        assert res.task_type == "debugging"
        assert set(res.keywords_matched) == {"debug", "failing", "root cause"}

    def test_testing_matches_whole_word_test(self) -> None:
        res = ttc.classify_request("add unit test coverage")
        assert res.task_type == "testing"
        assert set(res.keywords_matched) == {"test", "coverage"}


# ---------------------------------------------------------------------------
# Catalog loading & overlap checking
# ---------------------------------------------------------------------------


class TestCatalogSupport:
    def test_load_catalog_list_payload(self, tmp_path: Path) -> None:
        cat_file = tmp_path / "catalog.json"
        cat_file.write_text(
            json.dumps({"pipelines": [{"name": "alpha", "triggers": ["review my article"]}]}),
            encoding="utf-8",
        )
        entries = ttc.load_catalog(cat_file)
        assert len(entries) == 1
        assert entries[0].name == "alpha"
        assert entries[0].keywords == ["review my article"]

    def test_load_catalog_dict_payload(self, tmp_path: Path) -> None:
        cat_file = tmp_path / "index.json"
        cat_file.write_text(
            json.dumps({"pipelines": {"beta": {"triggers": ["deploy cluster", "scale service"]}}}),
            encoding="utf-8",
        )
        entries = ttc.load_catalog(cat_file)
        assert len(entries) == 1
        assert entries[0].name == "beta"
        assert entries[0].keywords == ["deploy cluster", "scale service"]

    def test_loads_real_repo_catalog_and_pipeline_index(self) -> None:
        catalog_path = (
            REPO_ROOT
            / "skills"
            / "process"
            / "workflow"
            / "references"
            / "auto-pipeline"
            / "references"
            / "pipeline-catalog.json"
        )
        index_path = REPO_ROOT / "skills" / "process" / "workflow" / "references" / "pipeline-index.json"
        cat_entries = ttc.load_catalog(catalog_path)
        idx_entries = ttc.load_catalog(index_path)
        assert len(cat_entries) > 0
        assert len(idx_entries) > 0

    @pytest.mark.parametrize("bad_json", ['"just a string"', "42", '{"pipelines": 123}', "{broken"])
    def test_load_catalog_rejects_invalid_shapes(self, tmp_path: Path, bad_json: str) -> None:
        cat_file = tmp_path / "bad.json"
        cat_file.write_text(bad_json, encoding="utf-8")
        with pytest.raises(SystemExit) as exc:
            ttc.load_catalog(cat_file)
        assert exc.value.code == 2

    def test_check_catalog_overlap_handles_punctuation(self) -> None:
        catalog = [ttc.CatalogEntry(name="article-eval", keywords=["evaluate article", "review my article"])]
        matched = ttc.check_catalog_overlap("Can you review my article, please?!", catalog)
        assert matched == "article-eval"

    def test_check_catalog_overlap_returns_none_below_threshold(self) -> None:
        catalog = [ttc.CatalogEntry(name="article-eval", keywords=["evaluate article", "voice authenticity"])]
        assert ttc.check_catalog_overlap("deploy kubernetes cluster", catalog) is None


# ---------------------------------------------------------------------------
# Canonical chains validate cleanly through artifact-utils.py
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("task_type", sorted(ttc.CANONICAL_CHAINS))
def test_every_canonical_chain_passes_artifact_utils_validate_chain(tmp_path: Path, task_type: str) -> None:
    chain = ttc.CANONICAL_CHAINS[task_type]
    spec = []
    for step_name in chain:
        family = au._resolve_family_for_step(step_name)
        assert family is not None, f"{task_type}: unknown step {step_name}"
        compat = au.TYPE_COMPAT[family]
        assert compat.produces is not None, f"{task_type}: step {step_name} has dynamic schema"
        spec.append({"step": step_name, "schema": compat.produces})

    spec_file = tmp_path / f"{task_type}-chain.json"
    spec_file.write_text(json.dumps(spec), encoding="utf-8")
    rc = au.validate_chain(argparse.Namespace(pipeline_spec=str(spec_file)))
    assert rc == 0, f"canonical chain for {task_type} failed validate-chain: {chain}"
