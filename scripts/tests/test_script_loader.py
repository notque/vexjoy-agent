"""Tests for scripts/lib/script_loader.load_script_module."""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.lib.script_loader import load_script_module


@pytest.fixture
def mod_name():
    """Return a unique module name and clean it from sys.modules after the test."""
    names: list[str] = []

    def _alloc(base: str) -> str:
        name = f"_test_script_loader_{base}"
        names.append(name)
        sys.modules.pop(name, None)
        return name

    yield _alloc
    for name in names:
        sys.modules.pop(name, None)


class TestLoadScriptModule:
    """Unit and negative tests for load_script_module."""

    def test_loads_module_and_registers_sys_modules_before_exec(self, tmp_path: Path, mod_name) -> None:
        """Dataclasses with future annotations work because sys.modules[name] is set pre-exec."""
        script = tmp_path / "sample-script.py"
        script.write_text(
            "from __future__ import annotations\n"
            "import sys\n"
            "from dataclasses import dataclass\n"
            "REGISTERED_DURING_EXEC = __name__ in sys.modules\n"
            "@dataclass\n"
            "class Box:\n"
            "    value: int\n",
            encoding="utf-8",
        )
        name = mod_name("dataclass")
        mod = load_script_module(script, name)
        assert mod.REGISTERED_DURING_EXEC is True
        assert sys.modules[name] is mod
        assert mod.Box(42).value == 42

    def test_cache_true_returns_same_module_for_same_path(self, tmp_path: Path, mod_name) -> None:
        """Calling twice with cache=True and the same path does not re-execute."""
        script = tmp_path / "counter.py"
        script.write_text("TOKEN = object()\n", encoding="utf-8")
        name = mod_name("cached")
        first = load_script_module(script, name, cache=True)
        second = load_script_module(script, name, cache=True)
        assert first is second
        assert first.TOKEN is second.TOKEN

    def test_cache_false_reloads_module(self, tmp_path: Path, mod_name) -> None:
        """cache=False always re-executes the file."""
        script = tmp_path / "reloaded.py"
        script.write_text("TOKEN = object()\nVALUE = 1\n", encoding="utf-8")
        name = mod_name("nocache")
        first = load_script_module(script, name, cache=False)
        # Different length avoids .pyc (mtime, size) cache reuse within the same second.
        script.write_text("TOKEN = object()\nVALUE = 200\n", encoding="utf-8")
        second = load_script_module(script, name, cache=False)
        assert first is not second
        assert first.TOKEN is not second.TOKEN
        assert first.VALUE == 1
        assert second.VALUE == 200
        assert sys.modules[name] is second

    def test_cache_true_reloads_when_path_differs(self, tmp_path: Path, mod_name) -> None:
        """Same module name with a different file path loads the new path."""
        script_a = tmp_path / "a.py"
        script_b = tmp_path / "b.py"
        script_a.write_text("WHICH = 'a'\n", encoding="utf-8")
        script_b.write_text("WHICH = 'b'\n", encoding="utf-8")
        name = mod_name("diffpath")
        mod_a = load_script_module(script_a, name, cache=True)
        mod_b = load_script_module(script_b, name, cache=True)
        assert mod_a.WHICH == "a"
        assert mod_b.WHICH == "b"
        assert sys.modules[name] is mod_b

    def test_missing_file_raises_import_error(self, tmp_path: Path, mod_name) -> None:
        """Missing script file raises ImportError and leaves sys.modules clean."""
        name = mod_name("missing")
        with pytest.raises(ImportError, match="file not found"):
            load_script_module(tmp_path / "does-not-exist.py", name)
        assert name not in sys.modules

    def test_none_spec_raises_import_error(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mod_name) -> None:
        """None spec from spec_from_file_location raises ImportError."""
        script = tmp_path / "bad-spec.py"
        script.write_text("X = 1\n", encoding="utf-8")
        monkeypatch.setattr(importlib.util, "spec_from_file_location", lambda *_a, **_kw: None)
        name = mod_name("nonespec")
        with pytest.raises(ImportError, match="invalid spec"):
            load_script_module(script, name)
        assert name not in sys.modules

    def test_none_loader_raises_import_error(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mod_name) -> None:
        """Spec with loader=None raises ImportError."""
        script = tmp_path / "no-loader.py"
        script.write_text("X = 1\n", encoding="utf-8")
        fake_spec = types.SimpleNamespace(loader=None)
        monkeypatch.setattr(importlib.util, "spec_from_file_location", lambda *_a, **_kw: fake_spec)
        name = mod_name("noneloader")
        with pytest.raises(ImportError, match="invalid spec"):
            load_script_module(script, name)
        assert name not in sys.modules

    def test_exec_failure_cleans_up_sys_modules(self, tmp_path: Path, mod_name) -> None:
        """Exception during exec_module removes half-initialized module from sys.modules."""
        script = tmp_path / "boom.py"
        script.write_text("raise RuntimeError('boom during import')\n", encoding="utf-8")
        name = mod_name("boom")
        with pytest.raises(RuntimeError, match="boom during import"):
            load_script_module(script, name)
        assert name not in sys.modules

    def test_exec_failure_restores_previous_sys_modules_entry(self, tmp_path: Path, mod_name) -> None:
        """Failed reload restores any prior sys.modules entry instead of deleting it."""
        good = tmp_path / "good.py"
        bad = tmp_path / "bad.py"
        good.write_text("OK = True\n", encoding="utf-8")
        bad.write_text("raise ValueError('bad reload')\n", encoding="utf-8")
        name = mod_name("restore")
        prior = load_script_module(good, name)
        with pytest.raises(ValueError, match="bad reload"):
            load_script_module(bad, name, cache=False)
        assert sys.modules[name] is prior
