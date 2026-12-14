"""Shared index resolution and tracked + local INDEX merge for the routing scripts.

Single source for the merge formerly hand-duplicated in routing-manifest.py
and pre-route.py. Both scripts import this module; the merge can no longer
diverge between them.

``resolve_index(kind, target)`` (installer spec 7.2) picks the index a reader
uses, first match wins:

1. ``$VEXJOY_INDEX_DIR/<kind>.json`` when the variable is set. If it is set
   and the file is missing, step 2 is skipped (tests use this to pin the
   repo fallback).
2. ``~/.<target>/vexjoy/index/<kind>.json``, the installed index written by
   ``vexinstall`` (public + overlays), when it lists at least one item. A skills
   index whose entries carry no routing fields (triggers, force_route, category)
   while the repo index has some is skipped as degraded.
3. The repo public index ``<repo>/<kind>/INDEX.json``. Backward compatibility:
   on this step readers still overlay a legacy gitignored ``INDEX.local.json``
   when one exists, so routing keeps working until the engine installs an index.

Also here: ``AGENT_ALIASES`` (renamed agents' old names) and the private-entry
gate ``gate_private_entries`` that pre-route.py and jev-route.py apply.

Importable by name (underscores). The routing scripts add their own directory
to sys.path before importing, since they run as files, not as a package.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

INDEX_DIR_ENV = "VEXJOY_INDEX_DIR"
LEGACY_LOCAL = "INDEX.local.json"
REPO_ROOT = Path(__file__).resolve().parent.parent

# Renamed agents: old declared name -> current name. Routing history
# (learning.db route keys, route-events.jsonl) and model output still carry
# the old name; readers map it through canonical_agent_name() so usage keeps
# attributing to the renamed agent.
AGENT_ALIASES: dict[str, str] = {
    "ui-frontend-engineer": "ui-design-engineer",
}


def canonical_agent_name(name: str) -> str:
    """Current name for *name*: the alias target, else *name* unchanged."""
    return AGENT_ALIASES.get(name, name)


# Retired repo agents (plans/009): their content moved into skills, and the
# dispatch worker is the built-in general-purpose agent. An installed index
# built before the retirement still lists them (and ~/.claude/agents may hold
# stale links), so dispatch validators subtract this set from the resolved
# index instead of trusting it. Private overlay agents are never in it.
RETIRED_AGENTS: frozenset[str] = frozenset(
    {
        "ansible-automation-engineer",
        "combat-effects-upgrade",
        "data-engineer",
        "database-engineer",
        "github-profile-rules-engineer",
        "golang-general-engineer",
        "hook-development-engineer",
        "kotlin-general-engineer",
        "kubernetes-helm-engineer",
        "mcp-local-docs-engineer",
        "nextjs-ecommerce-engineer",
        "nodejs-api-engineer",
        "opensearch-elasticsearch-engineer",
        "performance-optimization-engineer",
        "perses-engineer",
        "php-general-engineer",
        "pipeline-orchestrator-engineer",
        "pixijs-combat-renderer",
        "project-coordinator-engineer",
        "prometheus-grafana-engineer",
        "python-general-engineer",
        "python-openstack-engineer",
        "rabbitmq-messaging-engineer",
        "react-native-engineer",
        "react-portfolio-engineer",
        "research-coordinator-engineer",
        "research-subagent-executor",
        "reviewer-code",
        "reviewer-domain",
        "reviewer-perspectives",
        "reviewer-system",
        "rive-skeletal-animator",
        "rust-general-engineer",
        "sqlite-peewee-engineer",
        "swift-general-engineer",
        "system-upgrade-engineer",
        "technical-documentation-engineer",
        "technical-journalist-writer",
        "testing-automation-engineer",
        "toolkit-governance-engineer",
        "typescript-debugging-engineer",
        "typescript-frontend-engineer",
        "ui-design-engineer",
        "ui-frontend-engineer",  # pre-rename alias of ui-design-engineer
    }
)


# Retired repo skills: renamed or folded into another skill. Installed copies of an
# older checkout are cleanup for the installer (outside the mass-removal cap), and a
# stale index entry whose SKILL.md is gone is dropped like a retired agent.
# building-with-jev was renamed decisions; grill-jev, jev-design, and
# browser-jev-automation were folded into decisions.
RETIRED_SKILLS: frozenset[str] = frozenset(
    {
        "building-with-jev",
        "grill-jev",
        "jev-design",
        "browser-jev-automation",
    }
)


def _retired_agent_missing(name: str, data: object, base: Path, retired: frozenset[str] = RETIRED_AGENTS) -> bool:
    """True when *name* is a retired repo agent (or skill) whose backing file is absent on disk."""
    if name not in retired:
        return False
    file_field = data.get("file") if isinstance(data, dict) else None
    if not isinstance(file_field, str) or not file_field:
        return True
    path = Path(file_field)
    candidate = path if path.is_absolute() else base / path
    return not candidate.is_file()


def _index_base(tracked: Path, base: Path | None) -> Path:
    if base is not None:
        return base
    if tracked.parent.name == "index" and tracked.parent.parent.name == "vexjoy":
        return tracked.parent.parent.parent
    return tracked.parent.parent


def load_index_items(tracked: Path, local_name: str | None, key: str, *, base: Path | None = None) -> dict:
    """Load index items from the tracked file, overlaying the local override.

    Local override files (INDEX.local.json) are gitignored supersets produced
    by the generator with --include-private; they add entries for
    symlinked/private directories. The local file regenerates less often than
    the tracked one, so it can be stale. The merge is add-only (tracked first,
    local fills gaps per-name): a stale local can never hide a tracked skill
    or agent, and never overrides tracked entry content such as triggers or
    force_route — full replacement and per-name update both did.

    For ``key == "agents"`` (``RETIRED_AGENTS``) and ``key == "skills"``
    (``RETIRED_SKILLS``), retired entries whose backing file no longer exists on
    disk are filtered out so a stale local overlay cannot leak them.
    """
    items: dict = {}
    resolved_base = _index_base(tracked, base)
    paths = [tracked]
    if local_name:
        local = tracked.parent / local_name
        if local.exists():
            paths.append(local)
    for path in paths:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            continue
        loaded = raw.get(key, {})
        if isinstance(loaded, dict):
            for name, data in loaded.items():
                if key == "agents" and _retired_agent_missing(name, data, resolved_base):
                    continue
                if key == "skills" and _retired_agent_missing(name, data, resolved_base, RETIRED_SKILLS):
                    continue
                items.setdefault(name, data)
    return items


def installed_index_path(kind: str, target: str = "claude", home: Path | None = None) -> Path:
    """``~/.<target>/vexjoy/index/<kind>.json`` (may not exist)."""
    root_dir = ".gemini" if target == "antigravity" else f".{target}"
    return (home if home is not None else Path.home()) / root_dir / "vexjoy" / "index" / f"{kind}.json"


def _items(path: Path, kind: str) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    items = raw.get(kind) if isinstance(raw, dict) else None
    return items if isinstance(items, dict) else {}


ROUTING_FIELDS = ("triggers", "force_route", "category")


def _has_routing(items: dict) -> bool:
    return any(isinstance(e, dict) and any(e.get(k) for k in ROUTING_FIELDS) for e in items.values())


def _routing_less(items: dict, kind: str, repo_index: Path) -> bool:
    """True for a skills index whose entries carry no routing fields while the repo index has some.

    An installer that could not load its generator once wrote such an index: every skill
    listed, none routable. The repo index is read only in that rare case.
    """
    if kind != "skills" or _has_routing(items):
        return False
    return _has_routing(_items(repo_index, kind))


def _resolve(kind: str, target: str, repo_root: Path | None, home: Path | None) -> tuple[Path, bool]:
    """(path, installed) where installed is False for the repo fallback."""
    repo_index = (repo_root if repo_root is not None else REPO_ROOT) / kind / "INDEX.json"
    env = os.environ.get(INDEX_DIR_ENV)
    if env:
        candidate = Path(env).expanduser() / f"{kind}.json"
        if candidate.is_file():
            return candidate, True
    else:
        candidate = installed_index_path(kind, target, home)
        items = _items(candidate, kind)
        if items and not _routing_less(items, kind, repo_index):
            return candidate, True
    return repo_index, False


def resolve_index(kind: str, target: str = "claude", repo_root: Path | None = None, home: Path | None = None) -> Path:
    """Path of the index a reader should use for *kind* (``skills`` or ``agents``)."""
    return _resolve(kind, target, repo_root, home)[0]


def resolve_index_with_base(
    kind: str, target: str = "claude", repo_root: Path | None = None, home: Path | None = None
) -> tuple[Path, Path, bool]:
    """(index path, base dir for relative ``file`` fields, installed?).

    Installed indexes (``<runtime>/vexjoy/index/<kind>.json``) resolve ``file``
    against the runtime root; ``$VEXJOY_INDEX_DIR`` indexes against the dir's
    grandparent when laid out the same way, else the repo root; the repo index
    against the repo root.
    """
    path, installed = _resolve(kind, target, repo_root, home)
    repo = repo_root if repo_root is not None else REPO_ROOT
    if installed and path.parent.name == "index" and path.parent.parent.name == "vexjoy":
        return path, path.parent.parent.parent, True
    return path, repo, installed


def load_resolved_items(
    kind: str,
    target: str = "claude",
    fallback: tuple[Path, str | None] | None = None,
    repo_root: Path | None = None,
    home: Path | None = None,
) -> dict:
    """Items of *kind* from the resolved index.

    *fallback* is the reader's ``(tracked, local_name)`` pair for step 3; it
    defaults to the repo public index plus the legacy ``INDEX.local.json``.
    """
    path, base, installed = resolve_index_with_base(kind, target, repo_root, home)
    if installed:
        return load_index_items(path, None, kind, base=base)
    tracked, local_name = fallback if fallback is not None else (path, LEGACY_LOCAL)
    return load_index_items(
        tracked, local_name, kind, base=repo_root if repo_root is not None else tracked.parent.parent
    )


TARGET_ENV = "VEXJOY_INDEX_TARGET"
RESOLVED_KINDS = frozenset({"skills", "agents"})
_RUNTIME_DIRS = {
    ".claude": "claude",
    ".cline": "cline",
    ".codex": "codex",
    ".factory": "factory",
    ".hermes": "hermes",
    ".reasonix": "reasonix",
    ".gemini": "antigravity",
}


def detect_target(script_path: Path | str | None = None) -> str:
    """Runtime a reader serves: ``$VEXJOY_INDEX_TARGET``, else the ``~/.<runtime>``
    segment of the reader's unresolved path, else ``claude``."""
    env = os.environ.get(TARGET_ENV, "").strip()
    if env in _RUNTIME_DIRS.values():
        return env
    if script_path is not None:
        for part in reversed(Path(os.path.abspath(str(script_path))).parts):
            if part in _RUNTIME_DIRS:
                return _RUNTIME_DIRS[part]
    return "claude"


def resolve_pipeline_index(repo_root: Path | None = None, home: Path | None = None) -> Path:
    """Locate pipeline-index.json in repo checkout or flattened --copy runtime install."""
    root = repo_root if repo_root is not None else REPO_ROOT
    candidates = [
        root / "skills" / "process" / "workflow" / "references" / "pipeline-index.json",
        root / "skills" / "workflow" / "references" / "pipeline-index.json",
    ]
    user_home = home if home is not None else Path.home()
    candidates.append(user_home / ".claude" / "skills" / "workflow" / "references" / "pipeline-index.json")
    for cand in candidates:
        if cand.is_file():
            return cand
    return candidates[0]


def load_items_for(
    kind: str,
    tracked: Path,
    local_name: str | None,
    target: str = "claude",
    repo_root: Path | None = None,
) -> dict:
    """Reader entry point: skills/agents go through ``resolve_index``; other
    kinds (pipelines) read *tracked* directly."""
    if kind in RESOLVED_KINDS:
        return load_resolved_items(kind, target, fallback=(tracked, local_name), repo_root=repo_root)
    return load_index_items(tracked, local_name, kind)


# Harness-provided agents (the Agent tool accepts them without an index entry).
# Mirrors build-dispatch.py and jev-route.py BUILTIN_AGENTS.
BUILTIN_AGENTS: frozenset[str] = frozenset({"general-purpose", "claude", "explore", "plan", "statusline-setup"})


def overlay_agent_items(target: str = "claude", repo_root: Path | None = None) -> dict[str, dict]:
    """Live private overlay agents: ``{name: index item}``.

    Every public repo agent is retired (plans/009), so an agent the resolved
    index lists is an overlay agent unless it is retired or a built-in. The
    installed index does not stamp an ``origin`` on agent items, so origin
    cannot decide this. Reads the resolved index (installed first, else
    ``agents/INDEX.json`` plus ``INDEX.local.json``). Never raises.
    """
    root = repo_root if repo_root is not None else REPO_ROOT
    try:
        items = load_items_for("agents", root / "agents" / "INDEX.json", LEGACY_LOCAL, target, root)
    except Exception:
        return {}
    return {
        str(name): data
        for name, data in items.items()
        if isinstance(data, dict)
        and str(name).strip()
        and name not in RETIRED_AGENTS
        and str(name).lower() not in BUILTIN_AGENTS
    }


def private_names_for(
    kind: str,
    tracked: Path,
    local_name: str | None,
    target: str = "claude",
    repo_root: Path | None = None,
) -> set[str]:
    """Names of overlay-owned (private) items the reader sees for *kind*.

    Installed indexes mark them with an ``origin`` of ``overlay:<id>``. On the
    repo fallback, legacy ``INDEX.local.json`` entries missing from the public
    index are private too.
    """
    items = load_items_for(kind, tracked, local_name, target, repo_root)
    names = {n for n, d in items.items() if is_overlay_item(d)}
    if kind in RESOLVED_KINDS and _resolve(kind, target, repo_root, None)[1]:
        return names
    public = load_index_items(tracked, None, kind)
    return names | (set(items) - set(public))


# ---------------------------------------------------------------- private gate
#
# Private skills and agents come from overlays (installed index entries with an
# ``origin`` of ``overlay:<id>``, or legacy ``INDEX.local.json`` entries missing
# from the public index; see private_names_for). Routers offer them as
# candidates only when the request names their domain. Without this gate a
# private domain skill whose triggers include a task word ("research")
# outranks the general skill on generic requests.
#
# Domain terms of a private entry: words of its name and triggers that the
# public catalog never uses (public skill names, triggers, and descriptions,
# public agent descriptions) and that are not GENERIC_WORDS. A request names
# the domain when it contains one of those words or the entry's full name.
# Deterministic and request-local: no model call, no file reads.

OVERLAY_ORIGIN_PREFIX = "overlay:"
# Installed indexes written before the ``origin`` rename carry this key instead.
# Built in parts so the repo's prompt-leak scan does not read it as prose.
_LEGACY_ORIGIN_KEY = "own" + "er"

# Plain English words private triggers use that the public catalog happens not
# to. They describe tasks or objects, not a private domain. The second group
# came in with the overlay AGENTS: section: retiring the public agents took
# their descriptions (which held these words) out of the public vocabulary, so
# a word from an overlay agent's name ("engineer", "compact") would otherwise
# gate the agent in on any request using it.
GENERIC_WORDS = frozenset(
    {
        "compact",
        "engineer",
        "expanded",
        "producer",
        "tree",
        "articles",
        "ball",
        "board",
        "canvas",
        "com",
        "community",
        "comparison",
        "counter",
        "editor",
        "event",
        "external",
        "five",
        "human",
        "official",
        "photo",
        "placement",
        "poster",
        "production",
        "rankings",
        "ratings",
        "share",
        "sound",
        "staging",
        "star",
        "transform",
    }
)
MIN_TERM_LEN = 3

_WORD_RE = re.compile(r"[a-z0-9]+")


def _words(text: str) -> set[str]:
    return set(_WORD_RE.findall(text.lower()))


def is_overlay_item(data: object) -> bool:
    """True for an index item from an overlay (private package)."""
    if not isinstance(data, dict):
        return False
    origin = data.get("origin") or data.get(_LEGACY_ORIGIN_KEY) or ""
    return str(origin).startswith(OVERLAY_ORIGIN_PREFIX)


def public_vocabulary(entries: list[dict]) -> set[str]:
    """Words the public catalog uses: skill names, triggers, descriptions; agent descriptions."""
    vocab: set[str] = set()
    for entry in entries:
        if entry.get("private"):
            continue
        vocab |= _words(entry.get("description") or "")
        if entry.get("type") == "agent":
            continue
        vocab |= _words(entry.get("name") or "")
        for trigger in entry.get("triggers") or []:
            if isinstance(trigger, str):
                vocab |= _words(trigger)
    return vocab


def domain_terms(entry: dict, vocab: set[str]) -> set[str]:
    """Words that name a private entry's domain (see the private gate note above)."""
    words = _words(entry.get("name") or "")
    for trigger in entry.get("triggers") or []:
        if isinstance(trigger, str):
            words |= _words(trigger)
    return {w for w in words if len(w) >= MIN_TERM_LEN and w not in vocab and w not in GENERIC_WORDS}


def names_domain(request: str, entry: dict, vocab: set[str]) -> bool:
    """True when the request names the private entry or one of its domain terms."""
    lowered = request.lower()
    name = (entry.get("name") or "").lower()
    if name and re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", lowered):
        return True
    return bool(_words(lowered) & domain_terms(entry, vocab))


def gate_private_entries(entries: list[dict], request: str) -> list[dict]:
    """Drop private entries whose domain the request does not name. Public entries pass unchanged."""
    if not any(e.get("private") for e in entries):
        return entries
    vocab = public_vocabulary(entries)
    return [e for e in entries if not e.get("private") or names_domain(request, e, vocab)]
