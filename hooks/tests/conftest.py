"""Shared pytest fixtures for hook tests.

Isolates per-hook on-disk dedup state so that tests which reuse an identical
working-tree diff (and therefore an identical DiffDedup signature) don't
contaminate one another through the real ~/.claude/state/ directory.

The fixture is autouse but inert for any test module that does not expose a hook
`mod` with `_STATE_DIR` / `_STATE_FILE`: it reaches the hook module via the
requesting test module's `mod` attribute (the importlib-loaded module under
test) and redirects its state to a fresh tmp dir per test. Other hook test files
that don't bind a `mod` with those attributes are unaffected.
"""

import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_LIB_DIR = _REPO_ROOT / "hooks" / "lib"
if str(_LIB_DIR) not in sys.path:
    sys.path.insert(0, str(_LIB_DIR))

import telemetry_capture


@pytest.fixture(autouse=True)
def _isolate_hook_dedup_state(request, tmp_path, monkeypatch):
    """Point a hook's dedup state at a fresh tmp dir for each test.

    No-op unless the requesting test module exposes `mod._STATE_DIR`. Tests that
    patch `_STATE_DIR` / `_STATE_FILE` themselves (e.g. TestDedup) take
    precedence — their `with patch.object(...)` block is entered later and
    restored on exit.
    """
    mod = getattr(request.module, "mod", None)
    if mod is not None and hasattr(mod, "_STATE_DIR"):
        state_dir = tmp_path / "hook-dedup-state"
        monkeypatch.setattr(mod, "_STATE_DIR", state_dir, raising=False)
        monkeypatch.setattr(mod, "_STATE_FILE", state_dir / "last-diff-hash.json", raising=False)
    yield


@pytest.fixture(autouse=True)
def _reset_learning_db_init_flag():
    """Re-run schema setup for each test's database.

    ``learning_db_v2`` creates its tables once per process. A test that points
    the module at a fresh database needs that setup to run again.
    """
    ldb = sys.modules.get("learning_db_v2")
    if ldb is not None and hasattr(ldb, "_initialized"):
        ldb._initialized = False
    yield
    ldb = sys.modules.get("learning_db_v2")
    if ldb is not None and hasattr(ldb, "_initialized"):
        ldb._initialized = False


@pytest.fixture(autouse=True)
def _isolate_telemetry_state(tmp_path, monkeypatch):
    """Keep the per-session git-SHA cache out of the real ``~/.claude/state/telemetry``.

    The routing recorder caches HEAD there by session id; tests that drive it
    in-process wrote those files under the real HOME and read them back.
    """
    monkeypatch.setattr(telemetry_capture, "_STATE_DIR", tmp_path / "telemetry-state")


_PROCESS_GATE_TESTS = ("test_pretool_plan_gate", "test_pretool_synthesis_gate", "test_pretool_dispatch_spec_gate")


@pytest.fixture(autouse=True)
def _process_gates_block(request, monkeypatch):
    """Run the process-gate suites in blocking mode. test_process_gate.py covers the advisory default."""
    if request.module.__name__.rsplit(".", 1)[-1].startswith(_PROCESS_GATE_TESTS):
        monkeypatch.setenv("VEXJOY_PROCESS_GATES", "deny")
