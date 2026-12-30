#!/usr/bin/env python3
"""Deterministic task graph and bounded-loop state machine.

Models multi-step work as a graph of bounded loops with explicit verification
and capability-gap escalation to builder nodes:

    Prompt -> Agent -> Loop -> Graph -> Builder node (capability gap)

All control flow, iteration bounds, retry routing, barrier checks, and
telemetry live in this script rather than LLM prose. State persists to disk
so any run can pause, resume, inspect, or audit deterministically.

Usage:
    python3 scripts/graph-loop.py validate <graph.json>
    python3 scripts/graph-loop.py scaffold-default --goal "..." [--skill NAME] [--verify-cmd CMD] [--out PATH]
    python3 scripts/graph-loop.py compile-route --json-file <route.json> [--out PATH] [--init-dir .graph]
    python3 scripts/graph-loop.py init <graph.json> [--state-dir .graph] [--run-id ID]
    python3 scripts/graph-loop.py status <state.json> [--json]
    python3 scripts/graph-loop.py advance <state.json> --node ID --result pass|fail|gap [--evidence TEXT] [--reason TEXT] [--retry NODE]
    python3 scripts/graph-loop.py run-check <state.json> --node ID [--timeout SECONDS] [--retry NODE]

Enforced here, not in prose: only a ready node advances; a node with verify_cmd
passes only through run-check; a rubric verify node passes only with evidence.

Exit codes:
    0 -- success (or check passed / graph valid)
    1 -- validation error, refused transition, or run-check failure
    2 -- invalid CLI usage, missing file, or a verify_cmd that cannot start
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))  # planted-bug: ok - position only
from lib.queue_config import CONFIG_NAME, UsageError, parse_config

NODE_KINDS = frozenset({"task", "loop", "fanout", "verify", "builder"})
EDGE_WHEN = frozenset({"pass", "fail", "gap", "always"})
NODE_STATUSES = frozenset({"pending", "done", "blocked", "escalated"})
FORWARD = frozenset({"pass", "always"})
ON_FAIL_ACTIONS = frozenset({"retry", "stop", "builder"})
RESULTS = frozenset({"pass", "fail", "gap"})

DEFAULT_MAX_TOTAL_ITERATIONS = 20
DEFAULT_MAX_NODE_ITERATIONS = {
    "task": 3,
    "loop": 5,
    "fanout": 2,
    "verify": 3,
    "builder": 1,
}
DEFAULT_CHECK_TIMEOUT_S = 120
MAX_OUTPUT_CHARS = 2000
LOCK_TIMEOUT_S = 30.0
STATE_DIR_NAME = ".graph"
STALL_LIMIT = 2  # Repeats of the same failure, with no change, before a node stops.
STRATEGY_FAILURE_LIMIT = 2  # Failed attempts since the last strategic review, irrespective of signature.
OPEN_STATUSES = frozenset({"running", "blocked"})
# How a route proves that something was built. Medium and complex work gets a blind build unless the route says why not.
BUILD_MODES = ("blind", "review", "off")
BLIND_BUILD_TIMEOUT_S = 1800
SMALL_CODE_FILES = 3
# Skills whose result is a report, prose, media, or a repo action. A new skill is a build until it is listed here.
NOT_A_BUILD = frozenset(
    {
        "accounts", "assessment", "auto-dream", "content", "data", "decisions", "deploy", "docs-sync-checker", "github",
        "image-gen", "improve", "joy-check", "plant-seed", "pr-workflow", "research", "review", "session-reels",
        "video-editing", "writing",
    }
)  # fmt: skip
_CODE = r"(py|pyi|js|jsx|ts|tsx|mjs|cjs|mts|cts|vue|svelte|rb|go|rs|java|kt|kts|scala|groovy|cs|fs|vb|swift|m|mm|c|cc|cpp|h|hpp|php|lua|dart|ex|exs|erl|clj|hs|ml|pl|t|r|jl|sh|bats|sql)"
_CODE_FILE_RE = re.compile(rf"\.{_CODE}$", re.IGNORECASE)
_DOC_FILE_RE = re.compile(r"\.(md|mdx|rst|adoc)$", re.IGNORECASE)
# Test folders may hold expected output, so any file there counts. A bare name must be code:
# `.github/workflows/test.yml` and `spec/openapi.yaml` are not tests.
_SPEC_CODE = r"(rb|js|jsx|ts|tsx|mjs|cjs|mts|cts|lua|cr)"
_TEST_FILE_RE = re.compile(
    rf"(^|/)(tests?|__tests__|e2e)/|(^|/)specs?/.*\.{_SPEC_CODE}$|(^|/)test_[^/]*\.{_CODE}$|(^|/)conftest\.py$"
    rf"|(^|[/._-])tests?\.{_CODE}$|[._-]spec\.{_SPEC_CODE}$",
    re.IGNORECASE,
)
_CAMEL_TEST_RE = re.compile(r"(^|/)[\w.]*[a-z0-9.](Tests?(/|\.[A-Za-z]+$)|Spec\.(scala|groovy|kt|swift)$)")
_ARTIFACT_RE = re.compile(
    r"(^|/)(__pycache__|node_modules|\.pytest_cache|\.mypy_cache|\.ruff_cache|\.venv)/|(^|/)\.DS_Store$|\.pyc$"
)
_SKIP_MARKER_RE = re.compile(
    r"\b(skipTest|SkipTest|importorskip|collect_ignore\w*)\b|\bpytest\.(skip|xfail)\b|\bmark\.(skip|xfail)"
    r"|^\s*@([\w.]+\.)?(skip([iI]f|Unless)?|xfail|Ignore|Disabled)\b|\bt\.Skip(f|Now)?\(|\bthis\.skip\("
    r"|\b(it|test|describe|context)(\.\w+)*\.(skip|only|todo|fixme)\b"
    r"|(^|\s)[xf](it|describe|test|context)\(\s*[\"'`]"
    r"|#\[ignore|\[Ignore[(\]]|\[(Fact|Theory)\(.*\bSkip\s*="
)
_BLOCK_COMMENT_RE = re.compile(r"^\s*/\*.*?\*/", re.MULTILINE | re.DOTALL)
_VOLATILE_RE = re.compile(
    r"\b\d+(\.\d+)?\s?(ms|s|secs?|seconds)\b|0x[0-9a-fA-F]+|(\d{4}-\d\d-\d\d[T ])?\b\d\d:\d\d:\d\d([.,]\d+)?Z?"
    r"|\b[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}\b|/tmp/\S+|\bpid[ =:]\d+"
)
_MAX_HASH_BYTES = 50_000_000
_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # What git compares with before the first commit.
_SESSION_ENV = (
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_SESSION_ID",
    "CODEX_THREAD_ID",
    "CODEX_SESSION_ID",
    "ANTIGRAVITY_CONVERSATION_ID",
    "ANTIGRAVITY_SESSION_ID",
)
_RUN_ID_RE = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*")
_ENV_ASSIGN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_SCRIPT_DIR = Path(__file__).resolve().parent

# The builder gate runs the toolkit's own validator by absolute path, so it also works
# when the graph runs in another repository.
BUILDER_VERIFY_CMD = [
    sys.executable or "python3",
    str(_SCRIPT_DIR / "validate-references.py"),
    "--check-placeholders",
    "--check-size",
    "--check-skill-calls",
]


class CheckStartError(RuntimeError):
    """A verify_cmd could not start, so it says nothing about the work."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slug(text: str, max_len: int = 32) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if not cleaned:
        return "run"
    return cleaned[:max_len].strip("-") or "run"


def _load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: root must be a JSON object")
    return data


def _load_state(path: Path) -> dict[str, Any]:
    """Load a run. Its events sit beside it, from any working directory and after a move."""
    state = _load_json(path)
    state["events_path"] = str(path.resolve().parent / "events.jsonl")
    return state


def _save_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, indent=2) + "\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _try_lock(fd: int) -> bool:
    """Take an exclusive lock without waiting. The OS drops it if the process dies."""
    try:
        if os.name == "nt":
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


@contextmanager
def _state_lock(state_path: Path) -> Iterator[None]:
    """Serialize load-change-save so parallel workers never drop each other's result."""
    if not state_path.is_file():
        raise FileNotFoundError(str(state_path))
    fd = os.open(state_path.with_suffix(".lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + LOCK_TIMEOUT_S
        while not _try_lock(fd):
            if time.monotonic() >= deadline:
                raise ValueError(f"state lock busy for {LOCK_TIMEOUT_S:g}s: {state_path}")
            time.sleep(0.02)
        yield
    finally:
        os.close(fd)


def _keep_out_of_git(directory: Path) -> None:
    """Make a run-state directory ignore itself, in whichever repository it sits."""
    marker = directory / ".gitignore"
    if not marker.exists():
        directory.mkdir(parents=True, exist_ok=True)
        marker.write_text("*\n", encoding="utf-8")


def _write_graph(path: Path, graph: dict[str, Any]) -> None:
    if path.parent.name == STATE_DIR_NAME:
        _keep_out_of_git(path.parent)
    _save_json(path, graph)


def _append_event(events_path: Path, event: dict[str, Any]) -> None:
    events_path.parent.mkdir(parents=True, exist_ok=True)
    with events_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, sort_keys=True) + "\n")


def _session_id() -> str:
    return next((os.environ[n] for n in _SESSION_ENV if os.environ.get(n)), "")


def _git(root: Path | str, *args: str) -> str | None:
    """Run a read-only git command. None means it failed."""
    env = {k: v for k, v in os.environ.items() if k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}}
    try:
        proc = subprocess.run(["git", "-C", str(root), *args], capture_output=True, timeout=30, check=False, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout.decode("utf-8", errors="surrogateescape") if proc.returncode == 0 else None


def _toplevel(start: Path) -> Path | None:
    """Return the git work tree that holds ``start``. Outside a repository, no git runs."""
    start = start.resolve()
    if not any((p / ".git").exists() for p in (start, *start.parents)):
        return None
    out = _git(start, "rev-parse", "--show-toplevel")
    return Path(out.strip()) if out and out.strip() else None


def _fingerprint(path: Path) -> str | None:
    """Identify a file's content. None means there is no such file."""
    try:
        if path.is_symlink():
            return f"link:{os.readlink(path)}"
        if path.is_dir():
            return "dir"
        info = path.stat()
        if info.st_size > _MAX_HASH_BYTES:
            return f"{info.st_size}:{info.st_mtime_ns}"
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _changed_paths(root: Path, commit: str) -> list[str] | None:
    """List tracked files that differ from ``commit``, and untracked files."""
    tracked = _git(root, "diff", "--name-only", "--no-renames", "--no-ext-diff", "-z", commit, "--")
    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "-z")
    if tracked is None or untracked is None:
        return None
    new = [p for p in untracked.split("\0") if not _ARTIFACT_RE.search(p)]
    return sorted({p for p in (*tracked.split("\0"), *new) if p})


def _is_test(path: str) -> bool:
    return not _DOC_FILE_RE.search(path) and bool(_TEST_FILE_RE.search(path) or _CAMEL_TEST_RE.search(path))


def _copy_of(run_dir: Path, path: str) -> Path:
    """Where the start content of an uncommitted test file is kept."""
    return run_dir / "base" / hashlib.sha256(path.encode("utf-8", "surrogateescape")).hexdigest()


def _take_baseline(run_dir: Path) -> dict[str, Any] | None:
    """Record the work tree at the start, so work that was already there is not blamed on the run."""
    root = _toplevel(run_dir)
    if root is None:
        return None
    head = (_git(root, "rev-parse", "--verify", "-q", "HEAD") or _EMPTY_TREE).strip()
    changed = _changed_paths(root, head)
    if changed is None:
        return None
    dirty = {p: _fingerprint(root / p) for p in changed}
    for path, mark in dirty.items():
        if mark and _is_test(path) and (root / path).is_file():
            copy = _copy_of(run_dir, path)
            copy.parent.mkdir(exist_ok=True)
            copy.write_bytes((root / path).read_bytes())
    return {"root": str(root), "head": head, "dirty": dirty}


def _start_commit(root: Path, head: str) -> tuple[str, list[str]]:
    """Return the commit the run's own work is measured from, and upstream commits merged beside it.

    Upstream changes are not the run's work. When the run's start is part of the remote default
    branch, the start moves to the point that was pulled. When the two had diverged, the pulled
    commit is returned, and a file equal to its version there is upstream's. Other remote
    branches do not count: the run may have pushed its own work there.
    """
    start, merged = (_git(root, "merge-base", head, "HEAD") or head).strip(), []
    patterns = [f"refs/remotes/*/{name}" for name in ("HEAD", "main", "master")]
    refs = _git(root, "for-each-ref", "--format=%(refname)", *patterns) or ""
    for pulled in dict.fromkeys((_git(root, "merge-base", ref, "HEAD") or "").strip() for ref in refs.split()):
        if not pulled or _git(root, "merge-base", "--is-ancestor", pulled, start) is not None:
            continue
        if _git(root, "merge-base", "--is-ancestor", start, pulled) is not None:
            start = pulled
        else:
            merged.append(pulled)
    return start, merged


def _in_scope(path: str, patterns: list[str]) -> bool:
    return any(
        pat in {".", ""} or path == pat or fnmatch.fnmatch(path, pat) or path.startswith(pat.rstrip("/") + "/")
        for pat in (p.removeprefix("./") for p in patterns)
    )


def _test_names(text: str) -> set[str]:
    """Return the test functions of a Python file that can run. Text that does not parse has none."""
    try:
        todo: list[ast.AST] = [ast.parse(text)]
    except (SyntaxError, ValueError):
        return set()
    names = set()
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            names.add(node.name)
        dead = isinstance(node, ast.If) and isinstance(node.test, ast.Constant) and not node.test.value
        todo += node.orelse if dead and isinstance(node, ast.If) else ast.iter_child_nodes(node)
    return names


def _line_counts(text: str) -> Counter[str]:
    return Counter(line.strip() for line in text.splitlines() if line.strip())


def _weakened_test(path: str, old: str, new: str | None) -> str | None:
    """Say how an existing test lost strength, or None. New lines are fine unless they skip tests."""
    if new is None:
        return "deleted"
    before, after = _line_counts(old), _line_counts(new)
    removed = sum((before - after).values())
    if removed:
        return f"{removed} existing line(s) changed or removed"
    if any(_SKIP_MARKER_RE.search(line) for line in after - before):
        return "a skip was added"
    if path.endswith(".py"):
        return "a test no longer runs" if _test_names(old) - _test_names(new) else None
    live_before, live_after = (_line_counts(_BLOCK_COMMENT_RE.sub("", text)) for text in (old, new))
    return "existing lines are now a comment" if live_before - live_after else None


def _guard_off(state: dict[str, Any], why: str) -> None:
    """Say that part of the guard did not run. A silent gap would read as a clean result."""
    _log(state, "guard_unavailable", reason=why)
    print(f"[graph-loop] warning: change guard: {why}", file=sys.stderr)


def _guard_changes(state: dict[str, Any]) -> list[str]:
    """List changes that would let the work pass by moving the goal.

    Two rules: existing tests keep every line they had, and with a ``write_scope`` nothing
    outside it changes. ``test_edits`` in the graph and `allow-edit` name the exceptions.
    A node that runs after a failure is cleanup, so nothing holds it back.
    """
    if any(n["status"] == "blocked" for n in state["nodes"].values()):
        return []
    base = state.get("base")
    if not base:
        _guard_off(state, "off, because this run has no git baseline")
        return []
    here = _toplevel(Path.cwd())
    known = here is not None and (base["head"] == _EMPTY_TREE or _git(here, "cat-file", "-e", base["head"]) is not None)
    same_tree = not known or str(here) == base["root"] or base["head"] == _EMPTY_TREE
    root = Path(base["root"]) if same_tree or here is None else here
    commit, merged = (_EMPTY_TREE, []) if base["head"] == _EMPTY_TREE else _start_commit(root, base["head"])
    # A squash, amend, or rebase leaves the start commit behind. Its files are still what was there.
    rewritten = base["head"] != _EMPTY_TREE and _git(root, "merge-base", "--is-ancestor", base["head"], "HEAD") is None
    given = [*merged, base["head"]] if rewritten else merged
    changed = _changed_paths(root, commit)
    if changed is None:
        _guard_off(state, f"off, because git cannot compare {root} with {commit[:12]}")
        return []
    dirty = base["dirty"] if same_tree else {}
    graph = state["graph"]
    allowed = [*(graph.get("test_edits") or []), *(e["path"] for e in state.get("allowed_edits", []))]
    scope = graph.get("write_scope") or []
    found, code = [], []
    # A file that was dirty at the start and went back to its commit is a change too.
    for path in sorted({*changed, *dirty}):
        target = root / path
        if target.is_dir() and not target.is_symlink():
            _guard_off(state, f"changes inside the nested repository {path} are not checked")
        if (path in dirty and _fingerprint(target) == dirty[path]) or _in_scope(path, allowed):
            continue
        if any(_git(root, "diff", "--quiet", "--no-ext-diff", m, "--", path) is not None for m in given):
            continue
        if scope and not _in_scope(path, scope):
            found.append(f"{path}: outside write_scope")
        if _CODE_FILE_RE.search(path) and not _is_test(path):
            code.append(path)
        if not _is_test(path):
            continue
        if path in dirty:
            copy = _copy_of(Path(state["events_path"]).parent, path)
            old = copy.read_text(encoding="utf-8", errors="surrogateescape") if copy.is_file() else None
        else:
            old = _git(root, "show", f"{base['head']}:{path}") if rewritten else None
            old = _git(root, "show", f"{commit}:{path}") if old is None else old
        if old is None:
            # A new file cannot weaken a test, except a conftest.py that switches others off.
            if Path(path).name != "conftest.py":
                continue
            old = ""
        new = target.read_text(encoding="utf-8", errors="surrogateescape") if target.is_file() else None
        problem = _weakened_test(path, old, new)
        if problem:
            found.append(f"{path}: {problem}")
    if (graph.get("build") or {}).get("why") == "small task" and len(code) > SMALL_CODE_FILES:
        found.append(
            f"{len(code)} code files changed ({', '.join(code[:6])}): too much for a small task. Dispatch it again as "
            f"medium, and run blind-build.py start with --mode review --since {commit[:12]} to get this work reviewed"
        )
    return found


GUARD_REASON = "guard: the change moves the goal"
GUARD_HELP = (
    "Restore these files and fix the work instead. If the task itself needs the edit, or another "
    "session made it, record why: `allow-edit <state.json> --path FILE --reason WHY`."
)


def _signature(text: str) -> str:
    """Reduce a failure to what identifies it, so timings and line order do not hide a repeat."""
    lines = sorted(filter(None, (_VOLATILE_RE.sub("", line).strip() for line in text.splitlines())))
    return hashlib.sha256("\n".join(lines).encode("utf-8", "surrogateescape")).hexdigest()[:16]


def _log(state: dict[str, Any], event: str, **fields: Any) -> dict[str, Any]:
    entry = {"ts": _utc_now(), "run_id": state["run_id"], "event": event, **fields}
    _append_event(Path(state["events_path"]), entry)
    return entry


def validate_graph(graph: dict[str, Any]) -> list[str]:
    """Return a list of structural errors. Empty list means valid."""
    errors: list[str] = []

    goal = graph.get("goal")
    if not isinstance(goal, str) or not goal.strip():
        errors.append("graph.goal must be a non-empty string")

    max_total = graph.get("max_total_iterations", DEFAULT_MAX_TOTAL_ITERATIONS)
    if not isinstance(max_total, int) or isinstance(max_total, bool) or max_total < 1:
        errors.append("graph.max_total_iterations must be a positive integer")
    for key in ("write_scope", "test_edits"):
        paths = graph.get(key)
        if paths is not None and not (isinstance(paths, list) and all(isinstance(p, str) and p.strip() for p in paths)):
            errors.append(f"graph.{key} must be a list of paths or globs")

    nodes = graph.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        errors.append("graph.nodes must be a non-empty list")
        return errors

    node_map: dict[str, dict[str, Any]] = {}
    for idx, node in enumerate(nodes):
        if not isinstance(node, dict):
            errors.append(f"nodes[{idx}] must be an object")
            continue
        node_id = node.get("id")
        if not isinstance(node_id, str) or not node_id.strip():
            errors.append(f"nodes[{idx}].id must be a non-empty string")
            continue
        if node_id in node_map:
            errors.append(f"duplicate node id: {node_id!r}")
            continue
        if node_id in ON_FAIL_ACTIONS - {"builder"}:
            errors.append(f"node id {node_id!r} is reserved for on_fail")
            continue
        kind = node.get("kind")
        if kind not in NODE_KINDS:
            errors.append(f"node {node_id!r}: invalid kind {kind!r} (expected one of {sorted(NODE_KINDS)})")
            continue
        max_iter = node.get("max_iterations", DEFAULT_MAX_NODE_ITERATIONS[kind])
        if not isinstance(max_iter, int) or isinstance(max_iter, bool) or max_iter < 1:
            errors.append(f"node {node_id!r}: max_iterations must be a positive integer")
        on_fail = node.get("on_fail")
        if on_fail is not None and not isinstance(on_fail, str):
            errors.append(f"node {node_id!r}: on_fail must be a string or null")
        node_map[node_id] = node

    edges = graph.get("edges", [])
    if not isinstance(edges, list):
        errors.append("graph.edges must be a list")
        return errors

    outgoing: dict[str, list[tuple[str, str]]] = {nid: [] for nid in node_map}
    for idx, edge in enumerate(edges):
        if not isinstance(edge, dict):
            errors.append(f"edges[{idx}] must be an object")
            continue
        src = edge.get("from")
        dst = edge.get("to")
        when = edge.get("when", "pass")
        if src not in node_map:
            errors.append(f"edges[{idx}].from references unknown node {src!r}")
            continue
        if dst not in node_map:
            errors.append(f"edges[{idx}].to references unknown node {dst!r}")
            continue
        if when not in EDGE_WHEN:
            errors.append(f"edges[{idx}].when invalid value {when!r} (expected one of {sorted(EDGE_WHEN)})")
            continue
        outgoing[src].append((dst, when))

    # Forward (pass/always) edges carry the order, so they must not form a cycle.
    # Loop-backs use `fail` edges or on_fail and must return to an earlier node.
    deps = _dependency_map({"nodes": list(node_map.values()), "edges": [e for e in edges if _edge_ok(e, node_map)]})
    cycle = _find_cycle(deps)
    if cycle:
        errors.append(f"pass/always edges form a cycle through {cycle}: loop back with a fail edge instead")
    for src, targets in outgoing.items():
        for dst, when in targets:
            dst_builder = node_map[dst].get("kind") == "builder"
            if when == "gap" and not dst_builder:
                errors.append(f"node {src!r}: gap edge must target a builder node, not {dst!r}")
            if when in FORWARD and dst_builder:
                errors.append(f"node {src!r}: builder node {dst!r} runs only on a gap edge, not on {when!r}")
            if when == "fail" and dst != src and not cycle and dst not in _ancestors(deps, src):
                errors.append(f"node {src!r}: fail edge must target an earlier node, not {dst!r}")
    for node_id, node in node_map.items():
        on_fail = node.get("on_fail")
        if not isinstance(on_fail, str) or on_fail in ON_FAIL_ACTIONS:
            continue
        if on_fail not in node_map:
            errors.append(f"node {node_id!r}: on_fail references unknown node {on_fail!r}")
        elif on_fail != node_id and not cycle and on_fail not in _ancestors(deps, node_id):
            errors.append(f"node {node_id!r}: on_fail must name an earlier node, not {on_fail!r}")

    # Hard-gate rule: every verify node must declare a deterministic verify_cmd
    # (exit code, byte/schema check, or unit test), unless it explicitly opts into
    # gate_kind="rubric" for subjective artifacts with no mechanical check.
    # Every loop node must either carry verify_cmd or route on pass to a verify node.
    for node_id, node in node_map.items():
        kind = node.get("kind")
        has_verify_cmd = _has_verify_cmd(node.get("verify_cmd"))
        gate_kind = node.get("gate_kind", "command")
        if gate_kind not in {"command", "rubric"}:
            errors.append(f"node {node_id!r}: invalid gate_kind {gate_kind!r} (expected 'command' or 'rubric')")
            continue
        if has_verify_cmd:
            try:
                _parse_steps(node["verify_cmd"])
            except ValueError as exc:
                errors.append(f"node {node_id!r}: {exc}")
        if kind == "verify" and gate_kind == "command" and not has_verify_cmd:
            errors.append(
                f"verify node {node_id!r} must declare a deterministic verify_cmd (or explicit gate_kind='rubric')"
            )
        if kind == "loop":
            has_verify_edge = any(
                node_map[dst].get("kind") == "verify" for dst, when in outgoing[node_id] if when in {"pass", "always"}
            )
            if not has_verify_cmd and not has_verify_edge:
                errors.append(f"loop node {node_id!r} must declare verify_cmd or route to a verify node")
        if kind == "builder":
            has_verify_edge = any(
                node_map[dst].get("kind") == "verify" for dst, when in outgoing[node_id] if when in {"pass", "always"}
            )
            if not has_verify_cmd and not has_verify_edge:
                errors.append(f"builder node {node_id!r} must declare verify_cmd or route to a verify node")

    for src, targets in outgoing.items():
        for dst, when in targets:
            if src == dst and when in {"pass", "always"}:
                errors.append(f"node {src!r}: self-loop on {when!r} is not allowed")

    return errors


def _edge_ok(edge: Any, node_map: dict[str, dict[str, Any]]) -> bool:
    return isinstance(edge, dict) and edge.get("from") in node_map and edge.get("to") in node_map


def _find_cycle(deps: dict[str, list[str]]) -> str | None:
    """Return one node on a dependency cycle, or None."""
    left = {nid: set(srcs) - {nid} for nid, srcs in deps.items()}
    while left:
        free = [nid for nid, srcs in left.items() if not srcs]
        if not free:
            return sorted(left)[0]
        for nid in free:
            del left[nid]
        for srcs in left.values():
            srcs.difference_update(free)
    return None


def _ancestors(deps: dict[str, list[str]], node_id: str) -> set[str]:
    """Every node that must finish before node_id."""
    seen: set[str] = set()
    stack = list(deps.get(node_id, []))
    while stack:
        nid = stack.pop()
        if nid not in seen:
            seen.add(nid)
            stack.extend(deps.get(nid, []))
    return seen


def _has_verify_cmd(cmd: Any) -> bool:
    """True when a gate is named, valid or not. A bad one is an error, never a missing gate."""
    return cmd is not None and not (isinstance(cmd, str) and not cmd.strip())


def scaffold_default_graph(
    goal: str,
    skill: str = "workflow",
    verify_cmd: str | None = None,
    max_iterations: int = 3,
    gate_kind: str = "command",
) -> dict[str, Any]:
    """Build the canonical default 3-node graph: execute -> verify -> builder (on gap)."""
    execute_node: dict[str, Any] = {
        "id": "execute",
        "kind": "loop",
        "skill": skill,
        "description": f"Execute goal: {goal}",
        "max_iterations": max_iterations,
        "on_fail": "retry",
    }
    verify_node: dict[str, Any] = {
        "id": "verify",
        "kind": "verify",
        "skill": None if verify_cmd else skill,
        "description": "Verify acceptance criteria against observed output",
        "gate_kind": gate_kind if not verify_cmd else "command",
        "max_iterations": max_iterations,
        "on_fail": "execute",
    }
    if verify_cmd:
        verify_node["verify_cmd"] = verify_cmd
    elif gate_kind == "command":
        verify_node["gate_kind"] = "rubric"

    builder_node: dict[str, Any] = {
        "id": "builder",
        "kind": "builder",
        "skill": "toolkit",
        "description": "Scaffold missing skill, reference, or workflow behind verification gate",
        "max_iterations": 1,
        "on_fail": "stop",
        "verify_cmd": list(BUILDER_VERIFY_CMD),
    }

    return {
        "goal": goal,
        "max_total_iterations": max(max_iterations * 4, DEFAULT_MAX_TOTAL_ITERATIONS),
        "nodes": [execute_node, verify_node, builder_node],
        "edges": [
            {"from": "execute", "to": "verify", "when": "pass"},
            {"from": "verify", "to": "execute", "when": "fail"},
            {"from": "execute", "to": "builder", "when": "gap"},
            {"from": "verify", "to": "builder", "when": "gap"},
            {"from": "builder", "to": "verify", "when": "pass"},
        ],
    }


def _extract_verify_cmd(decision: dict[str, Any]) -> tuple[str | list[str] | None, str | None]:
    """Return (command, note): a gate that can run, or None and why the rubric is used.

    A command is named, never guessed: `verify_cmd`, or acceptance that starts with a
    command in backticks. English can start with a real command ("make sure ..."), so
    any other text is a rubric.
    """
    direct = decision.get("verify_cmd")
    if _has_verify_cmd(direct):
        _parse_steps(direct)
        return direct, None
    raw_spec = decision.get("task_spec")
    spec: dict[str, Any] = raw_spec if isinstance(raw_spec, dict) else {}
    acceptance = spec.get("acceptance")
    if not isinstance(acceptance, str) or not acceptance.strip():
        return None, None
    quoted = re.match(r"\s*`([^`]+)`", acceptance)
    if not quoted:
        return None, "set verify_cmd to gate on a command"
    command = quoted.group(1).strip()
    try:
        _parse_steps(command)
    except ValueError as exc:
        return None, str(exc)
    return command, None


def build_proof(decision: dict[str, Any]) -> dict[str, str]:
    """How this route proves its work: {"mode": blind|review|off, "why": ..., "key": ...}.

    ``build`` in the route picks the mode. ``off`` needs ``build_reason``, so nobody drops the proof silently.
    """
    chosen, reason = decision.get("build"), decision.get("build_reason")
    if chosen is not None and chosen not in BUILD_MODES:
        raise ValueError(f"'build' {chosen!r}: use {', '.join(BUILD_MODES)}")
    if chosen == "off":
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("'build': 'off' needs 'build_reason': why this work needs no blind build")
        return {"mode": "off", "why": reason.strip()}
    presets = decision.get("prompt_presets") or []
    names = [presets] if isinstance(presets, str) else [str(p) for p in presets]
    size = str(decision.get("complexity") or "simple").strip().lower()
    if chosen is None:
        if decision.get("skill") in NOT_A_BUILD or "review-only" in names:
            return {"mode": "off", "why": "not a build"}
        if size not in {"medium", "complex"}:
            return {"mode": "off", "why": "small task"}
        chosen = "review" if decision.get("workers") else "blind"
    raw_spec = decision.get("task_spec")
    spec: dict[str, Any] = raw_spec if isinstance(raw_spec, dict) else {}
    # Two parts of one request have different intents, so each one gets its own build run.
    said = [str(v or "").strip() for v in (spec.get("request_verbatim"), spec.get("intent"), decision.get("goal"))]
    seed = "\0".join([*said, str(decision.get("skill"))])
    return {"mode": chosen, "why": size, "key": "b" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:10]}


def _with_build_gate(verify_cmd: str | list[str] | None, key: str) -> str:
    """The route's own check first, then the check that only a shipped blind build passes."""
    script = Path(__file__).resolve().parent / "blind-build.py"
    own = shlex.join(verify_cmd) if isinstance(verify_cmd, list) else verify_cmd
    proof = f"python3 {shlex.quote(str(script))} verify --key {key}"
    return f"{own} && {proof}" if own else proof


def compile_route(decision: dict[str, Any]) -> dict[str, Any]:
    """Compile a /do or /d routing decision into a validated task graph.

    Connects the primary skill, attached stack, optional parallel workers,
    verify hard gate (command when available, explicit rubric otherwise),
    and a gated toolkit builder node for capability-gap escalation.
    """
    skill = decision.get("skill")
    if not isinstance(skill, str) or not skill.strip() or skill.strip() == "-":
        skill = "workflow"
    else:
        skill = skill.strip()

    raw_stack = decision.get("stack")
    stack: list[str] = []
    if isinstance(raw_stack, list):
        for item in raw_stack:
            if isinstance(item, str) and item.strip() and item.strip() not in stack and item.strip() != skill:
                stack.append(item.strip())

    spec = decision.get("task_spec") if isinstance(decision.get("task_spec"), dict) else {}
    goal = spec.get("intent") or spec.get("request_verbatim") or decision.get("goal") or f"Execute {skill} task"
    goal = str(goal).strip() or f"Execute {skill} task"

    complexity = str(decision.get("complexity") or "simple").strip().lower()
    max_iter = {"simple": 3, "medium": 4, "complex": 5}.get(complexity, 3)
    verify_cmd, gate_note = _extract_verify_cmd(decision)
    build = build_proof(decision)
    if build["mode"] != "off":
        build["suite"] = shlex.join(verify_cmd) if isinstance(verify_cmd, list) else verify_cmd or ""
        verify_cmd = _with_build_gate(verify_cmd, build["key"])

    raw_workers = decision.get("workers")
    workers = [w for w in raw_workers if isinstance(w, dict)] if isinstance(raw_workers, list) else []

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    if workers:
        for idx, worker in enumerate(workers, start=1):
            w_skill = worker.get("skill")
            if not isinstance(w_skill, str) or not w_skill.strip():
                w_skill = skill
            else:
                w_skill = w_skill.strip()
            raw_w_stack = worker.get("stack")
            w_stack: list[str] = []
            if isinstance(raw_w_stack, list):
                for item in raw_w_stack:
                    if (
                        isinstance(item, str)
                        and item.strip()
                        and item.strip() not in w_stack
                        and item.strip() != w_skill
                    ):
                        w_stack.append(item.strip())
            scope = str(worker.get("scope") or f"part {idx}").strip()
            nid = f"worker-{idx}"
            nodes.append(
                {
                    "id": nid,
                    "kind": "loop",
                    "skill": w_skill,
                    "stack": w_stack,
                    "description": f"Execute {scope}",
                    "max_iterations": max_iter,
                    "on_fail": "retry",
                }
            )
            edges.append({"from": nid, "to": "verify", "when": "pass"})
            edges.append({"from": nid, "to": "builder", "when": "gap"})
        # Any worker may own the failure: all of them loop back unless --retry names one.
        back_targets = [f"worker-{idx}" for idx in range(1, len(workers) + 1)]
    else:
        nodes.append(
            {
                "id": "execute",
                "kind": "loop",
                "skill": skill,
                "stack": stack,
                "description": f"Execute goal: {goal}",
                "max_iterations": max_iter,
                "on_fail": "retry",
            }
        )
        edges.append({"from": "execute", "to": "verify", "when": "pass"})
        edges.append({"from": "execute", "to": "builder", "when": "gap"})
        back_targets = ["execute"]

    verify_gate_kind = "command" if verify_cmd else "rubric"
    verify_node: dict[str, Any] = {
        "id": "verify",
        "kind": "verify",
        "skill": None if verify_gate_kind == "command" else skill,
        "stack": [] if verify_gate_kind == "command" else stack,
        "description": "Verify acceptance criteria against observed output",
        "gate_kind": verify_gate_kind,
        "max_iterations": max_iter,
        "on_fail": back_targets[0] if len(back_targets) == 1 else None,
    }
    if verify_cmd:
        verify_node["verify_cmd"] = verify_cmd
    elif gate_note:
        verify_node["gate_note"] = gate_note
    nodes.append(verify_node)
    edges.extend({"from": "verify", "to": target, "when": "fail"} for target in back_targets)
    edges.append({"from": "verify", "to": "builder", "when": "gap"})

    builder_node: dict[str, Any] = {
        "id": "builder",
        "kind": "builder",
        "skill": "toolkit",
        "stack": [],
        "description": "Scaffold missing skill, reference, or workflow behind verification gate",
        "max_iterations": 1,
        "on_fail": "stop",
        "verify_cmd": list(BUILDER_VERIFY_CMD),
    }
    nodes.append(builder_node)
    edges.append({"from": "builder", "to": "verify", "when": "pass"})

    graph: dict[str, Any] = {
        "goal": goal,
        "complexity": complexity,
        "strategy_checkpoint": True,
        "build": build,
        "max_total_iterations": max(max_iter * max(len(nodes), 3), DEFAULT_MAX_TOTAL_ITERATIONS),
        "nodes": nodes,
        "edges": edges,
    }
    request = spec.get("request_verbatim")
    if isinstance(request, str) and request.strip():
        graph["request_key"] = hashlib.sha256(request.strip().encode("utf-8")).hexdigest()
    for key in ("write_scope", "test_edits"):
        if decision.get(key):
            graph[key] = decision[key]
    errors = validate_graph(graph)
    if errors:
        raise ValueError("compiled graph failed validation: " + "; ".join(errors))
    return graph


def _queue_config(state_path: Path) -> dict[str, Any] | None:
    """The merge queue config in the work tree that holds the run. None without a valid one."""
    root = _toplevel(state_path.parent)
    # The queue itself reports a bad config; a route goes out without it.
    with suppress(OSError, ValueError, OverflowError, RecursionError, UsageError):
        return parse_config((root / CONFIG_NAME).read_text(encoding="utf-8")) if root else None
    return None


def _landing_text(config: dict[str, Any]) -> str:
    """The steps after a shipped build, in a repo with a merge queue."""
    when = "Then land it" if config["auto_land"] else "Only after the user asks to land it"
    return (
        f'\n- **{when}**, once `"run_status": "done"`: commit the shipped version on a branch in a worktree, and run '
        '`python3 "$SDIR"/merge-queue.py land --repo . --ref BRANCH` there. Read the exit code: 0 landed, 1 bounced, '
        "stopped, or failed presubmit, 2 wrong use. Report what landed, or the printed reason."
    )


def _build_steps_text(graph: dict[str, Any], setup: str = "") -> str:
    """The blind build, as commands. Empty when the route has none."""
    build = graph.get("build") or {"mode": "off"}
    if build["mode"] == "off":
        return ""
    tool = 'python3 "$SDIR/blind-build.py"'
    key = f"--key {build['key']}"
    loops = [n for n in graph["nodes"] if n["kind"] == "loop"]
    skills = list(dict.fromkeys(s for n in loops for s in [n["skill"], *(n.get("stack") or [])]))
    suite = f" --suite {shlex.quote(build['suite'])}" if build.get("suite") else ""
    tests = f" --test-edits {shlex.join(graph['test_edits'])}" if graph.get("test_edits") else ""
    prepare = f" --setup {shlex.quote(setup)}" if setup else ""
    start = f"{tool} start {key} --brief BRIEF.md --accept ACCEPT.py{prepare}{suite}{tests}"
    if build["mode"] == "blind":
        builders = "two fresh agents build it apart, each with one printed builder file as its whole prompt"
        start += f" --skills {shlex.join(skills)}"
    else:
        builders = "do the work here"
        start += " --mode review"
    return (
        f"- **Prove the build ({build['mode']}).** A report that the work is done is not evidence. The gate opens only for "
        "a version that passed a hidden check and two blind reviews.\n"
        "  1. Outside the repo, write a brief with numbered requirements that covers every item of the request, and an "
        "acceptance script that takes the repo path, uses the result the way its user would, and exits 0 only when all "
        "of it works. Show it to no builder.\n"
        f"  2. `{start}`. It refuses a script that already passes. Read why it fails now.\n"
        f"  3. {builders[0].upper()}{builders[1:]}. Then `{tool} collect {key}`.\n"
        "  4. Give each printed reviewer file to one fresh agent that built nothing here, each on a different model "
        "when this harness offers more than one. Never start another harness.\n"
        f"  5. `{tool} block {key} --label X --reviewer 1 --claim ... --requirement N --repro FILE` for each bug: only one "
        f"that reproduces counts. `{tool} passed {key} --reviewer 1 --model M --ran ...` for each reviewer.\n"
        "  6. A version with a bug goes back to its builder once: fix, `collect`, fresh reviewers. Two rounds at most.\n"
        f"  7. `{tool} verdict {key}` applies the winner and writes the report. Show the user what the reviewers "
        f"caught, then `{tool} clean {key}`.\n"
    )


def _run_steps_text(graph: dict[str, Any], state_path: Path) -> str:
    """Tell the thread that opened a run how to finish it."""
    runner = 'python3 "$SDIR/graph-loop.py"'
    path = shlex.quote(str(state_path))
    work = [n["id"] for n in graph["nodes"] if n["kind"] == "loop"]
    verify = next(n for n in graph["nodes"] if n["kind"] == "verify")
    build = graph.get("build") or {"mode": "off"}
    config = _queue_config(state_path) if build["mode"] != "off" else None
    if _has_verify_cmd(verify.get("verify_cmd")):
        limit = "" if build["mode"] == "off" else f" --timeout {BLIND_BUILD_TIMEOUT_S}"
        check = f"{runner} run-check {path} --node verify{limit}"
    else:
        check = (
            f'{runner} advance {path} --node verify --result pass --evidence "<what was checked and what it showed>"'
        )
    strategy = (
        f"- Before execution, record the smallest direct baseline (or why it is unavailable), the outcome check, "
        f'the key assumption and approach: `{runner} review-strategy {path} --baseline "..." '
        '--outcome-check "..." --assumption "..." --approach "..."`. Use this again when the run reports '
        "`strategy_review_required`; inspect the actual result, reconsider the assumption and choose a different "
        "approach rather than retrying the same one.\n"
    )
    return (
        f"- Run opened: `{path}`. The thread that dispatches owns it. A dispatched worker does not advance it.\n"
        f"{strategy}"
        f"{_build_steps_text(graph, config.get('setup', '') if config else '')}"
        f"- After the work of {', '.join(f'`{w}`' for w in work)}: "
        f"`{runner} advance {path} --node {work[0] if len(work) == 1 else '<worker>'} --result pass`, then `{check}`\n"
        f'- The task is done only at `"run_status": "done"`. After one fail, correct the cause; after two, '
        f"the runner requires strategic review before more attempts. Protect existing tests except scoped, justified edits.\n"
        f"- Refused idea: `reject {path} --approach A --why W`. Will not finish: `close {path} --reason R`"
        f"{_landing_text(config) if config else ''}"
    )


def format_graph_summary(graph: dict[str, Any], state_path: Path | None = None) -> str:
    """Render a compact deterministic auto-graph block for dispatch preambles."""
    nodes = graph.get("nodes", [])
    verify_node = next((n for n in nodes if n.get("id") == "verify"), {})
    gate_kind = verify_node.get("gate_kind", "command")
    cmd = verify_node.get("verify_cmd")
    gate_detail = shlex.join(cmd) if isinstance(cmd, list) else cmd
    if not gate_detail:
        gate_detail = f"no command gate: {verify_node.get('gate_note') or 'no verify_cmd provided'}"
    exec_nodes = [n for n in nodes if n.get("kind") == "loop"]
    if len(exec_nodes) > 1:
        topology = f"[{', '.join(n['id'] for n in exec_nodes)}] -> verify -> done (fail loops back, gap -> builder)"
        worker_parts = []
        for n in exec_nodes:
            w_stack = n.get("stack") or []
            suffix = f" + {', '.join(w_stack)}" if w_stack else ""
            worker_parts.append(f"`{n['id']}`: `{n.get('skill', 'workflow')}`{suffix}")
        skill_line = f"- Worker skills: {'; '.join(worker_parts)}"
    else:
        topology = "execute -> verify -> done (fail loops back, gap -> builder)"
        node = exec_nodes[0] if exec_nodes else verify_node
        stack = node.get("stack") or []
        stack_text = ", ".join(stack) if stack else "none"
        skill_line = f"- Primary skill: `{node.get('skill', 'workflow')}` | Attached stack: {stack_text}"
    if gate_kind == "command":
        gate_line = f"- Hard gate: `command` — `{gate_detail}` (no skills)"
    else:
        gate_line = f"- Hard gate: `rubric` — {gate_detail} (grader skill: `{verify_node.get('skill', 'workflow')}`)"
    build = graph.get("build") or {"mode": "off", "why": "small task"}
    if build["mode"] == "off":
        gate_line += f'\n- Blind build: off ({build["why"]}). `"build": "blind"` turns it on.'
    track = '- Track/resume: `python3 "$SDIR/graph-loop.py" compile-route --json-file <route.json> --init-dir .graph`'
    return (
        f"**Auto Graph Plan** (`scripts/graph-loop.py`): `{topology}`\n"
        f"{skill_line}\n"
        f"{gate_line}\n"
        f"{_run_steps_text(graph, state_path) if state_path else track}"
    )


def _dependency_map(graph: dict[str, Any]) -> dict[str, list[str]]:
    """Map each node to the nodes it waits for: sources of its pass/always edges.

    Node order in the file never matters. Builder nodes run out of band on a gap,
    so edges from them are returns, not prerequisites.
    """
    kinds = {n["id"]: n.get("kind") for n in graph["nodes"]}
    deps: dict[str, list[str]] = {nid: [] for nid in kinds}
    for edge in graph.get("edges", []):
        src, dst = edge["from"], edge["to"]
        if edge.get("when", "pass") in FORWARD and kinds[src] != "builder" and src not in deps[dst]:
            deps[dst].append(src)
    return deps


def init_state(graph: dict[str, Any], state_dir: Path, run_id: str | None = None) -> tuple[Path, dict[str, Any]]:
    """Validate graph, create run directory, persist state.json, and log start event."""
    errors = validate_graph(graph)
    if errors:
        raise ValueError("invalid graph: " + "; ".join(errors))

    if run_id is not None and not _RUN_ID_RE.fullmatch(run_id):
        raise ValueError(f"invalid run id {run_id!r}: use letters, digits, '.', '_' and '-'")
    ts_slug = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = run_id or f"{ts_slug}-{_slug(graph['goal'])}"
    state_dir.mkdir(parents=True, exist_ok=True)
    rid, attempt = base, 1
    while True:
        run_dir = state_dir / rid
        try:
            run_dir.mkdir()
            break
        except FileExistsError:
            if run_id is not None:
                raise ValueError(
                    f"run {rid!r} already exists: resume {run_dir / 'state.json'} or pass another --run-id"
                ) from None
            attempt += 1
            rid = f"{base}-{attempt}"
    _keep_out_of_git(state_dir if state_dir.name == STATE_DIR_NAME else run_dir)
    state_path = run_dir / "state.json"
    events_path = run_dir / "events.jsonl"

    node_states: dict[str, dict[str, Any]] = {}
    for node in graph["nodes"]:
        nid = node["id"]
        kind = node["kind"]
        node_states[nid] = {
            "id": nid,
            "kind": kind,
            "skill": node.get("skill", "workflow"),
            "status": "pending",
            "iterations": 0,
            "max_iterations": node.get("max_iterations", DEFAULT_MAX_NODE_ITERATIONS[kind]),
            "last_result": None,
            "last_reason": None,
            "last_evidence": None,
        }

    state: dict[str, Any] = {
        "run_id": rid,
        "goal": graph["goal"],
        "status": "running",
        "created_at": _utc_now(),
        "updated_at": _utc_now(),
        "total_iterations": 0,
        "max_total_iterations": graph.get("max_total_iterations", DEFAULT_MAX_TOTAL_ITERATIONS),
        "events_path": str(events_path.resolve()),
        "session_id": _session_id(),
        "base": _take_baseline(run_dir.resolve()),
        "graph": graph,
        "nodes": node_states,
        "gaps": [],
        "rejected": [],
        "allowed_edits": [],
        "strategy": {"required": "initial" if graph.get("strategy_checkpoint") else None, "failures": 0, "history": []},
    }
    _update_run_status(state)
    _save_json(state_path, state)
    _append_event(
        events_path,
        {
            "ts": _utc_now(),
            "run_id": rid,
            "event": "run_init",
            "node_id": None,
            "iteration": 0,
            "result": None,
            "reason": "initialized",
            "duration_ms": 0,
        },
    )
    return state_path, state


def _edge_whens(graph: dict[str, Any], src: str, dst: str) -> set[str]:
    return {e.get("when", "pass") for e in graph.get("edges", []) if e["from"] == src and e["to"] == dst}


def ready_nodes(state: dict[str, Any]) -> list[str]:
    """Return the node IDs that may advance now.

    A `pass` dependency needs its source done. An `always` dependency also accepts a
    source that is blocked, so a cleanup or report node still runs after a failure;
    once anything is blocked, only those nodes stay ready.
    """
    graph, nodes = state["graph"], state["nodes"]
    if state.get("strategy", {}).get("required"):
        return []
    if state["status"] == "closed" or state["total_iterations"] >= state["max_total_iterations"]:
        return []
    deps = _dependency_map(graph)
    any_blocked = any(n["status"] == "blocked" for n in nodes.values())
    ready: list[str] = []
    for nid, nstate in nodes.items():
        if nstate["kind"] == "builder":
            if nstate["status"] == "escalated" and not any_blocked:
                ready.append(nid)
            continue
        waiting_on = nstate.get("waiting_on")
        if nstate["status"] != "pending" or (waiting_on and nodes[waiting_on]["status"] == "escalated"):
            continue
        after_failure = False
        for dep in deps[nid]:
            status = nodes[dep]["status"]
            if status == "blocked" and "always" in _edge_whens(graph, dep, nid):
                after_failure = True
            elif status != "done":
                break
        else:
            if after_failure or not any_blocked:
                ready.append(nid)
    return ready


def _not_ready_reason(state: dict[str, Any], node_id: str) -> str:
    nstate = state["nodes"][node_id]
    if state["status"] == "closed":
        return "the run is closed"
    if state.get("strategy", {}).get("required"):
        return "strategic review required: run review-strategy before continuing"
    if state["total_iterations"] >= state["max_total_iterations"]:
        return "the run's iteration budget is spent"
    if nstate["status"] in {"done", "blocked"}:
        return f"it is already {nstate['status']}"
    if any(n["status"] == "blocked" for n in state["nodes"].values()):
        return "the run is blocked"
    if nstate["kind"] == "builder":
        return "a builder runs only after a gap"
    waiting_on = nstate.get("waiting_on")
    if waiting_on and state["nodes"][waiting_on]["status"] == "escalated":
        return f"it waits for {waiting_on}"
    waits = [d for d in _dependency_map(state["graph"])[node_id] if state["nodes"][d]["status"] != "done"]
    return f"it waits for {', '.join(waits)}"


def _require_ready(state: dict[str, Any], node_id: str) -> dict[str, Any]:
    """Return the node definition, or refuse a node whose turn has not come."""
    if node_id not in state["nodes"]:
        raise ValueError(f"unknown node: {node_id!r}")
    ready = ready_nodes(state)
    if node_id not in ready:
        raise ValueError(
            f"node {node_id!r} is not ready: {_not_ready_reason(state, node_id)} (ready: {', '.join(ready) or 'none'})"
        )
    return next(n for n in state["graph"]["nodes"] if n["id"] == node_id)


def _update_run_status(state: dict[str, Any]) -> None:
    nodes = state["nodes"]
    required = [n for n in nodes.values() if n["kind"] != "builder"]
    if state.get("strategy", {}).get("required") or any(n["status"] == "blocked" for n in nodes.values()):
        state["status"] = "blocked"
    elif all(n["status"] == "done" for n in required):
        state["status"] = "done"
    elif state["total_iterations"] >= state["max_total_iterations"]:
        state["status"] = "blocked"
    else:
        state["status"] = "running"


def _touch(node_state: dict[str, Any], status: str) -> None:
    """Set a status and a new revision, so a check that started earlier is refused as stale."""
    node_state["status"] = status
    node_state["rev"] = node_state.get("rev", 0) + 1


def _reopen(state: dict[str, Any], targets: list[str]) -> str | None:
    """Set targets and everything downstream of them to pending.

    Return the first finished node that has no iterations left. In that case, block it.
    """
    deps = _dependency_map(state["graph"])
    reopened = [
        nid
        for nid, n in state["nodes"].items()
        if n["kind"] != "builder" and (nid in targets or _ancestors(deps, nid) & set(targets))
    ]
    for nid in reopened:
        nstate = state["nodes"][nid]
        if nstate["status"] == "done" and nstate["iterations"] >= nstate["max_iterations"]:
            _touch(nstate, "blocked")
            return nid
    for nid in reopened:
        _touch(state["nodes"][nid], "pending")
    return None


def _loop_back_targets(state: dict[str, Any], node_def: dict[str, Any]) -> list[str]:
    if any(n["status"] == "blocked" for n in state["nodes"].values()):
        return []  # A cleanup node runs after a failure. It must not revive the blocked node.
    if node_def["kind"] == "builder":
        return []  # A builder has nothing before it. It retries in place while its source waits.
    on_fail = node_def.get("on_fail")
    if on_fail not in ON_FAIL_ACTIONS and on_fail in state["nodes"]:
        return [on_fail]
    edges = state["graph"].get("edges", [])
    return [e["to"] for e in edges if e["from"] == node_def["id"] and e.get("when", "pass") == "fail"]


def advance_state(
    state: dict[str, Any],
    node_id: str,
    result: str,
    evidence: str | None = None,
    reason: str | None = None,
    duration_ms: int = 0,
    retry: list[str] | None = None,
    checked: bool = False,
    rev: int | None = None,
    signature: str | None = None,
) -> dict[str, Any]:
    """Advance one ready node and return the transition summary.

    ``checked`` is set only by run_node_check, which saw the real exit code. ``retry``
    narrows a failure to the earlier nodes that caused it. ``rev`` is the node revision
    the check started from. ``signature`` identifies the failure: the same one
    STALL_LIMIT rounds after it first appeared ends the node before its budget does.
    """
    if result not in RESULTS:
        raise ValueError(f"invalid result {result!r} (expected one of {sorted(RESULTS)})")
    node_def = _require_ready(state, node_id)
    node_state = state["nodes"][node_id]
    if rev is not None and rev != node_state.get("rev", 0):
        raise ValueError(f"node {node_id!r} changed while its check ran: run the check again")
    if result == "pass" and not checked:
        if _has_verify_cmd(node_def.get("verify_cmd")):
            raise ValueError(f"node {node_id!r} has a verify_cmd: only `run-check --node {node_id}` can pass it")
        if node_def["kind"] == "verify" and not (evidence or "").strip():
            raise ValueError(f"rubric node {node_id!r} needs --evidence: say what was checked and what it showed")
    if result == "gap" and node_state["kind"] == "builder":
        raise ValueError(f"builder node {node_id!r} cannot report a gap: use fail")

    back_targets = _loop_back_targets(state, node_def)
    if retry:
        allowed = _ancestors(_dependency_map(state["graph"]), node_id)
        unknown = [r for r in retry if r not in allowed]
        if result != "fail" and not checked:
            raise ValueError("--retry applies only to a fail result")
        if unknown:
            raise ValueError(f"--retry must name nodes before {node_id!r}: {', '.join(unknown)}")
        if any(n["status"] == "blocked" for n in state["nodes"].values()):
            raise ValueError("the run is blocked: --retry cannot reopen it")
        back_targets = list(dict.fromkeys(retry))

    if result != "gap":  # A gap is not an attempt. It is limited to one per node instead.
        node_state["iterations"] += 1
    state["total_iterations"] += 1
    node_state["last_result"] = result
    node_state["last_evidence"] = evidence
    node_state["last_reason"] = reason
    state["updated_at"] = _utc_now()

    on_fail = node_def.get("on_fail")
    is_builder = node_state["kind"] == "builder"
    if result == "fail" and signature is None and reason:
        signature = _signature(f"{reason}\n{evidence or ''}")
    repeated = result == "fail" and signature is not None and signature == node_state.get("fail_signature")
    node_state["stalls"] = node_state.get("stalls", 0) + 1 if repeated else 0
    node_state["fail_signature"] = signature if result == "fail" else None
    stalled = node_state["stalls"] >= STALL_LIMIT
    spent = stalled or node_state["iterations"] >= node_state["max_iterations"]
    transition = result
    if result == "pass":
        _touch(node_state, "done")
        if is_builder:
            for nstate in state["nodes"].values():
                if nstate.get("waiting_on") == node_id:
                    nstate["waiting_on"] = None
            edges = state["graph"].get("edges", [])
            exhausted = _reopen(
                state, [e["to"] for e in edges if e["from"] == node_id and e.get("when", "pass") in FORWARD]
            )
            if exhausted:
                transition = f"max_iterations_exhausted:{exhausted}"
    elif result == "gap":
        transition = _escalate_gap(state, node_id, reason or "capability_gap")
    elif on_fail == "builder" and not is_builder and (spent or not back_targets):
        transition = _escalate_gap(state, node_id, reason or "failed")
    elif spent:
        _touch(node_state, "blocked")
        transition = "stalled" if stalled else "max_iterations_exhausted"
    elif back_targets:
        _touch(node_state, "pending")
        exhausted = _reopen(state, back_targets)
        transition = f"max_iterations_exhausted:{exhausted}" if exhausted else f"loop_back:{','.join(back_targets)}"
    elif on_fail == "stop":
        _touch(node_state, "blocked")
        transition = "stopped_on_fail"
    else:
        # A builder stays escalated, so the node that needs it keeps waiting.
        _touch(node_state, "escalated" if is_builder else "pending")
        transition = "retry"

    _update_run_status(state)
    strategy = state.setdefault("strategy", {"required": None, "failures": 0, "history": []})
    if result == "fail":
        strategy["failures"] += 1
        # Count every actual failed attempt, even when symptoms or nodes change. A genuinely
        # exhausted run still stops; a review does not grant extra iterations.
        if strategy["failures"] >= STRATEGY_FAILURE_LIMIT and state["status"] == "running":
            strategy["required"] = "retry"
            strategy["failed_node"] = node_id
            transition = "strategy_review_required"
            _update_run_status(state)
    event = {
        "ts": _utc_now(),
        "run_id": state["run_id"],
        "event": "node_advance",
        "node_id": node_id,
        "iteration": node_state["iterations"],
        "result": result,
        "transition": transition,
        "next_nodes": ready_nodes(state),
        "run_status": state["status"],
        "reason": reason,
        "stalls": node_state["stalls"],
        "strategy_required": strategy["required"],
        "duration_ms": duration_ms,
    }
    _append_event(Path(state["events_path"]), event)
    return event


def _escalate_gap(state: dict[str, Any], source_id: str, reason: str) -> str:
    """Send a capability gap to a builder node, once per source node. The source waits for it."""
    nodes = state["nodes"]
    if any(g.get("node_id") == source_id for g in state["gaps"]):
        _touch(nodes[source_id], "blocked")
        return "gap_already_escalated"
    state["gaps"].append({"key": f"{source_id}:{reason}", "node_id": source_id, "reason": reason, "ts": _utc_now()})

    edges = state["graph"].setdefault("edges", [])
    wired = [e["to"] for e in edges if e["from"] == source_id and e.get("when") == "gap"]
    target = next(iter(wired or [nid for nid, n in nodes.items() if n["kind"] == "builder"]), None)
    if target is None:
        target = f"builder-{_slug(source_id, 20)}"
        while target in nodes:
            target += "-x"
        state["graph"]["nodes"].append(
            {
                "id": target,
                "kind": "builder",
                "skill": "toolkit",
                "description": f"Auto-escalated builder for gap in {source_id}: {reason}",
                "max_iterations": 1,
                "on_fail": "stop",
                "verify_cmd": list(BUILDER_VERIFY_CMD),
            }
        )
        nodes[target] = {
            "id": target,
            "kind": "builder",
            "skill": "toolkit",
            "status": "pending",
            "iterations": 0,
            "max_iterations": 1,
            "last_result": None,
            "last_reason": None,
            "last_evidence": None,
        }
    note = f"gap from {source_id}: {reason}"
    if nodes[target]["status"] == "escalated":
        note = f"{nodes[target]['last_reason']}; {note}"
    else:
        nodes[target]["iterations"] = 0  # The builder budget covers one escalation.
    nodes[target]["last_reason"] = note
    _touch(nodes[target], "escalated")
    nodes[source_id]["waiting_on"] = target
    _touch(nodes[source_id], "pending")
    return f"escalate_builder:{target}"


def _split_steps(cmd: str) -> list[str]:
    """Split on unquoted `&&`. Refuse any other unquoted shell syntax: no shell runs the command."""
    parts, buf, quote, i = [], "", "", 0
    while i < len(cmd):
        c = cmd[i]
        if c == "\\" and quote != "'" and os.name != "nt":
            buf += cmd[i : i + 2]
            i += 2
            continue
        if quote:
            quote = "" if c == quote else quote
        elif c in "'\"":
            quote = c
        elif cmd.startswith("&&", i):
            parts.append(buf)
            buf = ""
            i += 2
            continue
        elif c in "|&;<>()*?`\n":
            raise ValueError(f"verify_cmd uses shell syntax {c!r}: no shell runs it, so put it in a script")
        if quote != "'" and c == "$" and re.match(r"[A-Za-z_{(]", cmd[i + 1 : i + 2]):
            raise ValueError("verify_cmd uses shell expansion '$': no shell runs it, so put it in a script")
        buf += c
        i += 1
    return [*parts, buf]


def _parse_argv(cmd: str) -> list[str]:
    argv = shlex.split(cmd, posix=(os.name != "nt"))
    if os.name == "nt":
        # On Windows shlex.split(..., posix=False) retains surrounding quotes on tokens.
        argv = [tok[1:-1] if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in {'"', "'"} else tok for tok in argv]
    return argv


def _parse_steps(cmd: str | list[str]) -> list[dict[str, Any]]:
    """Parse a verify_cmd into steps of {argv, env}. A step may be `cd DIR`."""
    if isinstance(cmd, list):
        if not cmd or not all(isinstance(part, str) for part in cmd) or not cmd[0].strip():
            raise ValueError("verify_cmd list must be strings and start with a command")
        if cmd[0] == "cd":
            raise ValueError("verify_cmd list cannot start with cd: use the string form `cd DIR && command`")
        return [{"argv": list(cmd), "env": {}}]
    if not isinstance(cmd, str) or not cmd.strip():
        raise ValueError("verify_cmd must be a non-empty string or argv list")
    steps: list[dict[str, Any]] = []
    for part in _split_steps(cmd):
        argv = _parse_argv(part)
        env: dict[str, str] = {}
        while argv and _ENV_ASSIGN_RE.match(argv[0]):
            key, _, value = argv.pop(0).partition("=")
            env[key] = value
        if not argv:
            raise ValueError("verify_cmd has an empty step")
        if argv[0] == "cd" and len(argv) != 2:
            raise ValueError("verify_cmd: cd takes one directory")
        steps.append({"argv": argv, "env": env})
    if all(step["argv"][0] == "cd" for step in steps):
        raise ValueError("verify_cmd only changes directory: it checks nothing")
    return steps


def _resolve_program(name: str) -> str | None:
    """Find a command on PATH, then beside the running Python (a venv that is not activated)."""
    return shutil.which(name) or shutil.which(name, path=str(Path(sys.executable).parent))


def _run_steps(steps: list[dict[str, Any]], timeout_s: int) -> tuple[str, str, str]:
    """Run steps in order without a shell and stop at the first failure. Return (result, reason, output)."""
    deadline = time.monotonic() + timeout_s
    cwd = Path.cwd()
    output = ""
    for step in steps:
        argv = step["argv"]
        if argv[0] == "cd":
            cwd = cwd / argv[1]
            if not cwd.is_dir():
                raise CheckStartError(f"verify_cmd cannot start: no directory {str(cwd)!r}")
            continue
        program = argv[0] if "/" in argv[0] or os.sep in argv[0] else _resolve_program(argv[0])
        if program is None:
            raise CheckStartError(f"verify_cmd cannot start: {argv[0]!r} is not installed")
        if not Path(program).is_absolute():
            program = str(cwd / program)
        try:
            proc = subprocess.run(
                [program, *argv[1:]],
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(0.001, deadline - time.monotonic()),
                check=False,
                cwd=cwd,
                env={**os.environ, **step["env"]},
            )
        except subprocess.TimeoutExpired:
            return "fail", "timeout", f"{output}\ntimed out after {timeout_s}s".strip()
        except OSError as exc:
            raise CheckStartError(f"verify_cmd cannot start: {exc}") from exc
        output = f"{output}\n{proc.stdout}\n{proc.stderr}".strip()
        if proc.returncode != 0:
            return "fail", f"exit_code={proc.returncode}", output
    return "pass", "exit_code=0", output


def _clip(output: str) -> str:
    """Keep the start and the end: test runners print the verdict last."""
    if len(output) <= MAX_OUTPUT_CHARS:
        return output
    half = MAX_OUTPUT_CHARS // 2
    return f"{output[:half]}\n...[truncated]...\n{output[-half:]}"


def _run_check(state: dict[str, Any], node_id: str, timeout_s: int) -> dict[str, Any]:
    """Run a ready node's verify_cmd. Return the keyword arguments for advance_state."""
    node_def = _require_ready(state, node_id)
    if not _has_verify_cmd(node_def.get("verify_cmd")):
        raise ValueError(f"node {node_id!r} has no verify_cmd: use advance")
    t0 = time.monotonic()
    rev = state["nodes"][node_id].get("rev", 0)
    # A builder writes new skills and references, so only its own gate judges it.
    problems = _guard_changes(state) if node_def["kind"] != "builder" else []
    if problems:
        text = "\n".join(problems)
        return {
            "result": "fail",
            "evidence": _clip(f"{text}\n{GUARD_HELP}"),
            "reason": GUARD_REASON,
            "checked": True,
            "rev": rev,
            "signature": _signature(text),
        }
    try:
        result, reason, output = _run_steps(_parse_steps(node_def["verify_cmd"]), timeout_s)
    except CheckStartError as exc:
        # The check never ran, so the node keeps its iterations.
        _append_event(
            Path(state["events_path"]),
            {
                "ts": _utc_now(),
                "run_id": state["run_id"],
                "event": "check_not_started",
                "node_id": node_id,
                "reason": str(exc),
            },
        )
        raise
    return {
        "result": result,
        "evidence": _clip(output),
        "reason": reason,
        "duration_ms": int((time.monotonic() - t0) * 1000),
        "checked": True,
        "rev": rev,
        "signature": _signature(f"{reason}\n{output}"),
    }


def run_node_check(
    state: dict[str, Any], node_id: str, timeout_s: int = DEFAULT_CHECK_TIMEOUT_S, retry: list[str] | None = None
) -> dict[str, Any]:
    """Run a node's verify_cmd without a shell and advance state from the real exit code."""
    return advance_state(state, node_id, retry=retry, **_run_check(state, node_id, timeout_s))


def _report(state: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    """Add what the next attempt needs: the exact failure and the ideas already refused."""
    if event["result"] != "fail":
        return event
    out = {**event, "evidence": state["nodes"][event["node_id"]].get("last_evidence")}
    if event.get("strategy_required"):
        out["hint"] = (
            "Stop retrying. Inspect the real outcome and direct baseline, reconsider the premise, "
            "then record a materially different approach with review-strategy or close the run."
        )
    elif event["stalls"]:
        out["hint"] = f"same failure {event['stalls'] + 1} times: change the approach, do not repeat the fix"
    if state.get("rejected"):
        out["rejected"] = [f"{r['approach']}: {r['why']}" for r in state["rejected"]]
    return out


def _earlier_runs(state_dir: Path, graph: dict[str, Any]) -> list[tuple[Path, dict[str, Any]]]:
    """Return this session's unfinished runs of the same work, newest first.

    That is the same original request or goal, or the same gate when the change guard refused the
    earlier run. A reworded goal must not clear a checkpoint. A shared gate alone proves nothing.
    """

    def gates(g: dict[str, Any]) -> list[Any]:
        return [n["verify_cmd"] for n in g["nodes"] if n["kind"] == "verify" and _has_verify_cmd(n.get("verify_cmd"))]

    session, found = _session_id(), []
    if not session:
        return []
    for path in sorted(state_dir.glob("*/state.json"), reverse=True)[:50]:
        try:
            state = _load_json(path)
        except (OSError, ValueError):
            continue
        if state.get("session_id") != session or state.get("status") == "done":
            continue
        other = state["graph"]
        refused = any(n.get("last_reason") == GUARD_REASON for n in state["nodes"].values())
        same_request = graph.get("request_key") and graph["request_key"] == other.get("request_key")
        if same_request or other.get("goal") == graph["goal"] or (refused and gates(other) == gates(graph)):
            found.append((path, state))
    return found


def _with_unused_build_key(graph: dict[str, Any], state_dir: Path) -> dict[str, Any]:
    """The same request asked again after it was finished is new work, so the old build cannot prove it."""
    key = (graph.get("build") or {}).get("key")
    if not key:
        return graph
    used = 0
    for path in state_dir.glob("*/state.json"):
        with suppress(OSError, ValueError, AttributeError):
            state = _load_json(path)
            other = str((state["graph"].get("build") or {}).get("key") or "")
            used += state.get("status") == "done" and other.partition("-")[0] == key
    return json.loads(json.dumps(graph).replace(key, f"{key}-{used + 1}")) if used else graph


def open_run(decision: dict[str, Any], start: Path) -> tuple[Path, dict[str, Any]] | None:
    """Open a run for a route that has something to enforce. None means it needs no run.

    That is a command gate, parallel workers, or Medium and Complex work. A Simple task with
    no command would only add bookkeeping.
    """
    root = _toplevel(start)
    graph = compile_route(decision)
    gated = any(n["kind"] == "verify" and _has_verify_cmd(n.get("verify_cmd")) for n in graph["nodes"])
    if root is None or not (gated or decision.get("workers") or graph["complexity"] in {"medium", "complex"}):
        return None
    state_dir = root / STATE_DIR_NAME
    graph = _with_unused_build_key(graph, state_dir)
    earlier = _earlier_runs(state_dir, graph)
    for path, state in earlier:
        if state["graph"] == graph and (
            state["status"] == "running" or (state["status"] == "blocked" and state.get("strategy", {}).get("required"))
        ):
            return path, graph
    path, state = init_state(graph, state_dir)
    if earlier:
        # A second try keeps the first one's starting point. A new one would accept
        # whatever the first try did to the tests.
        source, first = min(earlier, key=lambda item: item[1]["created_at"])
        state.update({k: first[k] for k in ("base", "rejected", "allowed_edits") if k in first})
        latest = max(earlier, key=lambda item: item[1]["created_at"])[1]
        if latest.get("strategy"):
            state["strategy"] = latest["strategy"]
            if state["strategy"]["failures"] >= STRATEGY_FAILURE_LIMIT:
                state["strategy"]["required"] = "retry"
            _update_run_status(state)
        if (source.parent / "base").is_dir():
            shutil.copytree(source.parent / "base", path.parent / "base", dirs_exist_ok=True)
        _save_json(path, state)
        _log(state, "baseline_inherited", source=first["run_id"])
    return path, graph


def _format_status(state: dict[str, Any]) -> str:
    lines = [
        f"run_id: {state['run_id']}",
        f"goal: {state['goal']}",
        f"status: {state['status']}",
        f"iterations: {state['total_iterations']}/{state['max_total_iterations']}",
        f"ready: {', '.join(ready_nodes(state)) or 'none'}",
        "nodes:",
    ]
    for nid, n in state["nodes"].items():
        extra = f" ({n['last_reason']})" if n.get("last_reason") else ""
        lines.append(
            f"  - {nid} [{n['kind']}] status={n['status']} iter={n['iterations']}/{n['max_iterations']} skill={n['skill'] or 'none'}{extra}"
        )
    strategy = state.get("strategy", {})
    if strategy.get("required"):
        lines.append(f"strategic review required ({strategy['required']}): run review-strategy before continuing")
    if strategy.get("history"):
        lines.append(f"last strategic approach: {strategy['history'][-1]['approach']}")
    if state.get("gaps"):
        lines.append("gaps:")
        for gap in state["gaps"]:
            lines.append(f"  - {gap['node_id']}: {gap['reason']}")
    if state.get("rejected"):
        lines.append("rejected (do not repeat):")
        lines.extend(f"  - {r['approach']}: {r['why']}" for r in state["rejected"])
    if state.get("allowed_edits"):
        lines.append("allowed edits:")
        lines.extend(f"  - {e['path']}: {e['reason']}" for e in state["allowed_edits"])
    if state.get("closed_reason"):
        lines.append(f"closed: {state['closed_reason']}")
    return "\n".join(lines) + "\n"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Deterministic task graph and bounded-loop runner.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate", help="Validate a graph JSON file.")
    p_val.add_argument("graph", type=Path)

    p_scaf = sub.add_parser("scaffold-default", help="Emit the default execute -> verify -> builder graph.")
    p_scaf.add_argument("--goal", required=True)
    p_scaf.add_argument("--skill", default="workflow")
    p_scaf.add_argument("--verify-cmd", default=None)
    p_scaf.add_argument("--max-iterations", type=int, default=3)
    p_scaf.add_argument("--out", type=Path, default=None)

    p_comp = sub.add_parser("compile-route", help="Compile a /do or /d route JSON into a validated task graph.")
    p_comp.add_argument("--json-file", type=Path, required=True)
    p_comp.add_argument("--out", type=Path, default=None)
    p_comp.add_argument("--init-dir", type=Path, default=None)
    p_comp.add_argument("--run-id", default=None)

    p_init = sub.add_parser("init", help="Initialize a resumable graph run.")
    p_init.add_argument("graph", type=Path)
    p_init.add_argument("--state-dir", type=Path, default=Path(".graph"))
    p_init.add_argument("--run-id", default=None)

    p_status = sub.add_parser("status", help="Inspect current run status.")
    p_status.add_argument("state", type=Path)
    p_status.add_argument("--json", action="store_true", dest="as_json")

    p_adv = sub.add_parser("advance", help="Advance a node with pass, fail, or gap.")
    p_adv.add_argument("state", type=Path)
    p_adv.add_argument("--node", required=True)
    p_adv.add_argument("--result", required=True, choices=sorted(RESULTS))
    p_adv.add_argument("--evidence", default=None)
    p_adv.add_argument("--reason", default=None)
    p_adv.add_argument(
        "--retry", action="append", metavar="NODE", help="On fail, loop back to this earlier node only (repeatable)."
    )

    p_chk = sub.add_parser("run-check", help="Run a node's verify_cmd and advance state.")
    p_chk.add_argument("state", type=Path)
    p_chk.add_argument("--node", required=True)
    p_chk.add_argument("--timeout", type=int, default=DEFAULT_CHECK_TIMEOUT_S)
    p_chk.add_argument(
        "--retry", action="append", metavar="NODE", help="If the check fails, loop back to this earlier node only."
    )

    p_strategy = sub.add_parser(
        "review-strategy", help="Record direct baseline and outcome before work or after failures."
    )
    p_strategy.add_argument("state", type=Path)
    p_strategy.add_argument(
        "--baseline", required=True, help="Direct result/evidence, or specific reason it cannot be exercised."
    )
    p_strategy.add_argument(
        "--outcome-check", required=True, help="Observable user outcome, independent of the process metrics."
    )
    p_strategy.add_argument("--assumption", required=True, help="Premise to test; after failure, what might be wrong.")
    p_strategy.add_argument(
        "--approach", required=True, help="Smallest approach; after failure, materially different next approach."
    )

    p_rej = sub.add_parser("reject", help="Record an approach that was refused, so no later attempt repeats it.")
    p_rej.add_argument("state", type=Path)
    p_rej.add_argument("--approach", required=True)
    p_rej.add_argument("--why", required=True)

    p_allow = sub.add_parser("allow-edit", help="Record why the task needs an edit that the change guard refuses.")
    p_allow.add_argument("state", type=Path)
    p_allow.add_argument("--path", required=True, help="One path or glob, relative to the repository root.")
    p_allow.add_argument("--reason", required=True)

    p_close = sub.add_parser("close", help="End a run that will not finish, and record why.")
    p_close.add_argument("state", type=Path)
    p_close.add_argument("--reason", required=True)

    return parser


def _reopen_guarded(state: dict[str, Any]) -> None:
    """Give a gate that only the change guard refused one more try, and everything after it."""
    nodes, deps = state["nodes"], _dependency_map(state["graph"])
    refused = {nid for nid, n in nodes.items() if n["last_result"] == "fail" and n["last_reason"] == GUARD_REASON}
    for nid, nstate in nodes.items():
        if nid in refused or (nstate["status"] == "done" and _ancestors(deps, nid) & refused):
            _touch(nstate, "pending")
            nstate["stalls"] = 0
            nstate["iterations"] = min(nstate["iterations"], nstate["max_iterations"] - 1)
        elif refused and nstate["status"] == "blocked" and nstate["last_result"] == "pass":
            _touch(nstate, "done")  # The refused gate sent it back with no tries left. Its work still stands.
    _update_run_status(state)
    strategy = state.get("strategy", {})
    if state["status"] == "running" and strategy.get("failures", 0) >= STRATEGY_FAILURE_LIMIT:
        strategy["required"] = "retry"
        _update_run_status(state)


def review_strategy(
    state: dict[str, Any], baseline: str, outcome_check: str, assumption: str, approach: str
) -> dict[str, Any]:
    """Record product evidence and a strategy decision; do not waive any acceptance gate or iteration cap."""
    if state["status"] not in OPEN_STATUSES:
        raise ValueError(f"the run is already {state['status']}")
    fields = {
        "baseline": baseline.strip(),
        "outcome_check": outcome_check.strip(),
        "assumption": assumption.strip(),
        "approach": approach.strip(),
    }
    if any(value.casefold() in {"", "...", "-", "n/a", "none", "unknown"} for value in fields.values()):
        raise ValueError("review-strategy needs substantive text in every option")
    strategy = state.setdefault("strategy", {"required": None, "failures": 0, "history": []})
    history = strategy["history"]
    if strategy["failures"] and history:
        previous = " ".join(history[-1]["approach"].casefold().split())
        if " ".join(fields["approach"].casefold().split()) == previous:
            raise ValueError(
                "repeating the previous approach does not resolve the strategic review; change the premise or close"
            )
    record = {
        **fields,
        "kind": strategy["required"] or "voluntary",
        "failed_attempts": strategy["failures"],
        "ts": _utc_now(),
    }
    history.append(record)
    strategy["required"], strategy["failures"] = None, 0
    strategy.pop("failed_node", None)
    state["updated_at"] = _utc_now()
    _update_run_status(state)
    return _log(state, "strategy_review", **record, run_status=state["status"], next_nodes=ready_nodes(state))


def _record(state: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    """Apply reject, allow-edit, or close."""
    if state["status"] not in OPEN_STATUSES:
        raise ValueError(f"the run is already {state['status']}")
    fields = {k: getattr(args, k).strip() for k in ("approach", "why", "path", "reason") if hasattr(args, k)}
    if not all(fields.values()):
        raise ValueError(f"{args.command} needs text in every option")
    if args.command == "reject":
        state.setdefault("rejected", []).append(fields)
    elif args.command == "allow-edit":
        if fields["path"].strip("*/.") == "":
            raise ValueError("--path must name a file or folder, not the whole repository")
        state.setdefault("allowed_edits", []).append(fields)
        if state["status"] == "blocked":
            _reopen_guarded(state)
    else:
        state["status"], state["closed_reason"] = "closed", fields["reason"]
    state["updated_at"] = _utc_now()
    return _log(
        state, args.command.replace("-", "_"), **fields, run_status=state["status"], next_nodes=ready_nodes(state)
    )


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "validate":
            graph = _load_json(args.graph)
            errors = validate_graph(graph)
            if errors:
                for err in errors:
                    print(f"[graph-loop] ERROR: {err}", file=sys.stderr)
                return 1
            print(f"[graph-loop] valid ({len(graph['nodes'])} nodes, {len(graph.get('edges', []))} edges)")
            return 0

        if args.command == "scaffold-default":
            graph = scaffold_default_graph(
                goal=args.goal,
                skill=args.skill,
                verify_cmd=args.verify_cmd,
                max_iterations=args.max_iterations,
            )
            payload = json.dumps(graph, indent=2) + "\n"
            if args.out:
                _write_graph(args.out, graph)
                print(f"[graph-loop] wrote {args.out}")
            else:
                sys.stdout.write(payload)
            return 0

        if args.command == "compile-route":
            decision = _load_json(args.json_file)
            graph = compile_route(decision)
            if args.out:
                _write_graph(args.out, graph)
            if args.init_dir:
                state_path, state = init_state(graph, args.init_dir, run_id=args.run_id)
                print(
                    json.dumps(
                        {
                            "state_path": str(state_path),
                            "run_id": state["run_id"],
                            "ready": ready_nodes(state),
                            "strategy_required": state["strategy"]["required"],
                        }
                    )
                )
            else:
                sys.stdout.write(json.dumps(graph, indent=2) + "\n")
            return 0

        if args.command == "init":
            graph = _load_json(args.graph)
            state_path, state = init_state(graph, args.state_dir, run_id=args.run_id)
            print(
                json.dumps(
                    {
                        "state_path": str(state_path),
                        "run_id": state["run_id"],
                        "ready": ready_nodes(state),
                        "strategy_required": state["strategy"]["required"],
                    }
                )
            )
            return 0

        if args.command == "status":
            state = _load_state(args.state)
            if args.as_json:
                out = {
                    "run_id": state["run_id"],
                    "status": state["status"],
                    "total_iterations": state["total_iterations"],
                    "max_total_iterations": state["max_total_iterations"],
                    "ready": ready_nodes(state),
                    "nodes": state["nodes"],
                    "gaps": state.get("gaps", []),
                    "rejected": state.get("rejected", []),
                    "allowed_edits": state.get("allowed_edits", []),
                    "strategy": state.get("strategy", {}),
                }
                print(json.dumps(out, indent=2))
            else:
                sys.stdout.write(_format_status(state))
            return 0

        if args.command == "advance":
            with _state_lock(args.state):
                state = _load_state(args.state)
                if args.result == "pass" and state["nodes"].get(args.node, {}).get("kind") == "verify":
                    problems = _guard_changes(state)
                    if problems:
                        raise ValueError("the change moves the goal: " + "; ".join(problems) + f". {GUARD_HELP}")
                event = advance_state(
                    state, args.node, args.result, evidence=args.evidence, reason=args.reason, retry=args.retry
                )
                _save_json(args.state, state)
            print(json.dumps(_report(state, event)))
            return 0

        if args.command == "review-strategy":
            with _state_lock(args.state):
                state = _load_state(args.state)
                event = review_strategy(state, args.baseline, args.outcome_check, args.assumption, args.approach)
                _save_json(args.state, state)
            print(json.dumps(event))
            return 0

        if args.command in {"reject", "allow-edit", "close"}:
            with _state_lock(args.state):
                state = _load_state(args.state)
                event = _record(state, args)
                _save_json(args.state, state)
            print(json.dumps(event))
            return 0

        if args.command == "run-check":
            # The command runs outside the lock so a slow check never stalls other workers.
            # advance_state checks readiness again, so a second run of the same check is refused.
            outcome = _run_check(_load_state(args.state), args.node, args.timeout)
            with _state_lock(args.state):
                state = _load_state(args.state)
                event = advance_state(state, args.node, retry=args.retry, **outcome)
                _save_json(args.state, state)
            print(json.dumps(_report(state, event)))
            return 0 if event["result"] == "pass" else 1

    except FileNotFoundError as exc:
        print(f"[graph-loop] file not found: {exc}", file=sys.stderr)
        return 2
    except CheckStartError as exc:
        print(f"[graph-loop] {exc}. Fix the command in the graph, then init a new run", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"[graph-loop] {exc}", file=sys.stderr)
        return 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
