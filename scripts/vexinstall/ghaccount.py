"""Record the user's GitHub account in ``~/.claude/vexjoy/config.json`` (``vexinstall gh-account``).

``install.sh`` runs this after apply. The lookup and the file shape live in
``hooks/lib/gh_account.py``, which the hooks and ``scripts/pre-route.py`` read:
``gh api user``, then ``git config github.user``. Other keys in the file are
kept. When nothing resolves, an existing value stays and one line says how to
set it. ``VEXJOY_GH_ACCOUNT`` overrides the file at run time.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
from types import ModuleType

from .common import GuardError
from .context import Options, Result
from .fsops import Guard, atomic_write_bytes

_LIB = Path(__file__).resolve().parents[2] / "hooks" / "lib" / "gh_account.py"


def load_lib() -> ModuleType:
    """The shared resolver module from this checkout's hooks/lib."""
    spec = importlib.util.spec_from_file_location("vexjoy_gh_account", _LIB)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {_LIB}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def record_account(home: Path, *, dry_run: bool = False, run=None) -> tuple[str | None, str, str]:
    """Resolve and store the account; returns ``(login, status, detail)``.

    status: ``written`` | ``unchanged`` | ``kept`` (nothing resolved, old value
    stays) | ``unset`` | ``dry-run``.
    """
    lib = load_lib()
    login, source = lib.detect_account(run)
    cfg = lib.read_config(home)
    previous = lib.parse_accounts(cfg.get(lib.CONFIG_KEY))
    if login is None:
        if previous:
            return ",".join(previous), "kept", source
        return None, "unset", source
    if dry_run:
        return login, "dry-run", source
    if previous == [login]:
        return login, "unchanged", source
    cfg[lib.CONFIG_KEY] = login
    path = lib.config_path(home)
    atomic_write_bytes(path, (json.dumps(cfg, indent=2) + "\n").encode(), Guard(), mode=0o600)
    return login, "written", source


def run_gh_account(opts: Options) -> Result:
    """CLI ``gh-account``: store the user's GitHub account for the review gate and router."""
    lib = load_lib()
    try:
        login, status, detail = record_account(opts.home, dry_run=opts.dry_run)
    except (OSError, GuardError) as exc:
        return Result(code=1, err=[f"[gh-account] error: {exc}"])
    path = lib.config_path(opts.home)
    out: list[str] = []
    if status == "unset":
        out.append(
            f"[gh-account] no GitHub account found ({detail}). Export {lib.ENV_VAR} with your login,"
            " or run `gh auth login` and rerun ./install.sh. Until then every repo needs /pr-review before push."
        )
    elif status == "kept":
        out.append(f"[gh-account] could not refresh ({detail}); kept {login} in {path}")
    else:
        out.append(f"[gh-account] {status}: {login} (from {detail}) in {path}")
    override = lib.parse_accounts(os.environ.get(lib.ENV_VAR, ""))
    if override:
        out.append(f"[gh-account] {lib.ENV_VAR}={','.join(override)} overrides the file at run time")
    return Result(out=out, data={"account": login, "status": status, "path": str(path)})
