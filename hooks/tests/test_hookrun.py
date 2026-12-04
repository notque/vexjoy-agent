"""hooks/lib/hookrun.py runs a hook from cached bytecode with the same __main__ state as `python hook.py`.

pyrun.sh routes every .py target through it (hooks/gate/README.md, "Launcher"). Each test compares
the launcher against a direct run of the same file, so a python upgrade that changes what a direct
run looks like shows up here as a mismatch instead of a silent difference.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1] / "lib"
HOOKRUN = LIB / "hookrun.py"
PYRUN = LIB / "pyrun.sh"
REPO_HOOKS = LIB.parent

SHOW_SRC = """\
import json, sys
main = sys.modules["__main__"]
print(json.dumps({
    "name": __name__,
    "file": __file__,
    "argv": sys.argv,
    "path0": sys.path[0],
    "spec": repr(__spec__),
    "loader": type(__loader__).__name__,
    "cached": repr(__cached__),
    "builtins": type(__builtins__).__name__,
    "package": __package__,
    "main_is_me": main.__dict__ is globals(),
    "stdin": sys.stdin.read(),
}))
"""


def _run(argv: list[str], cwd: Path, env: dict[str, str] | None = None, stdin: str = "{}") -> tuple[int, str, str]:
    full = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(cwd), **(env or {})}
    p = subprocess.run(argv, input=stdin, capture_output=True, text=True, cwd=cwd, env=full, timeout=60)
    return p.returncode, p.stdout, p.stderr


def _both(hook: str, cwd: Path, *args: str, **kw) -> tuple[tuple[int, str, str], tuple[int, str, str]]:
    """(direct run, launcher run) of the same hook path, as given."""
    direct = _run([sys.executable, hook, *args], cwd, **kw)
    launched = _run([sys.executable, str(HOOKRUN), hook, *args], cwd, **kw)
    return direct, launched


def _hooks_dir(tmp_path: Path) -> tuple[Path, Path]:
    """A real hooks dir and a symlink to it, as ~/.claude/hooks links to the clone."""
    real = tmp_path / "clone" / "hooks"
    real.mkdir(parents=True)
    link = tmp_path / "hooks"
    link.symlink_to(real)
    return real, link


def test_main_state_matches_a_direct_run(tmp_path: Path) -> None:
    real, _link = _hooks_dir(tmp_path)
    (real / "show.py").write_text(SHOW_SRC)
    for hook in ("hooks/show.py", str(tmp_path / "hooks" / "show.py"), "clone/hooks/show.py"):
        direct, launched = _both(hook, tmp_path, "--flag", "x")
        assert direct[0] == 0, direct[2]
        assert launched == direct, hook
        got = json.loads(launched[1])
        assert got["name"] == "__main__" and got["main_is_me"] and got["argv"] == [hook, "--flag", "x"]
        assert got["path0"] == str(real.resolve())


def test_sys_exit_2_and_stderr_pass_through(tmp_path: Path) -> None:
    (tmp_path / "block.py").write_text(
        "import sys\nprint('out')\nsys.stderr.write('blocked: reason\\n')\nsys.exit(2)\n"
    )
    direct, launched = _both("block.py", tmp_path)
    assert launched == direct == (2, "out\n", "blocked: reason\n")


def test_uncaught_exception_matches_a_direct_run(tmp_path: Path) -> None:
    (tmp_path / "boom.py").write_text("def f():\n    raise ValueError('boom')\n\nprint('before')\nf()\n")
    direct, launched = _both("boom.py", tmp_path)
    assert direct[0] == 1
    assert launched == direct, "launcher frames must not show in the traceback"
    assert str(tmp_path / "boom.py") in launched[2] and "hookrun" not in launched[2]


def test_syntax_error_matches_a_direct_run(tmp_path: Path) -> None:
    (tmp_path / "bad.py").write_text("x = (\n")
    direct, launched = _both("bad.py", tmp_path)
    assert direct[0] == 1
    assert launched == direct


def test_bytecode_is_cached_and_reused(tmp_path: Path) -> None:
    (tmp_path / "show.py").write_text(SHOW_SRC)
    _run([sys.executable, str(HOOKRUN), "show.py"], tmp_path)
    cached = list((tmp_path / "__pycache__").glob("show.*.pyc"))
    assert len(cached) == 1
    first = cached[0].stat().st_mtime_ns
    _run([sys.executable, str(HOOKRUN), "show.py"], tmp_path)
    assert cached[0].stat().st_mtime_ns == first, "a second run must read the cache, not rewrite it"


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="needs a non-root posix user")
def test_unwritable_cache_still_runs_the_hook(tmp_path: Path) -> None:
    hooks = tmp_path / "ro"
    hooks.mkdir()
    (hooks / "show.py").write_text(SHOW_SRC)
    (hooks / "__pycache__").mkdir()
    (hooks / "__pycache__").chmod(0o555)
    hooks.chmod(0o555)
    try:
        direct, launched = _both("ro/show.py", tmp_path)
        assert launched == direct and launched[0] == 0, launched[2]
        assert not list((hooks / "__pycache__").iterdir())
    finally:
        hooks.chmod(0o755)
        (hooks / "__pycache__").chmod(0o755)


def test_sibling_lib_import_works_as_in_real_hooks(tmp_path: Path) -> None:
    real, _link = _hooks_dir(tmp_path)
    (real / "lib").mkdir()
    (real / "lib" / "helper_mod.py").write_text("VALUE = 'from-lib'\n")
    (real / "uses_lib.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        "_LIB = Path(__file__).resolve().parent / 'lib'\n"
        "if str(_LIB) not in sys.path:\n    sys.path.insert(0, str(_LIB))\n"
        "from helper_mod import VALUE\nprint(VALUE)\n"
    )
    direct, launched = _both("hooks/uses_lib.py", tmp_path)
    assert launched == direct == (0, "from-lib\n", "")


def test_pyguard_reexec_runs_the_hook(tmp_path: Path) -> None:
    """The guard re-execs `python3.1x sys.argv`; under the launcher argv[0] is the hook, so that works.

    No python <3.10 here, so the copy below takes the guard's branch until it has re-exec'd once, and
    PATH points python3.12 at this python.
    """
    src = (REPO_HOOKS / "jev-model-route-userprompt.py").read_text()
    start = src.index("import sys  # vexjoy-pyguard")
    end = src.index("    sys.exit(0)\n", start) + len("    sys.exit(0)\n")
    guard = src[start:end].replace(
        "if sys.version_info < (3, 10):", "if 'VEXJOY_PYGUARD_REEXEC' not in __import__('os').environ:"
    )
    assert "os.execv(_p, [_p, *sys.argv])" in guard
    reexeced = "import os\nprint(os.environ.get('VEXJOY_PYGUARD_REEXEC'))\n"
    (tmp_path / "guarded.py").write_text(guard + reexeced + SHOW_SRC)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "python3.12").symlink_to(sys.executable)
    env = {"PATH": f"{bindir}{os.pathsep}/usr/bin{os.pathsep}/bin"}
    code, out, err = _run([sys.executable, str(HOOKRUN), "guarded.py", "a"], tmp_path, env)
    assert code == 0, err
    flag, shown = out.split("\n", 1)
    assert flag == "1", "the guard did not re-exec"
    got = json.loads(shown)
    assert got["argv"] == ["guarded.py", "a"] and got["file"] == str(tmp_path / "guarded.py")


def test_real_hook_matches_a_direct_run(tmp_path: Path) -> None:
    payload = json.dumps(
        {"session_id": "t", "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}}
    )
    hook = str(REPO_HOOKS / "pretool-unified-gate.py")
    direct, launched = _both(hook, tmp_path, stdin=payload)  # HOME and cwd: tmp_path, never the checkout
    assert launched == direct


def test_loader_failure_falls_back_to_runpy_and_runs_the_hook_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import importlib.machinery
    import importlib.util

    spec = importlib.util.spec_from_file_location("hookrun_under_test", HOOKRUN)
    assert spec and spec.loader
    hookrun = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hookrun)

    class BrokenLoader:
        def __init__(self, *_a: object) -> None:
            raise ImportError("loader unavailable on this python")

    hook = tmp_path / "once.py"
    hook.write_text("print('ran', __name__)\n")
    monkeypatch.setattr(importlib.machinery, "SourceFileLoader", BrokenLoader)
    monkeypatch.setattr(sys, "argv", ["hookrun.py", str(hook)])
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setitem(sys.modules, "__main__", sys.modules["__main__"])
    hookrun.main()
    assert capsys.readouterr().out == "ran __main__\n"


# pyrun.sh: the launcher is used for .py targets, and skipped when off or missing.

ORIG_ARGV_SRC = "import json, sys\nprint(json.dumps(sys.orig_argv[1:]))\n"


def _pyrun(lib: Path, hook: Path, env: dict[str, str] | None = None) -> tuple[int, list[str], str]:
    home = hook.parent / "home"
    pin = home / ".claude" / "vexjoy" / "bin" / "python3"
    if not pin.exists():
        pin.parent.mkdir(parents=True)
        pin.symlink_to(sys.executable)
    full = {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin"), **(env or {})}
    p = subprocess.run(
        ["/bin/sh", str(lib / "pyrun.sh"), str(hook)], input="{}", capture_output=True, text=True, env=full, timeout=60
    )
    return p.returncode, json.loads(p.stdout) if p.returncode == 0 else [], p.stderr


@pytest.fixture
def lib_copy(tmp_path: Path) -> Path:
    lib = tmp_path / "lib"
    lib.mkdir()
    shutil.copy2(PYRUN, lib / "pyrun.sh")
    shutil.copy2(HOOKRUN, lib / "hookrun.py")
    return lib


@pytest.mark.skipif(sys.version_info < (3, 10), reason="sys.orig_argv is 3.10+")
def test_pyrun_routes_py_targets_through_the_launcher(tmp_path: Path, lib_copy: Path) -> None:
    hook = tmp_path / "argv.py"
    hook.write_text(ORIG_ARGV_SRC)
    code, argv, err = _pyrun(lib_copy, hook)
    assert code == 0, err
    assert argv == [str(lib_copy / "hookrun.py"), str(hook)]


@pytest.mark.skipif(sys.version_info < (3, 10), reason="sys.orig_argv is 3.10+")
@pytest.mark.parametrize("how", ["missing", "unreadable", "off"])
def test_pyrun_without_the_launcher_runs_the_hook_directly(tmp_path: Path, lib_copy: Path, how: str) -> None:
    hook = tmp_path / "argv.py"
    hook.write_text(ORIG_ARGV_SRC)
    env = {}
    if how == "missing":
        (lib_copy / "hookrun.py").unlink()
    elif how == "unreadable":
        if os.geteuid() == 0:
            pytest.skip("root reads anything")
        (lib_copy / "hookrun.py").chmod(0o000)
    else:
        env["VEXJOY_HOOKRUN"] = "off"
    code, argv, err = _pyrun(lib_copy, hook, env)
    assert code == 0, err
    assert argv == [str(hook)]


def test_launcher_without_a_hook_exits_1(tmp_path: Path) -> None:
    code, _out, err = _run([sys.executable, str(HOOKRUN)], tmp_path)
    assert code == 1 and "usage" in err
