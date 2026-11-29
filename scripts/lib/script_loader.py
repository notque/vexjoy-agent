"""Shared dynamic loader for hyphenated and standalone Python scripts."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType


def load_script_module(path: Path | str, name: str, *, cache: bool = True) -> ModuleType:
    """Load a Python script at *path* as a module named *name*.

    Validates that ``spec`` and ``spec.loader`` are present, registers the
    module in ``sys.modules[name]`` before executing it (required by
    ``dataclasses`` and forward annotations), and restores ``sys.modules`` if
    execution fails.

    Args:
        path: Filesystem path to the ``.py`` script.
        name: Module name to register in ``sys.modules``.
        cache: When ``True`` (default), return ``sys.modules[name]`` if
            already loaded from the same path. When ``False``, always reload
            from *path*.

    Raises:
        ImportError: If *path* does not exist or cannot produce a valid module
            spec and loader.
    """
    script_path = Path(path)
    if cache and name in sys.modules:
        cached = sys.modules[name]
        cached_file = getattr(cached, "__file__", None)
        if cached_file is None:
            return cached
        try:
            if Path(cached_file).resolve() == script_path.resolve():
                return cached
        except OSError:
            pass

    if not script_path.is_file():
        raise ImportError(f"Cannot load script module {name!r}: file not found: {script_path}")

    spec = importlib.util.spec_from_file_location(name, script_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load script module {name!r}: invalid spec for {script_path}")

    module = importlib.util.module_from_spec(spec)
    previous = sys.modules.get(name)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        if previous is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = previous
        raise
    return module
