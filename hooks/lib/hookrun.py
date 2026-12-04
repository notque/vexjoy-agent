"""Run a hook as ``__main__`` from cached bytecode: ``python hookrun.py <hook.py> [args...]``.

Python never caches bytecode for the script it runs as ``__main__``, so ``python hook.py``
recompiles the whole hook on every call. This launcher runs the hook through
``SourceFileLoader``, which reads and writes the normal ``__pycache__``, with the same
``__main__`` state a direct run gets: ``__name__``, ``__file__`` (absolute), ``__loader__``,
``__cached__`` (None), ``__builtins__`` (the module),
``__spec__`` (None), ``sys.argv`` (``[hook, args...]``), ``sys.path[0]`` (the hook's real
directory), and ``sys.modules["__main__"]``. Exit codes, ``SystemExit``, and tracebacks match a
direct run; launcher and importlib frames are dropped from tracebacks.

If the loader fails before the hook's code starts, the hook runs through ``runpy.run_path``.
An unwritable ``__pycache__`` only skips the cache write. ``pyrun.sh`` routes every ``.py``
target here; ``VEXJOY_HOOKRUN=off`` turns that off. Stdlib only and importable on python 3.8,
so the hook's own ``vexjoy-pyguard`` can still re-exec under 3.10+.
"""

from __future__ import annotations

import builtins
import os
import sys
import types


def _hook_tb(tb: types.TracebackType | None, path: str) -> types.TracebackType | None:
    """The traceback from the hook's first frame on, or None when the hook's code never ran."""
    while tb is not None and tb.tb_frame.f_code.co_filename != path:
        tb = tb.tb_next
    return tb


def main() -> None:
    if len(sys.argv) < 2:
        sys.stderr.write("usage: hookrun.py <hook.py> [args...]\n")
        sys.exit(1)
    hook = sys.argv[1]
    path = os.path.abspath(hook)
    del sys.argv[0]
    # python hook.py puts the hook's real directory first on sys.path (unless safe_path is set).
    if sys.path and not getattr(sys.flags, "safe_path", False):
        sys.path[0] = os.path.dirname(os.path.realpath(hook))

    mod = types.ModuleType("__main__")
    mod.__file__ = path
    mod.__cached__ = None  # type: ignore[attr-defined]
    mod.__spec__ = None
    mod.__package__ = None
    mod.__builtins__ = builtins  # type: ignore[attr-defined]
    try:
        from importlib.machinery import SourceFileLoader

        loader = SourceFileLoader("__main__", path)
        mod.__loader__ = loader
        sys.modules["__main__"] = mod
        loader.exec_module(mod)
    except (SystemExit, KeyboardInterrupt):
        raise
    except BaseException as exc:
        tb = _hook_tb(exc.__traceback__, path)
        if tb is None and isinstance(exc, SyntaxError):
            # The hook does not compile: python prints that with no traceback frames.
            exc.__traceback__ = None
            sys.excepthook(type(exc), exc, None)
            sys.exit(1)
        if tb is None:
            # The loader failed before the hook started: run it the plain way.
            import runpy

            runpy.run_path(hook, run_name="__main__")
            return
        # Report as python does for an uncaught exception, minus this launcher's frames.
        exc.__traceback__ = tb
        sys.excepthook(type(exc), exc, tb)
        sys.exit(1)


if __name__ == "__main__":
    main()
