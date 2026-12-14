"""Config paths in judge_calibration resolve ~, absolute, and config-relative forms."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))


def _load():
    name = "judge_calibration"
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def jc():
    pytest.importorskip("PIL")
    return _load()


def test_tilde_expands_to_home(jc, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert jc._resolve(Path("/elsewhere"), "~/shots/a.png") == str(tmp_path / "shots" / "a.png")


def test_absolute_path_is_kept(jc, tmp_path):
    p = tmp_path / "b.png"
    assert jc._resolve(Path("/elsewhere"), str(p)) == str(p)


def test_relative_path_resolves_against_config_dir(jc, tmp_path):
    assert jc._resolve(tmp_path, "c.png") == str((tmp_path / "c.png").resolve())
