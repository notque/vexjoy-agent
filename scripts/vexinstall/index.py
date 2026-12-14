"""Installed skill/agent indexes under ``~/.<target>/vexjoy/index/``.

Reuses the entry builders in scripts/generate-skill-index.py and
scripts/generate-agent-index.py as imported functions. Those scripts' ``main``
functions (which default-write into the repo) are never called.

When a generator cannot load, its index is never written: the previous installed
index stays as it is (or none is written), and the caller reports one line with the
reason code ``index_generator_load_failed``. A description-only index would look
valid while carrying no triggers, so every force-routed skill would stop routing.
"""

from __future__ import annotations

import contextlib
import copy
import functools
import io
import os
import sys
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any

from .adapters import ADAPTERS
from .common import pin_scripts_package, utc_iso
from .fsops import Guard, write_json_if_changed
from .ledger import Ledger, LedgerEntry
from .sources import skill_md_of

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent
_MODULES: dict[str, ModuleType] = {}  # successful loads only; a failed load is retried next call
_LOAD_ERRORS: dict[str, str] = {}  # filename -> "ExcType: message" of its last failed load

LOAD_FAILED = "index_generator_load_failed"
SKILL_GENERATOR = "generate-skill-index.py"
AGENT_GENERATOR = "generate-agent-index.py"
_GENERATORS = {"skills": SKILL_GENERATOR, "agents": AGENT_GENERATOR}

if TYPE_CHECKING:
    from scripts.lib.script_loader import load_script_module
else:
    try:
        from scripts.lib.script_loader import load_script_module
    except ImportError:
        if str(_SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(_SCRIPTS_DIR))
        from lib.script_loader import load_script_module


def _memoize_frontmatter(mod: ModuleType) -> None:
    """Parse each distinct file text once per process: every target indexes the same skills and agents.

    The generators' ``extract_frontmatter(content)`` depends on the text alone (YAML through the
    pure-Python loader, about 5 ms a file), so six targets used to pay six times for one file.
    Callers get a deep copy, so a caller that edits the parsed dict cannot change a later result.
    """
    parse = getattr(mod, "extract_frontmatter", None)
    if not callable(parse):
        return
    cached = functools.lru_cache(maxsize=1024)(parse)

    def extract_frontmatter(content: str) -> object:
        return copy.deepcopy(cached(content))

    mod.__dict__["extract_frontmatter"] = extract_frontmatter


def _try_load(filename: str) -> ModuleType:
    path = _SCRIPTS_DIR / filename
    with contextlib.redirect_stdout(io.StringIO()):
        mod = load_script_module(path, "_vexinstall_" + filename.replace("-", "_")[:-3], cache=False)
    _memoize_frontmatter(mod)
    return mod


def _load(filename: str) -> ModuleType | None:
    """Load a generator script, or None with the reason in ``_LOAD_ERRORS``; never raises.

    Pins the ``scripts`` package to this checkout first (a cwd with its own ``scripts/`` dir
    shadows it), and retries once after re-pinning. Only a success is memoized.
    """
    if filename in _MODULES:
        return _MODULES[filename]
    error = ""
    for _attempt in range(2):
        pin_scripts_package(_SCRIPTS_DIR)
        try:
            mod = _try_load(filename)
        except Exception as exc:
            error = f"{type(exc).__name__}: {str(exc)[:200]}"
            continue
        _MODULES[filename] = mod
        _LOAD_ERRORS.pop(filename, None)
        return mod
    _LOAD_ERRORS[filename] = error
    return None


def load_error(filename: str) -> str:
    """``ExcType: message`` of *filename*'s last failed load, else ``""``."""
    return _LOAD_ERRORS.get(filename, "")


def generator_errors() -> dict[str, str]:
    """{filename: "ExcType: message"} for each index generator that fails to load."""
    return {f: load_error(f) or "unknown error" for f in _GENERATORS.values() if _load(f) is None}


class GeneratorUnavailable(Exception):
    """A generator script failed to load, so its index cannot be built."""

    def __init__(self, kind: str, filename: str, error: str) -> None:
        super().__init__(f"{filename} failed to load: {error}")
        self.kind = kind
        self.filename = filename
        self.error = error


def _require(kind: str) -> ModuleType:
    filename = _GENERATORS[kind]
    mod = _load(filename)
    if mod is None:
        raise GeneratorUnavailable(kind, filename, load_error(filename) or "unknown error")
    return mod


def _skill_entry(mod: ModuleType, dest: Path, skills_rel: str, origin: str) -> dict | None:
    md = skill_md_of(dest)
    if md is None:
        return None
    try:
        text = md.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    with contextlib.redirect_stdout(io.StringIO()):
        fm, _ = mod.extract_frontmatter(text)
    if not fm:
        return None
    entry: dict[str, Any] = dict(mod.build_entry(frontmatter=fm, skill_dir=dest, dir_prefix=skills_rel))
    rel_md = md.relative_to(dest).as_posix()
    entry["file"] = f"{skills_rel}/{dest.name}/{rel_md}"
    entry["origin"] = origin
    return entry


def _agent_entries(mod: ModuleType, agents_dir: Path, runtime_root: Path, owned: dict[str, LedgerEntry]) -> dict:
    names = {Path(d).name for d in owned if d.endswith(".md")}
    agents: dict = {}
    if not agents_dir.is_dir():
        return agents
    with contextlib.redirect_stdout(io.StringIO()):
        raw = mod.generate_index(agents_dir, relative_to=runtime_root, include_private=True)
    for key, entry in raw.get("agents", {}).items():
        if Path(str(entry.get("file", ""))).name in names:
            agents[key] = entry
    return agents


def build(
    home: Path, target: str, ledger: Ledger, problems: list[GeneratorUnavailable] | None = None
) -> dict[str, dict]:
    """Build {kind: index} for one target from its ledger entries.

    A kind whose generator fails to load is left out, so no caller can write it; its
    ``GeneratorUnavailable`` goes into *problems* (raised when *problems* is None).
    """
    adapter = ADAPTERS[target]
    root = adapter.root_path(home)
    owned = ledger.for_target(target)
    out: dict[str, dict] = {}

    def generator(kind: str) -> ModuleType | None:
        try:
            return _require(kind)
        except GeneratorUnavailable as exc:
            if problems is None:
                raise
            problems.append(exc)
            return None

    if adapter.skills and (mod := generator("skills")) is not None:
        skills: dict = {}
        for d, e in sorted(owned.items()):
            if e.kind != "skill":
                continue
            entry = _skill_entry(mod, Path(d), adapter.skills, e.origin)
            if entry is not None:
                skills[Path(d).name] = entry
        out["skills"] = {
            "version": "2.0",
            "generated": utc_iso(),
            "generated_by": "scripts/vexinstall",
            "target": target,
            "skills": skills,
        }
    if adapter.agents and (amod := generator("agents")) is not None:
        agents_owned = {d: e for d, e in owned.items() if e.kind == "agent"}
        out["agents"] = {
            "version": "1.0",
            "generated_by": "scripts/vexinstall",
            "target": target,
            "agents": _agent_entries(amod, root / adapter.agents, root, agents_owned),
        }
    return out


def problem_line(label: str, record: dict) -> str:
    """One stderr line for an index that ``write`` left unwritten, with its reason code."""
    action = "kept previous index" if record["action"] == "kept_previous" else "no index written"
    return (
        f"[{label}] warning: [index] {record['target']} {record['kind']}: {action}:"
        f" {record['generator']} failed to load: {record['error']}"
        f" (reason={record['reason']}; fix the error, rerun ./install.sh, then run vexinstall doctor)"
    )


def write(home: Path, target: str, ledger: Ledger, guard: Guard, problems: list[dict] | None = None) -> list[str]:
    """Write the installed indexes for *target*; returns their paths, current either way.

    An index whose content is unchanged keeps its bytes and its old ``generated`` stamp (only the
    mtime moves), so an idle sync rewrites nothing and the routing-manifest cache, keyed on these
    bytes, stays valid. An index whose generator fails to load is not written (the previous file
    stays) and is not returned; a record with reason ``index_generator_load_failed`` goes into
    *problems*.
    """
    index_dir = ADAPTERS[target].index_dir(home)
    written = []
    failed: list[GeneratorUnavailable] = []
    for kind, data in build(home, target, ledger, failed).items():
        path = index_dir / f"{kind}.json"
        write_json_if_changed(path, data, guard, stamps=("generated",))
        written.append(str(path))
    for exc in failed:
        path = index_dir / f"{exc.kind}.json"
        record = {
            "reason": LOAD_FAILED,
            "target": target,
            "kind": exc.kind,
            "path": str(path),
            "generator": exc.filename,
            "error": exc.error,
            "action": "kept_previous" if path.exists() else "not_written",
        }
        if problems is not None:
            problems.append(record)
    return written


def newest_source_mtime(ledger: Ledger, target: str) -> float:
    """Newest mtime among the source SKILL.md files of *target*'s skills."""
    newest = 0.0
    for e in ledger.for_target(target).values():
        if e.kind != "skill":
            continue
        md = skill_md_of(Path(e.source))
        if md is not None:
            with contextlib.suppress(OSError):
                newest = max(newest, md.stat().st_mtime)
    return newest
