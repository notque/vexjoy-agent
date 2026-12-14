"""Entry point for ``python3 -m vexinstall``."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _drop_cwd_from_path() -> None:
    """Drop the caller's cwd from the front of ``sys.path``, as ``python3 -P`` does (3.11+ only).

    ``-m`` puts the cwd first, so a cwd holding its own ``scripts/``, ``lib/`` or ``yaml.py``
    shadows the modules the engine and its index generators import. The package itself is
    already loaded; keep the cwd only when it is this package's scripts dir.
    """
    scripts = os.path.realpath(Path(__file__).resolve().parent.parent)
    cwd = os.path.realpath(os.getcwd())
    if cwd == scripts:
        return
    if sys.path and (sys.path[0] in ("", ".") or os.path.realpath(sys.path[0]) == cwd):
        del sys.path[0]


_drop_cwd_from_path()

from .cli import main  # imports must follow the sys.path fix

if __name__ == "__main__":
    sys.exit(main())
