"""Install into CLAUDE_CONFIG_DIR account profiles (``~/.claude-accounts/accounts.json``).

Claude Code reads hooks only from the settings.json of the config dir it runs
with. A profile with no hook registrations runs no toolkit hooks outside the
repo checkout. For every profile in the registry (``scripts/manage-accounts.py``)
this module:

* links ``skills``, ``agents``, ``commands``, ``hooks``, and ``scripts`` to the
  default ``~/.claude`` entries when the profile has none (a real dir or a link
  elsewhere is reported, never replaced);
* merges the toolkit-owned hook registrations into the profile's
  ``settings.json`` with the same toolkit-hook rule as ``~/.claude/settings.json``;
* on install, merges the repo's env vars and ``attribution`` the same way as
  ``~/.claude/settings.json``: missing ones are added, user values are kept.
  Every other key (auth, model, permissions, plugins, MCP) and every non-owned
  hook entry stays as it is.

The old file is copied to ``<state>/backups/<name>-settings.<ts>.json`` before
a write. Hook commands use ``$HOME/.claude/hooks/...``, so one hooks dir serves
every profile.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import settings as settings_mod
from .common import SETTINGS_BACKUPS_KEEP, expand_home, parse_ts, utc_ts
from .context import state_dir
from .fsops import Guard, atomic_symlink, atomic_write_bytes
from .plan import Context
from .profile import filter_settings_hooks

LINKED = ("skills", "agents", "commands", "hooks", "scripts")
REGISTRY_REL = (".claude-accounts", "accounts.json")
_PROFILE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


@dataclass
class AccountPlan:
    """What one profile needs: links to add, links to report, and the settings merge."""

    name: str
    config_dir: Path
    links_add: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    merge: settings_mod.MergeResult | None = None
    keys: settings_mod.RepoKeysResult | None = None
    settings_error: str | None = None
    not_registered: list[str] = field(default_factory=list)

    @property
    def settings_path(self) -> Path:
        """The profile's settings.json."""
        return self.config_dir / "settings.json"

    @property
    def changed(self) -> bool:
        """True when apply would write anything."""
        return bool(self.links_add) or self.settings_changed

    @property
    def settings_changed(self) -> bool:
        """True when apply would rewrite settings.json."""
        return bool(self.merge is not None and self.merge.changed) or bool(self.keys is not None and self.keys.changed)

    def summary(self) -> str:
        """One line for plan, apply, and doctor output."""
        m = self.merge
        added = len(m.added) if m else 0
        stale = (len(m.removed) + len(m.deduped)) if m else 0
        line = f"account {self.name}: links +{len(self.links_add)}, hooks missing={added} stale={stale}"
        if self.keys is not None and self.keys.changed:
            line += f", {keys_summary(self.keys)}"
        if self.problems:
            line += f", problems={len(self.problems)}"
        if self.settings_error:
            line += f", settings error: {self.settings_error}"
        return line

    def to_json(self) -> dict:
        """Serializable form."""
        m = self.merge
        k = self.keys
        return {
            "name": self.name,
            "config_dir": str(self.config_dir),
            "links_add": list(self.links_add),
            "problems": list(self.problems),
            "hooks_added": list(m.added) if m else [],
            "hooks_removed": list(m.removed) if m else [],
            "hooks_deduped": list(m.deduped) if m else [],
            "env_added": list(k.env_added) if k else [],
            "env_updated": list(k.env_updated) if k else [],
            "env_removed": list(k.env_removed) if k else [],
            "attribution_added": k.attribution_added if k else False,
            "settings_error": self.settings_error,
            "not_registered": list(self.not_registered),
        }


def keys_summary(keys: settings_mod.RepoKeysResult) -> str:
    """Short form of an env and attribution merge for plan, apply, and doctor output."""
    parts = []
    if keys.env_added or keys.env_updated or keys.env_removed:
        parts.append(f"env +{len(keys.env_added)} ~{len(keys.env_updated)} -{len(keys.env_removed)}")
    if keys.attribution_added:
        parts.append("attribution +1")
    return ", ".join(parts)


def migrated_key(name: str) -> str:
    """Ledger ``settings`` key holding a profile's ``SUPERSEDED_ENV`` markers."""
    return f"env_migrated:{name}"


def registry(home: Path) -> dict[str, Path]:
    """Profile name -> existing config dir, from ``<home>/.claude-accounts/accounts.json``.

    Missing or unreadable registry, a missing dir, and the default ``~/.claude`` are skipped.
    """
    path = home.joinpath(*REGISTRY_REL)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    default = os.path.realpath(home / ".claude")
    out: dict[str, Path] = {}
    for name, info in sorted(data.items()):
        raw = info.get("config_dir") if isinstance(info, dict) else None
        if not isinstance(name, str) or not _PROFILE_NAME_RE.match(name) or not isinstance(raw, str) or not raw:
            continue
        cfg = expand_home(raw, home)
        if cfg.is_dir() and os.path.realpath(cfg) != default:
            out[name] = cfg
    return out


def _plan_links(home: Path, cfg: Path, plan: AccountPlan) -> None:
    for entry in LINKED:
        src = home / ".claude" / entry
        dest = cfg / entry
        if os.path.islink(dest):
            if os.path.normcase(os.path.realpath(dest)) != os.path.normcase(os.path.realpath(src)):
                plan.problems.append(f"{dest} links to {os.readlink(dest)}, not {src}")
        elif os.path.lexists(dest):
            plan.problems.append(f"{dest} is not a link; move it aside to share {src}")
        elif os.path.lexists(src):
            plan.links_add.append(entry)


Deployed = Callable[[Path], bool]


def plan_account(
    ctx: Context,
    name: str,
    cfg: Path,
    desired: dict | None,
    *,
    links: bool = True,
    deployed: Deployed | None = None,
) -> AccountPlan:
    """Read-only plan for one profile. *desired* None means the repo's registrations.

    Registrations whose ``~/.claude/hooks`` file is not deployed are left out (and an existing
    one is removed). *deployed* checks a file; the default also accepts one the source ships,
    which a plan will install. An apply passes ``os.path.exists``, as its entries are placed.
    """
    plan = AccountPlan(name=name, config_dir=cfg)
    if links:
        _plan_links(ctx.home, cfg, plan)
    install = desired is None
    if desired is None:
        desired = filter_settings_hooks(settings_mod.desired_from_repo(ctx.source_root), ctx.profile)
        check = deployed or settings_mod.deployed_by_plan(ctx.home, ctx.source_root)
        desired, plan.not_registered = settings_mod.drop_undeployed(desired, ctx.home, check)
    try:
        current = settings_mod.read_settings(plan.settings_path)
    except (OSError, ValueError) as exc:
        plan.settings_error = f"unreadable ({exc})"
        return plan
    if not isinstance(current, dict):
        plan.settings_error = "not a JSON object"
        return plan
    rule = settings_mod.ToolkitHookRule(
        home=ctx.home, hooks_dir=ctx.home / ".claude" / "hooks", source_root=ctx.source_root
    )
    plan.merge = settings_mod.merge(current, desired, rule)
    if install:
        migrated = set(ctx.ledger.settings.get(migrated_key(name), []))
        plan.keys = settings_mod.merge_repo_keys(plan.merge.settings, ctx.source_root, migrated)
    return plan


def plan_all(
    ctx: Context, desired: dict | None = None, *, links: bool = True, deployed: Deployed | None = None
) -> list[AccountPlan]:
    """Plans for every registered profile."""
    return [plan_account(ctx, n, c, desired, links=links, deployed=deployed) for n, c in registry(ctx.home).items()]


def _backup(plan: AccountPlan, backups: Path, guard: Guard) -> str | None:
    if not plan.settings_path.is_file():
        return None
    if not _PROFILE_NAME_RE.match(plan.name):
        raise ValueError(f"invalid account profile name: {plan.name!r}")
    ts = utc_ts()
    atomic_write_bytes(backups / f"{plan.name}-settings.{ts}.json", plan.settings_path.read_bytes(), guard, mode=0o600)
    prefix = f"{plan.name}-settings."
    suffix = ".json"
    matched: list[Path] = []
    if backups.is_dir():
        for child in backups.iterdir():
            if not child.name.startswith(prefix) or not child.name.endswith(suffix):
                continue
            stamp = child.name[len(prefix) : -len(suffix)]
            if parse_ts(stamp) is not None and child.is_file() and not child.is_symlink():
                matched.append(child)
    for old in sorted(matched, key=lambda p: p.name)[:-SETTINGS_BACKUPS_KEEP]:
        old.unlink()
    return ts


def apply_account(ctx: Context, plan: AccountPlan, guard: Guard) -> dict:
    """Write one profile's links and settings. Returns its report entry."""
    report = plan.to_json()
    report["backup"] = None
    linked: list[str] = []
    link_errors: list[str] = []
    for entry in plan.links_add:
        try:
            atomic_symlink(plan.config_dir / entry, ctx.home / ".claude" / entry, guard)
            linked.append(entry)
        except OSError as exc:
            msg = f"symlink {entry} failed: {exc}"
            link_errors.append(msg)
            report["problems"].append(msg)
    report["links_add"] = linked
    if link_errors:
        report["link_errors"] = link_errors
    if plan.merge is not None and plan.settings_changed:
        report["backup"] = _backup(plan, state_dir(ctx.home) / "backups", guard)
        settings_mod.write(plan.settings_path, plan.merge.settings, guard)
    if plan.keys is not None and plan.keys.env_marked:  # only after a successful write
        key = migrated_key(plan.name)
        ctx.ledger.settings[key] = sorted(set(ctx.ledger.settings.get(key, [])) | set(plan.keys.env_marked))
    return report


def apply_all(
    ctx: Context, guard: Guard, desired: dict | None = None, *, links: bool = True, deployed: Deployed | None = None
) -> list[dict]:
    """Plan and write every profile. A profile that fails with an OS error is reported, not fatal."""
    out = []
    for plan in plan_all(ctx, desired, links=links, deployed=deployed):
        try:
            out.append(apply_account(ctx, plan, guard))
        except (OSError, ValueError) as exc:
            entry = plan.to_json()
            entry["error"] = f"{type(exc).__name__}: {exc}"
            out.append(entry)
    return out


def report_lines(reports: list[dict]) -> list[str]:
    """Summary lines for apply output: only profiles that changed or failed."""
    lines = []
    for r in reports:
        if r.get("error"):
            lines.append(f"account {r['name']}: ERROR {r['error']}")
        elif r["links_add"] or r["hooks_added"] or r["hooks_removed"] or r["hooks_deduped"] or _keys_changed(r):
            keys = settings_mod.RepoKeysResult(
                env_added=r["env_added"],
                env_updated=r["env_updated"],
                env_removed=r["env_removed"],
                attribution_added=r["attribution_added"],
            )
            extra = f", {keys_summary(keys)}" if keys.changed else ""
            lines.append(
                f"account {r['name']}: links +{len(r['links_add'])}, hooks +{len(r['hooks_added'])} "
                f"-{len(r['hooks_removed'])} dedup {len(r['hooks_deduped'])}{extra}, backup {r['backup']}"
            )
    return lines


def _keys_changed(r: dict) -> bool:
    return bool(r.get("env_added") or r.get("env_updated") or r.get("env_removed") or r.get("attribution_added"))
