"""Tests for scripts/discover-agy-models.py."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from unittest.mock import MagicMock

SCRIPT = Path(__file__).resolve().parents[1] / "discover-agy-models.py"
_SPEC = importlib.util.spec_from_file_location("discover_agy_models", SCRIPT)
dam = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(dam)

SAMPLE_AGY_OUTPUT = (
    "\r⠋ Fetching available models...\r⠙ Fetching available models...\n"
    "gemini-4-neon-high             Gemini 4 Neon (High)\n"
    "gemini-4-neon-xhigh            Gemini 4 Neon (XHigh)\n"
    "gemini-4-carbon-medium         Gemini 4 Carbon (Medium)\n"
    "gemini-4-hydrogen-low          Gemini 4 Hydrogen (Low)\n"
    "gemini-pro-orchestrator-neon   Orchestrator (Neon)\n"
    "claude-opus-5-5-medium         Claude Opus 5.5 (Medium)\n"
)


def test_parse_agy_models_output_strips_spinner_and_classifies():
    models = dam.parse_agy_models_output(SAMPLE_AGY_OUTPUT)
    by_id = {m["id"]: m for m in models}
    assert by_id["gemini-4-neon-high"]["family"] == "neon"
    assert by_id["gemini-4-neon-xhigh"]["label"] == "Gemini 4 Neon (XHigh)"
    assert by_id["gemini-4-carbon-medium"]["family"] == "carbon"
    assert by_id["gemini-4-hydrogen-low"]["family"] == "hydrogen"
    assert by_id["gemini-pro-orchestrator-neon"]["family"] == "orchestrator"
    assert by_id["claude-opus-5-5-medium"]["family"] == "claude"


def test_discover_models_caches_and_reads_cache(tmp_path, monkeypatch):
    cache_file = tmp_path / "agy-models-cache.json"
    monkeypatch.setenv("VEXJOY_AGY_MODELS_CACHE", str(cache_file))
    proc = MagicMock(returncode=0, stdout=SAMPLE_AGY_OUTPUT)
    run_mock = MagicMock(return_value=proc)
    monkeypatch.setattr(dam.subprocess, "run", run_mock)

    src1, models1 = dam.discover_models_with_source(use_cache=True)
    assert src1 == "agy"
    assert len(models1) == 6
    assert cache_file.is_file()
    assert run_mock.call_count == 1

    src2, models2 = dam.discover_models_with_source(use_cache=True)
    assert src2 == "cache"
    assert models2 == models1
    assert run_mock.call_count == 1

    src3, _ = dam.discover_models_with_source(use_cache=True, refresh=True)
    assert src3 == "agy"
    assert run_mock.call_count == 2


def test_discover_models_falls_back_when_agy_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("VEXJOY_AGY_MODELS_CACHE", str(tmp_path / "missing.json"))
    monkeypatch.setattr(dam.subprocess, "run", MagicMock(side_effect=OSError("not found")))

    src, models = dam.discover_models_with_source(use_cache=False)
    assert src == "fallback"
    ids = {m["id"] for m in models}
    assert "gemini-4-neon-medium" in ids
    assert "gemini-pro-orchestrator-neon" in ids


def test_cli_outputs_valid_json(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("VEXJOY_AGY_MODELS_CACHE", str(tmp_path / "cache.json"))
    monkeypatch.setattr(dam.subprocess, "run", MagicMock(side_effect=OSError("no agy")))
    rc = dam.main(["--no-cache"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["source"] == "fallback"
    assert "neon" in payload["by_family"]
