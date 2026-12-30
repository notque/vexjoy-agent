"""Repository-wide pytest fixtures.

Keeps every test off the production learning database at
`~/.claude/learning/learning.db`. Redirection is belt-and-braces because one
lever is not enough:

- `CLAUDE_LEARNING_DIR` covers the modules that read it (`learning_db_v2`,
  `usage_db`, `route_events`) and every child process a test spawns.
- Patching `learning_db_v2._DEFAULT_DB_DIR` covers the fallback a test reaches
  when it deliberately unsets that env var, as
  `scripts/tests/test_install_doctor.py` does.

The fixture then asserts the resolved path sits outside the real `~/.claude`,
on setup and again on teardown, so a leak fails the test that caused it instead
of silently corrupting production data.
"""

import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

_REPO_ROOT = Path(__file__).resolve().parent
_LIB_DIR = _REPO_ROOT / "hooks" / "lib"
if str(_LIB_DIR) not in sys.path:
    sys.path.insert(0, str(_LIB_DIR))

import hook_utils
import learning_db_v2
import route_events
import usage_db

# Resolved at import time, before any test can monkeypatch HOME.
_PRODUCTION_CLAUDE_DIR = Path.home() / ".claude"


@pytest.fixture(autouse=True)
def isolate_hook_error_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep hook failures raised by tests out of production telemetry.

    Tests that drive a hook with empty or malformed stdin make it call
    `hook_utils.hook_error`, which appends to `~/.claude/learning/hook-errors.jsonl`.
    Those synthetic entries then read as production crash streaks in
    `scripts/validate-hook-health.py`. Covers `hooks/tests/`, `tests/`, and
    `scripts/tests/`. The env var carries the redirect into hooks spawned as
    subprocesses.
    """
    path = tmp_path / "hook-errors.jsonl"
    monkeypatch.setattr(hook_utils, "_DEFAULT_HOOK_ERRORS_PATH", path)
    monkeypatch.setenv("CLAUDE_HOOK_ERRORS_PATH", str(path))
    return path


# Inherited from a live agent session or a developer shell. CI never sets them,
# so tests must not see them either:
# - session ids: hooks key /tmp state on CLAUDE_SESSION_ID (pretool-file-backup
#   writes /tmp/.claude-backups/<sid>/), so an inherited id makes tests write
#   into the live session's backup dir and collide across parallel runs;
# - API keys and Jev transport switches: with a real key or switch, default
#   Jev/text-model helpers make live network calls from offline tests.
# A test that needs one sets it itself with monkeypatch.setenv.
_LIVE_ENV_VARS = (
    "CLAUDE_SESSION_ID",
    "JEV_SESSION_ID",
    "JEV_AGENT_ID",
    "TYPESAFE_API_KEY",
    "AI_GATEWAY_API_KEY",
    "JEV_TRANSPORT",
    "JEV_KEY_ONLY",
    "TEXT_MODEL_API_KEY",
    "ANTHROPIC_API_KEY",
    "JEV_ALT_MODEL_API_KEY",
    "JEV_ALT_MODEL_BACKEND",
    "JEV_MAX_RUN_TOKENS",
    "DECISIONS_PROVIDER",
    "DECISIONS_GEMINI_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "CLAUDE_AFK_MODE",
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "CLAUDE_HOOKS_DEBUG",
    "CLAUDE_HOOK_DEBUG",
    "PROTECTED_ORGS",
    "VEXJOY_PROCESS_GATES",
    "DISPATCH_SPEC_GATE_MODE",
    "CLAUDE_ROUTING_STATE_DIR",
)


@pytest.fixture(autouse=True)
def isolate_live_session_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Strip live-session ids and API keys so every test runs with CI's environment."""
    for name in _LIVE_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def _assert_db_is_isolated(phase: str) -> None:
    """Fail if the learning DB resolves inside the real ~/.claude tree."""
    resolved = (learning_db_v2.get_db_dir() / "learning.db").resolve()
    assert not resolved.is_relative_to(_PRODUCTION_CLAUDE_DIR), (
        f"learning DB resolved to {resolved} at {phase}: tests must never read "
        f"or write anything under {_PRODUCTION_CLAUDE_DIR}"
    )


@pytest.fixture(autouse=True)
def _isolate_installed_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin routing readers to their repo/fixture index (installer spec 7.2).

    ``VEXJOY_INDEX_DIR`` set to an absent dir makes ``resolve_index`` skip the
    real ``~/.claude/vexjoy/index`` and fall back to the tracked + legacy local
    index each test supplies. Tests of the resolver override this. Also sets
    ``VEXJOY_NO_GIT_HOOKS`` so install.sh runs never touch the real
    checkout's ``.git/hooks``.
    """
    monkeypatch.setenv("VEXJOY_NO_GIT_HOOKS", "1")
    monkeypatch.setenv("VEXJOY_INDEX_DIR", str(tmp_path / "no-installed-index"))
    monkeypatch.delenv("VEXJOY_INDEX_TARGET", raising=False)


@pytest.fixture(autouse=True)
def isolate_learning_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Point the learning database at a throwaway directory for one test."""
    # Not tmp_path/"learning": several tests create that exact directory
    # themselves with a bare mkdir() and would collide with this fixture.
    db_dir = tmp_path / "isolated-learning-db"
    monkeypatch.setenv("CLAUDE_LEARNING_DIR", str(db_dir))
    monkeypatch.setattr(learning_db_v2, "_DEFAULT_DB_DIR", db_dir)
    monkeypatch.setattr(learning_db_v2, "_initialized", False)
    monkeypatch.setattr(usage_db, "_DEFAULT_DB_DIR", db_dir)
    monkeypatch.setattr(route_events, "_DEFAULT_DIR", db_dir)
    _assert_db_is_isolated("setup")
    yield db_dir
    _assert_db_is_isolated("teardown")


# Terminal and session state the host shell sets. Hooks read these to report
# to a live terminal multiplexer (herdr) or to detect an away-from-keyboard
# session; a test that inherits them talks to the real host or takes a
# different branch than CI. Tests that need one set it with monkeypatch.
_HOST_ENV_PREFIXES = ("HERDR_",)
_HOST_ENV = ("SSH_CONNECTION", "SSH_TTY", "SSH_CLIENT", "TMUX", "STY")


@pytest.fixture(autouse=True)
def isolate_host_session_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear host terminal/session variables so tests run the same on any shell."""
    for name in list(os.environ):
        if name in _HOST_ENV or name.startswith(_HOST_ENV_PREFIXES):
            monkeypatch.delenv(name, raising=False)


# ---------------------------------------------------------------------------
# Public skill and agent index, built into tmp (shared by hooks/tests and
# scripts/tests). The checkout's INDEX.json files are generated and gitignored:
# a fresh clone has none, and a dev clone may hold a stale or private-inclusive
# copy. Tests that need the real catalogue read this build instead.
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def public_index_dir(tmp_path_factory) -> Path:
    """Public skill and agent indexes built from this checkout: ``skills.json``, ``agents.json``.

    ``skills/INDEX.json`` and ``agents/INDEX.json`` are generated and gitignored.
    A fresh checkout has none (CI generates them first), and a dev checkout may
    hold a stale copy plus a private-inclusive ``INDEX.local.json``. Tests that
    need the real catalogue read this build instead of the working tree.
    """
    out = tmp_path_factory.mktemp("public-index")
    for kind in ("skill", "agent"):
        subprocess.run(
            [
                sys.executable,
                str(_REPO_ROOT / "scripts" / f"generate-{kind}-index.py"),
                "--repo-root",
                str(_REPO_ROOT),
                "--output",
                str(out / f"{kind}s.json"),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
    return out


@pytest.fixture
def use_public_index(public_index_dir, monkeypatch) -> Path:
    """Point routing readers (build-dispatch, hooks) at ``public_index_dir``.

    ``VEXJOY_INDEX_DIR`` takes precedence over the installed and repo indexes
    and skips the ``INDEX.local.json`` overlay; subprocesses inherit it.
    """
    monkeypatch.setenv("VEXJOY_INDEX_DIR", str(public_index_dir))
    return public_index_dir


@pytest.fixture(scope="session")
def public_index_repo(public_index_dir, tmp_path_factory) -> Path:
    """Repo-shaped tmp root for tools that take ``--repo-root`` and read INDEX files.

    Holds ``skills/INDEX.json`` and ``agents/INDEX.json`` from ``public_index_dir``,
    a copy of the tracked pipeline index, and read-only symlinks to
    ``skills/shared-patterns`` and ``hooks``. Pointing such tools at the checkout
    fails on a fresh clone, and some generate the missing index in place.
    """
    root = tmp_path_factory.mktemp("public-index-repo")
    (root / "skills").mkdir()
    (root / "agents").mkdir()
    (root / "skills" / "INDEX.json").write_bytes((public_index_dir / "skills.json").read_bytes())
    (root / "agents" / "INDEX.json").write_bytes((public_index_dir / "agents.json").read_bytes())
    pipelines = Path("skills") / "process" / "workflow" / "references" / "pipeline-index.json"
    (root / pipelines).parent.mkdir(parents=True)
    (root / pipelines).write_bytes((_REPO_ROOT / pipelines).read_bytes())
    for rel in (Path("skills") / "shared-patterns", Path("hooks")):
        dst = root / rel
        src = _REPO_ROOT / rel
        try:
            dst.symlink_to(src, target_is_directory=True)
        except OSError:
            shutil.copytree(src, dst)
    return root


# ---------------------------------------------------------------------------
# Repo .claude/ stays install-free across the whole suite (installer spec 11).
#
# A test (or a harness it drives) that runs an installer or the sync hook with
# HOME or ~/.claude resolving to this checkout writes a runtime tree into
# repo/.claude, which Claude Code then loads as project scope. .gitignore hides
# it from `git status`, so this check compares the directory itself.
# ---------------------------------------------------------------------------

_REPO_DOTCLAUDE = _REPO_ROOT / ".claude"
_INSTALL_SHAPED = (
    "skills",
    "agents",
    "commands",
    "hooks",
    "scripts",
    "vexjoy",
    "retro",
    ".vexjoy-managed-hooks-settings",
    ".install-manifest.json",
)
_RUNTIME_ROOTS = (".codex", ".factory", ".hermes", ".reasonix", ".gemini")


def _install_shaped_snapshot() -> dict[str, int]:
    """Install-shaped paths under repo/.claude and runtime roots at the repo top, with mtimes."""
    paths = [_REPO_DOTCLAUDE / name for name in _INSTALL_SHAPED]
    paths += list(_REPO_DOTCLAUDE.glob("settings.json.backup.*"))
    paths += [_REPO_ROOT / name for name in _RUNTIME_ROOTS]
    out: dict[str, int] = {}
    for p in paths:
        try:
            out[str(p.relative_to(_REPO_ROOT))] = p.lstat().st_mtime_ns
        except OSError:
            continue
    return out


def pytest_sessionstart(session: pytest.Session) -> None:
    session.config._vexjoy_dotclaude = _install_shaped_snapshot()  # type: ignore[attr-defined]


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    before = getattr(session.config, "_vexjoy_dotclaude", None)
    if before is None or hasattr(session.config, "workerinput"):
        return
    after = _install_shaped_snapshot()
    changed = sorted(p for p, m in after.items() if before.get(p) != m)
    if changed:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        msg = f"repo install guard: the suite created or changed install-shaped paths in the checkout: {changed}"
        if reporter is not None:
            reporter.write_line(msg, red=True)
        else:
            print(msg, file=sys.stderr)


# CI sharding. PYTEST_SHARD="i/N" keeps only the test files assigned to shard i
# of N. Every shard collects the same items, and the assignment is a
# deterministic longest-first greedy split over measured per-file seconds in
# .github/test-durations.json (files missing from it count as the median), so
# the N shards together run every collected test exactly once.
_DURATIONS_FILE = _REPO_ROOT / ".github" / "test-durations.json"


def _shard_assignment(files: list[str], total: int) -> dict[str, int]:
    import json

    try:
        weights = json.loads(_DURATIONS_FILE.read_text())
    except (OSError, ValueError):
        weights = {}
    known = sorted(float(v) for v in weights.values()) or [1.0]
    default = known[len(known) // 2]
    loads = [0.0] * total
    assignment: dict[str, int] = {}
    for path in sorted(files, key=lambda f: (-float(weights.get(f, default)), f)):
        shard = min(range(total), key=lambda i: (loads[i], i))
        assignment[path] = shard
        loads[shard] += float(weights.get(path, default))
    return assignment


# Slow files whose tests share nothing. loadfile keeps a file on one worker, so each of these alone set how long a
# whole run took. Their tests spread over the workers; every other file stays together.
_SPREAD_FILES = frozenset({"scripts/tests/test_queue_every_failure.py", "scripts/tests/test_merge_queue.py"})


@pytest.hookimpl(optionalhook=True)
def pytest_xdist_make_scheduler(config: pytest.Config, log: Any) -> Any:
    if config.getoption("dist") != "loadfile":
        return None
    from xdist.scheduler import LoadFileScheduling

    class SpreadSlowFiles(LoadFileScheduling):
        def _split_scope(self, nodeid: str) -> str:
            path = super()._split_scope(nodeid)
            return nodeid if path in _SPREAD_FILES else path

    return SpreadSlowFiles(config, log)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    spec = os.environ.get("PYTEST_SHARD", "").strip()
    if not spec:
        return
    index, total = (int(part) for part in spec.split("/"))
    if not 1 <= index <= total:
        raise pytest.UsageError(f"PYTEST_SHARD={spec!r}: index must be in 1..{total}")
    assignment = _shard_assignment(sorted({item.nodeid.split("::", 1)[0] for item in items}), total)
    keep, drop = [], []
    for item in items:
        (keep if assignment[item.nodeid.split("::", 1)[0]] == index - 1 else drop).append(item)
    if drop:
        config.hook.pytest_deselected(items=drop)
    items[:] = keep


@pytest.fixture(autouse=True)
def _no_graph_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Dispatch tests run inside this checkout. They must not open `.graph/` runs in it."""
    monkeypatch.setenv("VEXJOY_GRAPH_RUN", "0")
