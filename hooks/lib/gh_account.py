"""The user's own GitHub account(s), resolved on the installing machine.

Nothing in the repo names an account. Lookup order, first hit wins:

1. ``VEXJOY_GH_ACCOUNT`` (comma-separated for several accounts).
2. ``github_account`` in ``~/.claude/vexjoy/config.json``, written by
   ``install.sh`` (``python3 -m vexinstall gh-account``).
3. Empty: no repo counts as the user's own.

Readers never touch the network and never raise. ``detect_account`` is the
install-time lookup (``gh api user``, then ``git config github.user``); hooks
do not call it.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

ENV_VAR = "VEXJOY_GH_ACCOUNT"
CONFIG_KEY = "github_account"
DETECT_TIMEOUT = 10

# GitHub login shape: letters, digits, single hyphens, at most 39 characters.
_LOGIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?$")


def config_path(home: Path | None = None) -> Path:
    """Per-install config file under the engine state dir."""
    return (home or Path.home()) / ".claude" / "vexjoy" / "config.json"


def parse_accounts(value: object) -> list[str]:
    """Lowercased valid logins from a comma-separated string or a list; invalid entries are dropped."""
    if isinstance(value, str):
        items = value.split(",")
    elif isinstance(value, list):
        items = [v for v in value if isinstance(v, str)]
    else:
        return []
    out: list[str] = []
    for item in items:
        login = item.strip().lower()
        if _LOGIN_RE.match(login) and login not in out:
            out.append(login)
    return out


def read_config(home: Path | None = None) -> dict:
    """The config file as a dict; empty when missing or malformed."""
    try:
        data = json.loads(config_path(home).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def configured_accounts(home: Path | None = None) -> list[str]:
    """The user's GitHub accounts: env var, then the installed config, then none."""
    env = parse_accounts(os.environ.get(ENV_VAR, ""))
    if env:
        return env
    return parse_accounts(read_config(home).get(CONFIG_KEY))


Runner = Callable[[list[str]], "subprocess.CompletedProcess[str]"]


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=DETECT_TIMEOUT, check=False
    )


def detect_account(run: Runner | None = None) -> tuple[str | None, str]:
    """Install-time lookup: ``(login, source)``; ``(None, reason)`` when neither gh nor git knows it."""
    run = run or _run
    tries = []
    gh = shutil.which("gh")
    if gh:
        tries.append(("gh api user", [gh, "api", "--hostname", "github.com", "user", "--jq", ".login"]))
    git = shutil.which("git")
    if git:
        tries.append(("git config github.user", [git, "config", "--get", "github.user"]))
    for source, cmd in tries:
        try:
            proc = run(cmd)
        except (OSError, subprocess.SubprocessError):
            continue
        found = parse_accounts(proc.stdout.strip()) if proc.returncode == 0 else []
        if len(found) == 1:
            return found[0], source
    return None, "neither an authenticated gh nor git config github.user named an account"
