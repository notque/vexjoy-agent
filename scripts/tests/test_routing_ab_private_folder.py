"""The routing A/B tools keep their cases and results in a private folder, outside the repo."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("script", ["jev-eval.py", "routing-ab-test.py"])
@pytest.mark.parametrize("chosen", [True, False])
def test_the_folder_is_the_chosen_one_or_the_home_default(
    script: str, chosen: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    if chosen:
        monkeypatch.setenv("VEXJOY_ROUTING_AB", str(tmp_path / "mine"))
    else:
        monkeypatch.delenv("VEXJOY_ROUTING_AB", raising=False)
    spec = importlib.util.spec_from_file_location("private_folder_probe", SCRIPTS / script)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "private_folder_probe", mod)
    spec.loader.exec_module(mod)
    assert (tmp_path / "mine" if chosen else tmp_path / "home/.local/share/vexjoy/routing-ab") == mod.PRIVATE
