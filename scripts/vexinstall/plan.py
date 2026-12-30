"""Desired state plus diff against disk and ledger. Pure: never writes."""

from __future__ import annotations

import contextlib
import os
import sys
from collections.abc import Collection
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from . import gitutil, stale
from .adapters import ADAPTERS, Adapter, Collision, DesiredEntry, TargetDesire, desired_for, effective_adapter
from .common import (
    DATA_DIRS,
    MASS_REMOVE_FRACTION,
    MASS_REMOVE_MAX,
    SUPPORT_DIRS,
    file_sha256,
    is_dangling,
    is_ignored_name,
    is_inside,
    iter_tree_files,
    realpath,
    tree_sha256,
)
from .ledger import STATUS_STALE, Ledger, LedgerEntry
from .legacy import is_legacy_repo_path
from .profile import EMPTY, Profile
from .sources import OverlayConfig, PublicSources, SourceItem, skill_md_of

# Ops that change disk.
WRITE_OPS = frozenset({"add", "replace", "remove", "container"})
PROFILE_REASON = "disabled by install profile"
COLLAPSE_REASON = "folded into whole-dir entry"
SPLIT_REASON = "whole-dir entry became a container"
LEFTOVER_REASON = "not installed per-entry"
TAKEOVER_REASON = "takeover: unowned entry moved to trash and replaced"
# Cleanup of what older installs left behind. Each goes to trash (restore-trash undoes it) and
# none counts toward the mass-removal cap: a broken link or an old-layout category entry holds
# nothing the install still uses.
DANGLING_REASON = "cleanup: dangling link into a toolkit source"
CATEGORY_LINK_REASON = "cleanup: legacy category link in flat skills root"
CATEGORY_DIR_REASON = "cleanup: legacy category dir in flat skills root"
RETIRED_REASON = "cleanup: dangling link to a retired agent or skill"
CLEANUP_REASONS = frozenset({DANGLING_REASON, CATEGORY_LINK_REASON, CATEGORY_DIR_REASON, RETIRED_REASON})
_WINDOWS = os.name == "nt"


_RETIRED_FALLBACK: frozenset[str] | None = None


def _retired_agent(dest: Path) -> bool:
    """True when *dest* names an agent retired by plans/009 (`<name>.md` or the `<name>/` dir)."""
    global _RETIRED_FALLBACK
    try:
        from routing_index_merge import RETIRED_AGENTS
    except ImportError:
        if _RETIRED_FALLBACK is None:
            scripts_dir = Path(__file__).resolve().parent.parent
            if TYPE_CHECKING:
                from scripts.lib.script_loader import load_script_module
            else:
                try:
                    from scripts.lib.script_loader import load_script_module
                except ImportError:
                    if str(scripts_dir) not in sys.path:
                        sys.path.insert(0, str(scripts_dir))
                    from lib.script_loader import load_script_module

            mod_path = scripts_dir / "routing_index_merge.py"
            try:
                mod = load_script_module(mod_path, "_vexinstall_routing_index_merge", cache=False)
                _RETIRED_FALLBACK = frozenset(mod.RETIRED_AGENTS)
            except ImportError:
                _RETIRED_FALLBACK = frozenset()
        RETIRED_AGENTS = _RETIRED_FALLBACK

    return dest.name.removesuffix(".md") in RETIRED_AGENTS


def _retired_skill(dest: Path) -> bool:
    """True when *dest* names a skill retired by a rename or fold (``routing_index_merge.RETIRED_SKILLS``)."""
    try:
        from routing_index_merge import RETIRED_SKILLS
    except ImportError:
        scripts_dir = Path(__file__).resolve().parent.parent
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        try:
            from routing_index_merge import RETIRED_SKILLS
        except ImportError:
            return False
    return dest.name in RETIRED_SKILLS


@dataclass
class Action:
    """One planned step."""

    op: str  # add|replace|keep|adopt|remove|container|forget|stale|skip|blocked|collision
    target: str
    dest: str
    kind: str | None = None
    source: str | None = None
    origin: str | None = None
    mode: str | None = None
    sha256: str | None = None
    adopt: bool = False
    takeover: bool = False
    reason: str = ""
    files: tuple[str, ...] | None = None
    carry: tuple[str, ...] = ()  # files the user added to the old copy; a replace copies them into the new one
    held: str | None = None  # skip only: the changed copy to move aside before this entry can update
    behind: bool = False  # skip only: the source has changed since that copy was placed

    def to_json(self) -> dict:
        """Serializable form (drops the copy file list)."""
        d = asdict(self)
        d.pop("files", None)
        d["carry"] = list(self.carry) or None
        return {k: v for k, v in d.items() if v not in (None, "", False)}


@dataclass
class TargetPlan:
    """Plan for one target."""

    target: str
    actions: list[Action] = field(default_factory=list)
    collisions: list[Collision] = field(default_factory=list)
    owned_before: int = 0
    cap_tripped: bool = False
    profile_removals: int = 0  # removals the install profile asked for; exempt from the cap

    def count(self, *ops: str) -> int:
        """Number of actions with any of *ops*."""
        return sum(1 for a in self.actions if a.op in ops)

    @property
    def removals(self) -> int:
        """Removals and container swaps (takeover included)."""
        return self.count("remove", "container")

    @property
    def takeovers(self) -> int:
        """Unowned entries replaced by ``apply --takeover``."""
        return sum(1 for a in self.actions if a.takeover)

    @property
    def adoptions(self) -> int:
        """Entries adopted into the ledger."""
        return sum(1 for a in self.actions if a.adopt)

    def summary(self) -> dict:
        """Counts per op."""
        return {
            "add": self.count("add"),
            "replace": self.count("replace"),
            "remove": self.removals,
            "adopt": self.adoptions,
            "takeover": self.takeovers,
            "keep": self.count("keep", "adopt"),
            "skip": self.count("skip"),
            "blocked": self.count("blocked"),
            "stale": self.count("stale"),
            "collisions": len(self.collisions),
            "cap_tripped": self.cap_tripped,
        }


@dataclass
class Plan:
    """Whole plan."""

    source_root: str
    mode: str
    ledger_state: str
    full_adoption: bool
    targets: dict[str, TargetPlan] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @property
    def collisions(self) -> list[Collision]:
        """Collisions across targets."""
        return [c for tp in self.targets.values() for c in tp.collisions]

    @property
    def cap_tripped(self) -> list[str]:
        """Targets whose removals exceed the cap."""
        return [t for t, tp in self.targets.items() if tp.cap_tripped]

    def to_json(self) -> dict:
        """Serializable form."""
        return {
            "source_root": self.source_root,
            "mode": self.mode,
            "ledger_state": self.ledger_state,
            "full_adoption": self.full_adoption,
            "notes": self.notes,
            "targets": {
                t: {
                    "summary": tp.summary(),
                    "owned_before": tp.owned_before,
                    "collisions": [c.describe() for c in tp.collisions],
                    "actions": [a.to_json() for a in tp.actions if a.op not in ("keep",)],
                }
                for t, tp in self.targets.items()
            },
        }


@dataclass
class Context:
    """Inputs shared by plan, apply, and doctor."""

    home: Path
    source_root: Path
    state_dir: Path
    mode: str
    public: PublicSources
    overlays: OverlayConfig
    ledger: Ledger
    ledger_state: str
    profile: Profile = EMPTY
    quick: bool = False  # a session sync: its caller kills it after 18 s

    def adapter(self, target: str) -> Adapter:
        """Layout for *target* adjusted for the install profile."""
        return effective_adapter(ADAPTERS[target], self.profile)

    def known_roots(self) -> list[str]:
        """Realpaths that make a symlink adoptable."""
        roots = [realpath(self.source_root)]
        if self.ledger.source_root:
            roots.append(os.path.normpath(self.ledger.source_root))
            roots.append(realpath(self.ledger.source_root))
        for old in self.ledger.past_roots:
            roots.append(os.path.normpath(old))
            roots.append(realpath(old))
        roots.extend(realpath(o.root) for o in self.overlays.overlays)
        roots.extend(os.path.normpath(str(o.root)) for o in self.overlays.overlays)
        return list(dict.fromkeys(roots))

    def ledger_roots(self) -> list[str]:
        """The source, the ledger source_root, and its past_roots (literal and real paths)."""
        raw = [str(self.source_root), *([self.ledger.source_root] if self.ledger.source_root else [])]
        raw.extend(self.ledger.past_roots)
        out: list[str] = []
        for r in raw:
            out.extend((os.path.normpath(r), realpath(r)))
        return list(dict.fromkeys(out))


class _Hashes:
    def __init__(self) -> None:
        self._cache: dict[tuple[str, tuple[str, ...] | None], str | None] = {}

    def of(self, path: Path, files: tuple[str, ...] | None = None) -> str | None:
        key = (str(path), files)
        if key not in self._cache:
            self._cache[key] = tree_sha256(path, files)
        return self._cache[key]


def _link_target(path: Path) -> str:
    raw = os.readlink(path)
    if not os.path.isabs(raw):
        raw = os.path.join(os.path.dirname(str(path)), raw)
    return os.path.normpath(raw)


def link_points_into(path: Path, roots: list[str]) -> bool:
    """True when the link text or its realpath lies inside a known root or legacy toolkit repo."""
    try:
        literal = _link_target(path)
    except OSError:
        return False
    resolved = realpath(path)
    if any(is_inside(literal, r) or is_inside(resolved, r) for r in roots):
        return True
    return is_legacy_repo_path(literal) or is_legacy_repo_path(resolved)


def dir_of_adoptable_links(dest: Path, roots: list[str]) -> bool:
    """True for a non-symlink dir whose non-dot children are all adoptable links."""
    if os.path.islink(dest) or not os.path.isdir(dest):
        return False
    try:
        children = [dest / c for c in os.listdir(dest) if not c.startswith(".")]
    except OSError:
        return False
    return bool(children) and all(os.path.islink(c) and link_points_into(c, roots) for c in children)


def is_category_entry(path: Path) -> bool:
    """A skills-root entry without SKILL.md that holds nested skills (not a support dir)."""
    if path.name in SUPPORT_DIRS or path.name in DATA_DIRS or not path.is_dir():
        return False
    if skill_md_of(path) is not None:
        return False
    try:
        return any(skill_md_of(child) is not None for child in path.iterdir() if child.is_dir())
    except OSError:
        return False


def source_categories(source_root: Path) -> set[str]:
    """Category dir names of the source's ``skills/`` (dirs that hold nested skills)."""
    skills = source_root / "skills"
    try:
        return {c.name for c in skills.iterdir() if c.is_dir() and is_category_entry(c)}
    except OSError:
        return set()


@dataclass
class CleanupScope:
    """What makes an unowned entry old-install debris.

    *roots*: every known toolkit root plus the legacy patterns, used for dangling links only.
    *ledger_roots*: the roots the ledger knows (source, ledger source_root, past_roots); a live
    link is cleaned only when it points into one, so a deliberate link to another clone stays.
    *source_skills*: the source's ``skills/``; a real category dir goes only when every file in
    it is byte-identical to the same file under ``<source_skills>/<name>``.
    """

    roots: list[str]
    ledger_roots: list[str]
    source_skills: Path
    categories: set[str]
    legacy_dirs: bool


def points_into_ledger_roots(path: Path, roots: list[str]) -> bool:
    """True when the link text or its realpath lies inside one of *roots* (no legacy patterns)."""
    try:
        literal = _link_target(path)
    except OSError:
        return False
    resolved = realpath(path)
    return any(is_inside(literal, r) or is_inside(resolved, r) for r in roots)


def _cleanup_reason(dest: Path, *, in_skills: bool, scope: CleanupScope) -> str | None:
    """Why an unowned, undesired entry is old-install debris to trash, or None to leave it.

    A dangling link counts when its target lies in a known toolkit root or a legacy toolkit
    path. A live category link must point into a root the ledger knows. A real category dir
    must carry a source category's name and match the source byte for byte, and goes only on
    ``apply`` (*legacy_dirs*). Anything else (a user's own skill, an edited copy) stays; doctor
    and ``prune --unowned`` still report it.
    """
    if os.path.islink(dest):
        if is_dangling(dest):
            return DANGLING_REASON if link_points_into(dest, scope.roots) else None
        if in_skills and points_into_ledger_roots(dest, scope.ledger_roots) and is_category_entry(dest):
            return CATEGORY_LINK_REASON
        return None
    if (
        in_skills
        and scope.legacy_dirs
        and dest.name in scope.categories
        and is_category_entry(dest)
        and copy_matches_source(dest, scope.source_skills / dest.name)
    ):
        return CATEGORY_DIR_REASON
    return None


def _cleanup_scan(adapter: Adapter, home: Path, target: str, taken: set[str], scope: CleanupScope) -> list[Action]:
    """Unowned dangling toolkit links and legacy category entries in the target's containers."""
    out: list[Action] = []
    containers = adapter.containers(home)
    skills = adapter.root_path(home) / adapter.skills if adapter.skills else None
    for container in containers:
        if os.path.islink(container) or not os.path.isdir(container):
            continue
        try:
            children = sorted(os.listdir(container))
        except OSError:
            continue
        for child in children:
            if child.startswith(".") or child in DATA_DIRS:
                continue
            dest = container / child
            d = str(dest)
            if d in taken or any(is_inside(str(o), d) for o in containers):
                continue
            why = _cleanup_reason(dest, in_skills=container == skills, scope=scope)
            if why:
                kind = "symlink" if os.path.islink(dest) else "copy"
                out.append(Action(op="remove", target=target, dest=d, kind="cleanup", mode=kind, reason=why))
    return out


def copy_matches_source(dest: Path, src: Path) -> bool:
    """Every file in the *dest* copy exists in *src* with identical bytes."""
    try:
        if dest.is_file():
            return src.is_file() and file_sha256(dest) == file_sha256(src)
        if not dest.is_dir() or not src.is_dir():
            return False
        rels = list(iter_tree_files(dest))
        if not rels:
            return False
        for rel in rels:
            s = src / rel
            if not s.is_file() or file_sha256(dest / rel) != file_sha256(s):
                return False
        return True
    except OSError:
        return False


def candidate_sources(adapter: Adapter, home: Path, pub: PublicSources, cfg: OverlayConfig) -> dict[str, list[Path]]:
    """Known source paths by dest path, used to prove ownership of copies."""
    root = adapter.root_path(home)
    out: dict[str, list[Path]] = {}

    def add(dest: Path, src: Path) -> None:
        out.setdefault(str(dest), []).append(src)

    overlay_skills: list[SourceItem] = []
    overlay_agents: list[SourceItem] = []
    for ov in cfg.overlays:
        overlay_skills += ov.skills + ov.data
        overlay_agents += ov.agents
    if adapter.skills:
        sk = root / adapter.skills
        for item in pub.skills + pub.promoted + pub.support + pub.data + overlay_skills:
            add(sk / item.name, item.source)
        for name, path in pub.categories.items():
            add(sk / name, path)
    if adapter.agents:
        for item in pub.agents + overlay_agents:
            add(root / adapter.agents / item.name, item.source)
    if adapter.commands:
        for item in pub.commands:
            add(root / adapter.commands / f"{item.name}.md", item.source)
    if pub.hooks_dir is not None:
        add(root / "hooks", pub.hooks_dir)
        for item in pub.hook_items:
            add(root / "hooks" / item.name, item.source)
        add(root / "hooks" / "lib", pub.hooks_dir / "lib")
        for item in pub.hook_lib_items:
            add(root / "hooks" / "lib" / item.name, item.source)
    if pub.scripts_dir is not None:
        add(root / "scripts", pub.scripts_dir)
        for item in pub.script_items:
            add(root / "scripts" / item.name, item.source)
    return out


def symlink_below(path: Path, stop: Path) -> Path | None:
    """First symlinked dir strictly between *stop* and *path* (parents only)."""
    stop_s = os.path.normpath(str(stop))
    current = path.parent
    while is_inside(current, stop_s) and os.path.normpath(str(current)) != stop_s:
        if os.path.islink(current):
            return current
        current = current.parent
    return None


def _matches(dest: Path, de: DesiredEntry, hashes: _Hashes) -> bool:
    if de.mode == "symlink":
        try:
            return os.path.islink(dest) and _link_target(dest) == os.path.normpath(str(de.source))
        except OSError:
            return False
    if os.path.islink(dest):
        return False
    return hashes.of(dest) == hashes.of(de.source, de.files)


def _user_edited(dest: Path, led: LedgerEntry, hashes: _Hashes) -> bool:
    if led.mode != "copy" or not led.sha256 or os.path.islink(dest):
        return False
    return hashes.of(dest) != led.sha256


def _plan_changed_copy(dest: Path, de: DesiredEntry, led: LedgerEntry, hashes: _Hashes, quick: bool) -> Action:
    """Action for an owned copy whose bytes are not the ones the engine placed.

    Up to date apart from added files: keep. Only known repo versions and files a replace can carry
    over: replace. Anything else stays.
    """
    behind = hashes.of(de.source, de.files) != led.sha256
    if de.mode != "copy":
        return _action("skip", de, hashes, reason=stale.EDITED_REASON, held=str(dest), behind=behind)
    state = stale.inspect(dest, de.source, de.files, quick, led.sha256)
    if de.source.is_dir() and dest.is_dir() and (isinstance(state, str) or not (state.edited or state.outdated)):
        shipped = de.files if de.files is not None else tuple(iter_tree_files(de.source))
        if hashes.of(dest, shipped) == hashes.of(de.source, de.files):
            return _action("keep", de, hashes)
    why = stale.held_reason(state)
    if isinstance(state, str) or why:
        return _action("skip", de, hashes, reason=why, held=str(dest), behind=behind)
    return _action("replace", de, hashes, reason=stale.replace_reason(state), carry=state.added)


def _held_by_content(dest: Path, de: DesiredEntry, hashes: _Hashes, owned: Collection[str] = ()) -> Action | None:
    """A skip when the unedited dir at *dest* holds a link or git repo that a replace would lose, else None."""
    if os.path.islink(dest) or not os.path.isdir(dest):
        return None
    why = stale.held_reason(stale.CopyState(unsafe=tuple(stale.uncarried(dest, owned=owned))))
    return _action("skip", de, hashes, reason=why, held=str(dest), behind=True) if why else None


def held_back_hooks(tp: TargetPlan) -> list[Action]:
    """Hook entries this plan does not touch because a changed copy must stay.

    Only those with ``behind`` are out of date: an edit on top of the current version is not.
    """
    return [a for a in tp.actions if a.held and a.kind in ("hook", "hook-lib", "hooks")]


def _desired_parent(d: str, entries: dict[str, DesiredEntry]) -> str | None:
    """The desired entry strictly above *d*, if any."""
    return next((str(p) for p in Path(d).parents if str(p) in entries), None)


def _fold_blocker(dest: Path, src: Path, inner: dict[str, LedgerEntry], hashes: _Hashes) -> tuple[str, str] | None:
    """(op, reason) when the whole-dir entry at *dest* cannot take in the entries recorded inside it.

    Every file under *dest* must match its source or lie in one of those entries. A user edit is
    never replaced, and a file no entry owns blocks the fold. None means the fold can go ahead.
    """
    edited = [r for r, led in inner.items() if _user_edited(Path(r), led, hashes)]
    for rel in iter_tree_files(dest):
        path = dest / rel
        with contextlib.suppress(OSError):
            if (src / rel).is_file() and file_sha256(path) == file_sha256(src / rel):
                continue
        if any(is_inside(path, r) for r in edited):
            return "skip", f"user-edited copy {rel} inside; not replaced"
        if not any(is_inside(path, r) for r in inner):
            return "blocked", f"unowned file {rel} inside"
    return None


def _action(op: str, de: DesiredEntry, hashes: _Hashes, **kw: object) -> Action:
    sha = hashes.of(de.source, de.files) if de.mode == "copy" else None
    return Action(
        op=op,
        target=de.target,
        dest=str(de.dest),
        kind=de.kind,
        source=str(de.source),
        origin=de.origin,
        mode=de.mode,
        sha256=sha,
        files=de.files,
        **kw,  # type: ignore[arg-type]
    )


def plan_target(
    ctx: Context,
    target: str,
    full_adoption: bool,
    hashes: _Hashes | None = None,
    *,
    takeover: bool = False,
    legacy_dirs: bool = False,
) -> TargetPlan:
    """Diff desired state for one target against disk and ledger.

    *takeover* (``apply --takeover``, never sync): an unowned entry at a desired
    dest, or an unowned symlink/file where a container dir belongs, is moved to
    trash and replaced. Unowned entries at undesired paths are never touched.
    A target with no ledger entries gets a full adoption scan (its first run).

    An install profile that disables a hook turns whole-dir hooks per-entry, and
    clearing it turns them back. Either switch leaves every enabled hook in place
    until its new entry is placed (see the split and fold steps below).

    Cleanup (apply and sync): unowned dangling links into a known toolkit root and legacy
    category links in a flat skills root go to trash. *legacy_dirs* (apply only) adds real
    category dirs. None of these counts toward the mass-removal cap.
    """
    hashes = hashes or _Hashes()
    adapter = ctx.adapter(target)
    home = ctx.home
    root = adapter.root_path(home)
    desire = desired_for(adapter, home, ctx.public, ctx.overlays, ctx.mode, ctx.profile)
    led_entries = ctx.ledger.for_target(target)
    full_adoption = full_adoption or not led_entries
    roots = ctx.known_roots()
    cands = candidate_sources(adapter, home, ctx.public, ctx.overlays)
    tp = TargetPlan(target=target, collisions=list(desire.collisions))

    # Containers: must be real dirs. Owned or adoptable whole-dir links become dirs.
    replaced: set[str] = set()
    blocked: dict[str, str] = {}
    for container in adapter.containers(home):
        c = str(container)
        above = symlink_below(container, root)
        if above is not None and str(above) not in replaced:
            blocked[c] = f"parent {above} is a symlink"
            continue
        if any(is_inside(c, r) and c != r for r in replaced):
            continue
        if os.path.islink(container):
            if c in led_entries or link_points_into(container, roots):
                replaced.add(c)
                tp.actions.append(
                    Action(
                        op="container",
                        target=target,
                        dest=c,
                        kind="container",
                        adopt=c not in led_entries,
                        reason="whole-dir symlink replaced by a real directory",
                    )
                )
            elif takeover:
                replaced.add(c)
                tp.actions.append(
                    Action(
                        op="container", target=target, dest=c, kind="container", takeover=True, reason=TAKEOVER_REASON
                    )
                )
            else:
                blocked[c] = "container is an unowned symlink"
        elif os.path.lexists(container) and not os.path.isdir(container):
            if takeover:
                replaced.add(c)
                tp.actions.append(
                    Action(
                        op="container", target=target, dest=c, kind="container", takeover=True, reason=TAKEOVER_REASON
                    )
                )
            else:
                blocked[c] = "container path is not a directory"

    # Split: a whole-dir entry that is now a container (an install profile turned whole-dir hooks
    # per-entry). A link was swapped for a real dir above. A real dir (copy mode) stays in place:
    # its record is dropped, its files are adopted as entries (a file the source has changed since
    # is replaced), and the files that layout skips go to trash. Trashing the dir, as a plain
    # removal would, took every enabled hook with it. A copy the user has edited keeps its record
    # and stays as it is, as any user-edited copy does.
    containers = {str(c) for c in adapter.containers(home)}
    split = {
        c
        for c in containers
        if c in led_entries and c not in replaced and c not in blocked and os.path.isdir(c) and not os.path.islink(c)
    }
    edited = {c for c in split if _user_edited(Path(c), led_entries[c], hashes)}
    owned = split - edited

    def adoptable(dest: Path) -> bool:
        if any(is_inside(dest, c) and str(dest) != c for c in owned):
            return True
        if os.path.islink(dest):
            return link_points_into(dest, roots)
        if dir_of_adoptable_links(dest, roots):
            return True
        return any(copy_matches_source(dest, src) for src in cands.get(str(dest), []))

    def container_status(dest: Path) -> tuple[str | None, bool]:
        """(blocked reason, under replaced container)."""
        d = str(dest)
        for c, why in blocked.items():
            if is_inside(d, c) and d != c:
                return why, False
        for c in replaced:
            if is_inside(d, c) and d != c:
                return None, True
        above = symlink_below(dest, root)
        if above is not None and not any(is_inside(str(above), c) for c in replaced):
            return f"parent {above} is a symlink", False
        return None, False

    collision_dests = {str(c.dest) for c in desire.collisions}
    for col in desire.collisions:
        tp.actions.append(
            Action(op="collision", target=target, dest=str(col.dest), reason=col.describe(), kind=col.claims[0].kind)
        )
    for item in desire.shadowed_commands:
        tp.actions.append(
            Action(
                op="skip",
                target=target,
                dest=item.name,
                kind="command",
                source=str(item.source),
                reason=f"command '{item.name}' shadowed by skill of the same name",
            )
        )

    adopted = 0
    for d, de in sorted(desire.entries.items()):
        dest = de.dest
        why, fresh = container_status(dest)
        if why:
            tp.actions.append(_action("blocked", de, hashes, reason=why))
            continue
        frozen = next((c for c in edited if is_inside(d, c) and d != c), None)
        if frozen:
            whole = led_entries[frozen]
            listed = ctx.public.files_for(Path(whole.source))
            behind = hashes.of(Path(whole.source), None if listed is None else tuple(listed)) != whole.sha256
            tp.actions.append(
                _action(
                    "skip", de, hashes, reason="inside a user-edited copy; not replaced", held=frozen, behind=behind
                )
            )
            continue
        led = led_entries.get(d)
        if fresh or not os.path.lexists(dest):
            tp.actions.append(_action("add", de, hashes))
            continue
        if led is not None:
            if _matches(dest, de, hashes):
                tp.actions.append(_action("keep", de, hashes))
            elif _user_edited(dest, led, hashes):
                tp.actions.append(_plan_changed_copy(dest, de, led, hashes, ctx.quick))
            else:
                tp.actions.append(
                    _held_by_content(dest, de, hashes)
                    or _action("replace", de, hashes, reason=_why_replace(dest, de, led))
                )
            continue
        # Fold: a real dir of owned entries that is one whole-dir entry again (hook profile
        # cleared). Those entries prove its files ours, even where the source has changed since.
        inner = (
            {r: e for r, e in led_entries.items() if is_inside(r, d) and r != d}
            if os.path.isdir(dest) and not os.path.islink(dest)
            else {}
        )
        refusal = _fold_blocker(dest, de.source, inner, hashes) if inner else None
        if refusal is not None and (refusal[0] == "skip" or not takeover):
            # Takeover replaces only a file no entry owns, never a user edit.
            held = d if refusal[0] == "skip" else None
            tp.actions.append(_action(refusal[0], de, hashes, reason=refusal[1], held=held, behind=held is not None))
            continue
        if refusal is None and (inner or adoptable(dest)):
            held_fold = _held_by_content(dest, de, hashes, inner) if inner else None
            if held_fold and not _matches(dest, de, hashes):
                tp.actions.append(held_fold)
                continue
            adopted += 1
            if _matches(dest, de, hashes):
                tp.actions.append(_action("adopt", de, hashes, adopt=True))
            else:
                tp.actions.append(_action("replace", de, hashes, adopt=True, reason="adopted; differs from source"))
            continue
        if takeover:
            tp.actions.append(_action("replace", de, hashes, takeover=True, reason=TAKEOVER_REASON))
        else:
            tp.actions.append(_action("blocked", de, hashes, reason="unowned entry occupies dest"))

    planned = {a.dest: a.op for a in tp.actions if a.dest in desire.entries}
    stale_ids = {o.id for o in ctx.overlays.overlays if not o.available}
    for d, led in sorted(led_entries.items()):
        if d in desire.entries or d in collision_dests:
            continue
        if any(is_inside(d, c) and d != c for c in replaced):
            # Entries recorded under a replaced container move with it.
            continue
        if d in replaced or d in owned:
            # A whole-dir entry that is now a container: the container op already trashed
            # the link, or the dir stays and its files are planned as entries. Drop the record.
            tp.actions.append(Action(op="forget", target=target, dest=d, kind=led.kind, reason=SPLIT_REASON))
            continue
        ov_id = led.origin.split(":", 1)[1] if led.origin.startswith("overlay:") else None
        base = Action(
            op="remove",
            target=target,
            dest=d,
            kind=led.kind,
            source=led.source,
            origin=led.origin,
            mode=led.mode,
        )
        dest = Path(d)
        whole = _desired_parent(d, desire.entries)
        if ov_id is not None and ov_id in stale_ids:
            base.op, base.reason = "stale", STATUS_STALE
        elif not os.path.lexists(dest):
            base.op, base.reason = "forget", "missing on disk"
        elif whole is not None:
            # Per-entry hooks going back to one whole-dir entry (hook profile cleared). Placing
            # that entry moves the old dir to trash, these files with it (apply never moves them
            # first). Until it is placed they stay installed and owned.
            if planned.get(whole) in ("replace", "add"):
                base.reason = COLLAPSE_REASON
            elif planned.get(whole) in ("adopt", "keep"):
                base.op, base.reason = "forget", COLLAPSE_REASON
            else:
                continue
        elif _user_edited(dest, led, hashes):
            base.op, base.reason = "skip", "user-edited copy; not removed"
        elif d in desire.filtered:
            base.reason = PROFILE_REASON
        elif led.origin == "public" and (
            (led.kind == "agent" and _retired_agent(dest)) or (led.kind == "skill" and _retired_skill(dest))
        ):
            # An unedited install of an agent retired by plans/009 (link or copy) is cleanup,
            # outside the cap. Any other source shrink still trips it, so a bad checkout cannot
            # mass-remove. User-edited copies were skipped above.
            base.reason = RETIRED_REASON
        elif os.path.islink(dest) and not os.path.exists(dest):
            base.reason = "dangling link"
        else:
            base.reason = "no longer desired"
        tp.actions.append(base)

    leftovers = [a for c in sorted(owned) for a in _leftovers(c, led_entries, desire, containers, collision_dests)]
    tp.actions.extend(leftovers)

    if full_adoption:
        skip = set(desire.entries) | collision_dests | {a.dest for a in leftovers}
        tp.actions.extend(_adopt_scan(adapter, home, skip, led_entries, replaced, adoptable, target))
        adopted += sum(1 for a in tp.actions if a.op == "remove" and a.adopt)

    skills_dir = root / adapter.skills if adapter.skills else None
    scope = CleanupScope(
        roots=roots,
        ledger_roots=ctx.ledger_roots(),
        source_skills=ctx.source_root / "skills",
        categories=source_categories(ctx.source_root),
        legacy_dirs=legacy_dirs,
    )
    for a in tp.actions:
        # An adopted entry that is only debris (a broken link, an old category) is cleanup too.
        # Adopt-scan removes it either way; the reason only takes it out of the cap.
        if a.op == "remove" and a.adopt and a.kind == "adopted":
            dest = Path(a.dest)
            in_skills = dest.parent == skills_dir
            why = _cleanup_reason(dest, in_skills=in_skills, scope=scope)
            if why == CATEGORY_DIR_REASON and not legacy_dirs:
                why = None
            if (
                why is None
                and in_skills
                and is_category_entry(dest)
                and dir_of_adoptable_links(dest, scope.ledger_roots)
            ):
                why = CATEGORY_DIR_REASON  # a real dir holding only links into a ledger root
            if why:
                a.reason = why
    taken = {a.dest for a in tp.actions} | set(desire.entries) | set(led_entries) | replaced | collision_dests
    tp.actions.extend(_cleanup_scan(adapter, home, target, taken, scope))

    tp.owned_before = len(led_entries) + adopted + sum(1 for a in tp.actions if a.op == "container" and a.adopt)
    # Fraction base: owned entries, or the desired count when larger (a first install
    # that fixes one legacy link is not a mass removal; a shrinking repo still is).
    cap_base = max(tp.owned_before, len(desire.entries))
    # Profile removals are explicit user config (install.sh removes them uncapped),
    # as are containers the profile forces (whole-dir hooks -> per-entry), the files
    # that per-entry layout skips, and per-entry entries folded back into a whole-dir entry.
    profile_containers = {str(c) for c in adapter.containers(home)} - {
        str(c) for c in ADAPTERS[target].containers(home)
    }
    tp.profile_removals = sum(
        1
        for a in tp.actions
        if a.op == "remove"
        and (a.reason in (PROFILE_REASON, COLLAPSE_REASON, LEFTOVER_REASON) or a.reason in CLEANUP_REASONS)
    ) + sum(1 for a in tp.actions if a.op == "container" and a.dest in profile_containers)
    # Takeover swaps replace an entry in place; they are not removals.
    removals = tp.removals - tp.profile_removals - sum(1 for a in tp.actions if a.op == "container" and a.takeover)
    tp.cap_tripped = removals > MASS_REMOVE_MAX or (cap_base > 0 and removals > MASS_REMOVE_FRACTION * cap_base)
    return tp


def _why_replace(dest: Path, de: DesiredEntry, led: LedgerEntry) -> str:
    if led.mode != de.mode:
        return f"mode {led.mode} -> {de.mode}"
    if os.path.normpath(led.source) != os.path.normpath(str(de.source)):
        return "source moved"
    if os.path.islink(dest) and not os.path.exists(dest):
        return "dangling link"
    return "content differs"


def _leftovers(
    whole: str,
    led_entries: dict[str, LedgerEntry],
    desire: TargetDesire,
    containers: set[str],
    collision_dests: set[str],
) -> list[Action]:
    """Removals for the files of the old whole-dir entry at *whole* that the per-entry layout skips.

    A disabled hook goes with PROFILE_REASON, anything else (such as hooks/tests) with
    LEFTOVER_REASON. The entry is not user-edited, so the engine owns every file in it.
    """
    led = led_entries[whole]
    out: list[Action] = []
    for c in sorted(x for x in containers if is_inside(x, whole)):
        if os.path.islink(c) or not os.path.isdir(c):
            continue
        try:
            children = sorted(os.listdir(c))
        except OSError:
            continue
        for child in children:
            d = os.path.join(c, child)
            if child.startswith(".") or child in DATA_DIRS or is_ignored_name(child):
                continue
            if d in desire.entries or d in led_entries or d in collision_dests:
                continue
            if any(is_inside(x, d) for x in containers):
                continue  # a container (hooks/lib) is not an entry
            item = desire.filtered.get(d)
            out.append(
                Action(
                    op="remove",
                    target=led.target,
                    dest=d,
                    kind=item.kind if item else led.kind,
                    source=str(item.source) if item else None,
                    origin=led.origin,
                    mode="copy",
                    reason=PROFILE_REASON if item else LEFTOVER_REASON,
                )
            )
    return out


def _adopt_scan(
    adapter: Adapter,
    home: Path,
    desired: set[str],
    led_entries: dict[str, LedgerEntry],
    replaced: set[str],
    adoptable: object,
    target: str,
) -> list[Action]:
    """First run / recovery: adopt undesired engine-shaped entries for removal."""
    out: list[Action] = []
    for container in adapter.containers(home):
        c = str(container)
        if c in replaced or os.path.islink(container) or not os.path.isdir(container):
            continue
        for child in sorted(os.listdir(container)):
            if child.startswith(".") or child in DATA_DIRS:
                continue
            dest = container / child
            d = str(dest)
            if d in desired or d in led_entries:
                continue
            if any(is_inside(str(o), d) for o in adapter.containers(home)):
                continue  # a container (hooks/lib) is not an entry
            if adoptable(dest):  # type: ignore[operator]
                out.append(
                    Action(
                        op="remove",
                        target=target,
                        dest=d,
                        kind="adopted",
                        adopt=True,
                        mode="symlink" if os.path.islink(dest) else "copy",
                        reason="adopted legacy entry; not desired",
                    )
                )
    return out


def build_plan(
    ctx: Context, targets: list[str], full_adoption: bool, *, takeover: bool = False, legacy_dirs: bool = False
) -> Plan:
    """Plan every requested target. *legacy_dirs* (apply only) trashes real legacy category dirs."""
    plan = Plan(
        source_root=str(ctx.source_root),
        mode=ctx.mode,
        ledger_state=ctx.ledger_state,
        full_adoption=full_adoption,
    )
    dups = ctx.public.duplicate_skill_names()
    for name, items in sorted(dups.items()):
        plan.notes.append(f"public skill name '{name}' defined twice: " + ", ".join(str(i.source) for i in items))
    prof = ctx.profile
    if prof.active:
        plan.notes.append(
            f"install profile {prof.path}: disabled {len(prof.skills)} skills, "
            f"{len(prof.agents)} agents, {len(prof.hooks)} hooks"
        )
    hashes = _Hashes()
    for t in targets:
        plan.targets[t] = plan_target(ctx, t, full_adoption, hashes, takeover=takeover, legacy_dirs=legacy_dirs)
    for ov in ctx.overlays.overlays:
        if not ov.available:
            plan.notes.append(f"overlay '{ov.id}' root {ov.root} missing; its entries kept as {STATUS_STALE}")
    return plan


def default_mode(source_root: Path) -> str:
    """symlink for a main git checkout outside ephemeral paths, else copy. Windows always copies.

    Windows creates a symlink only with Developer Mode, ``os.readlink`` returns it with an
    extended-path prefix that never matches the source, and ``os.replace`` cannot swap a
    dir link, so a link install there would fail on every run after the first.
    """
    if _WINDOWS:
        return "copy"
    if gitutil.is_git_checkout(source_root) and not gitutil.is_worktree(source_root):
        if not gitutil.is_ephemeral(source_root):
            return "symlink"
    return "copy"


def source_refusal(ctx: Context, adopt_source: bool) -> str | None:
    """Why this run must not touch installs (spec 6.4), or None."""
    if adopt_source:
        return None
    if ctx.mode == "symlink":
        if gitutil.is_worktree(ctx.source_root):
            return f"source {ctx.source_root} is a git worktree"
        if gitutil.is_ephemeral(ctx.source_root):
            return f"source {ctx.source_root} is under an ephemeral path"
    old = ctx.ledger.source_root
    if old and realpath(old) != realpath(ctx.source_root) and os.path.isdir(old):
        return f"source {ctx.source_root} is not the ledger source_root {old} (still present)"
    return None
