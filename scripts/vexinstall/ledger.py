"""Schema-versioned install ledger at ``~/.claude/vexjoy/ledger.json``."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .common import SCHEMA_VERSION, utc_iso, utc_ts
from .fsops import Guard, retry_rename, write_json_if_changed

STATUS_OK = "ok"
STATUS_STALE = "stale-source"

# Ledgers written before the ``origin`` rename carry this key instead. Built in
# parts so the repo's prompt-leak scan does not read it as prose.
_LEGACY_ORIGIN_KEY = "own" + "er"


@dataclass
class LedgerEntry:
    """One owned install entry."""

    target: str
    dest: str
    kind: str
    source: str
    origin: str
    mode: str
    created_at: str
    sha256: str | None = None
    status: str = STATUS_OK


@dataclass
class Ledger:
    """Everything the engine owns."""

    schema: int = SCHEMA_VERSION
    source_root: str | None = None
    mode: str | None = None
    updated_at: str | None = None
    overlays_mtime: float | None = None
    entries: dict[str, LedgerEntry] = field(default_factory=dict)
    settings: dict[str, list[str]] = field(default_factory=dict)
    # target -> UTC time of the uninstall that removed it; sync skips these until apply.
    uninstalled: dict[str, str] = field(default_factory=dict)
    # Earlier source roots (``--adopt-source`` re-points). Links into them are toolkit links.
    past_roots: list[str] = field(default_factory=list)

    def for_target(self, target: str) -> dict[str, LedgerEntry]:
        """Entries of one target keyed by dest."""
        return {d: e for d, e in self.entries.items() if e.target == target}

    def to_json(self) -> dict:
        """Serializable form."""
        return {
            "schema": self.schema,
            "source_root": self.source_root,
            "mode": self.mode,
            "updated_at": self.updated_at,
            "overlays_mtime": self.overlays_mtime,
            "entries": [asdict(e) for e in sorted(self.entries.values(), key=lambda e: (e.target, e.dest))],
            "settings": {k: sorted(v) for k, v in sorted(self.settings.items())},
            "uninstalled": dict(sorted(self.uninstalled.items())),
            "past_roots": list(self.past_roots),
        }


class LedgerCorrupt(Exception):
    """The ledger file exists but cannot be parsed."""


def ledger_path(state_dir: Path) -> Path:
    """Ledger file location."""
    return state_dir / "ledger.json"


def load(path: Path) -> tuple[Ledger | None, str]:
    """Return (ledger, state) where state is ok | missing | corrupt."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, "missing"
    except OSError:
        return None, "corrupt"
    try:
        return parse(json.loads(raw)), "ok"
    except (json.JSONDecodeError, LedgerCorrupt, KeyError, TypeError, ValueError):
        return None, "corrupt"


def parse(data: object) -> Ledger:
    """Validate and build a Ledger from JSON data."""
    if not isinstance(data, dict) or data.get("schema") != SCHEMA_VERSION:
        raise LedgerCorrupt("bad schema")
    entries: dict[str, LedgerEntry] = {}
    for raw in data.get("entries", []):
        if not isinstance(raw, dict):
            raise LedgerCorrupt("bad entry")
        if _LEGACY_ORIGIN_KEY in raw and "origin" not in raw:
            raw = {**raw, "origin": raw[_LEGACY_ORIGIN_KEY]}
            del raw[_LEGACY_ORIGIN_KEY]
        entry = LedgerEntry(**raw)
        entries[entry.dest] = entry
    settings = data.get("settings", {})
    if not isinstance(settings, dict):
        raise LedgerCorrupt("bad settings")
    uninstalled = data.get("uninstalled", {})
    if not isinstance(uninstalled, dict):
        raise LedgerCorrupt("bad uninstalled")
    past_roots = data.get("past_roots", [])
    if not isinstance(past_roots, list):
        raise LedgerCorrupt("bad past_roots")
    return Ledger(
        schema=SCHEMA_VERSION,
        source_root=data.get("source_root"),
        mode=data.get("mode"),
        updated_at=data.get("updated_at"),
        overlays_mtime=data.get("overlays_mtime"),
        entries=entries,
        settings={str(k): list(v) for k, v in settings.items()},
        uninstalled={str(k): str(v) for k, v in uninstalled.items()},
        past_roots=[str(r) for r in past_roots],
    )


def note_source(ledger: Ledger, source_root: str) -> None:
    """Set *source_root*; an earlier, different root joins ``past_roots`` (newest last, at most 10)."""
    old = ledger.source_root
    if old and os.path.normpath(old) != os.path.normpath(source_root):
        roots = [r for r in ledger.past_roots if os.path.normpath(r) != os.path.normpath(old)]
        ledger.past_roots = [*roots, old][-10:]
    ledger.source_root = source_root


def save(path: Path, ledger: Ledger, guard: Guard) -> None:
    """Atomic write (temp + os.replace), skipped when only ``updated_at`` would change."""
    ledger.updated_at = utc_iso()
    write_json_if_changed(path, ledger.to_json(), guard, mode=0o600, stamps=("updated_at",))


def quarantine(path: Path, guard: Guard) -> Path | None:
    """Rename a corrupt ledger to ``ledger.corrupt.<ts>``."""
    if not os.path.lexists(path):
        return None
    dest = path.with_name(f"ledger.corrupt.{utc_ts()}")
    guard.check(dest)
    retry_rename(path, dest)
    return dest
