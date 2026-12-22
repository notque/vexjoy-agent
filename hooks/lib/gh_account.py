"""Whose repository is this? The user's GitHub account(s) and work organizations.

Every hook and script that treats repositories differently by who holds them reads
this module. Nothing in the repo names an account or an organization.

``classify_repo`` returns one of four kinds:

| Kind | Meaning |
|---|---|
| ``personal`` | On github.com under a configured account |
| ``work`` | Under an organization or host in ``work_orgs`` |
| ``other`` | Any other remote. Not the user's, so never treated as personal |
| ``local`` | No remote, or not a repository |

``work_orgs`` in ``~/.claude/vexjoy/config.json`` lists organizations and hosts
(``python3 scripts/classify-repo.py --set-work-orgs a,b``). ``PROTECTED_ORGS``
adds to that list.

Account lookup order, first hit wins:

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
WORK_ENV_VAR = "PROTECTED_ORGS"
WORK_KEY = "work_orgs"
DETECT_TIMEOUT = 10

_ORG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?$")
_GITHUB_HOSTS = ("github.com", "www.github.com", "ssh.github.com")
_PATH_RE = re.compile(r"^(?:file://|/|\.{1,2}(?:/|$)|~|[A-Za-z]:[\\/])")
_URL_RE = re.compile(
    r"^[a-z][a-z0-9+.-]*://(?:[^/@]*@)?(?P<host>\[[^\]]+\]|[^/:@]+)(?::\d*)?(?:/+(?P<org>[^/]+)/|/|$)", re.IGNORECASE
)
_SCP_RE = re.compile(r"^(?:[^/@]+@)?(?P<host>\[[^\]]+\]|[^/:@]+):/*(?:(?P<org>[^/]+)/)?")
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


def parse_orgs(value: object) -> list[str]:
    """Lowercased organization or host names from a comma-separated string or a list."""
    items = value.split(",") if isinstance(value, str) else value if isinstance(value, list) else []
    names = (item.strip().lower() for item in items if isinstance(item, str))
    return list(dict.fromkeys(name for name in names if _ORG_RE.match(name)))


def work_orgs(home: Path | None = None) -> list[str]:
    """The user's work organizations and hosts: the installed config plus the env var."""
    configured = parse_orgs(read_config(home).get(WORK_KEY))
    return list(dict.fromkeys([*configured, *parse_orgs(os.environ.get(WORK_ENV_VAR, ""))]))


def set_work_orgs(value: str, home: Path | None = None) -> list[str]:
    """Store the work organizations and keep every other key. Raises on a config it cannot read."""
    path = config_path(home)
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} does not hold a JSON object")
    orgs = parse_orgs(value)
    data[WORK_KEY] = orgs
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    fresh.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    fresh.chmod(0o600)
    fresh.replace(path)
    return orgs


def split_remote(url: str) -> tuple[str, str] | None:
    """``(host, org)`` of a git remote URL, lowercased. ``org`` is empty when the URL names none."""
    match = _URL_RE.match(url) or _SCP_RE.match(url)
    return (match["host"].lower(), (match["org"] or "").lower()) if match else None


def classify_remote(url: str, home: Path | None = None) -> tuple[str, str | None, str]:
    """``(kind, org, reason)`` for one remote URL. ``local`` only for a path on this machine."""
    if _PATH_RE.match(url):
        return "local", None, "remote is a path"
    parts = split_remote(url)
    if parts is None:
        return "other", None, "remote URL not understood"
    host, org = parts
    where = f"{host}/{org}"
    if any(name in (org, host) or host.endswith(f".{name}") for name in work_orgs(home)):
        return "work", org, f"{where} is in {WORK_KEY}"
    if host in _GITHUB_HOSTS and org in configured_accounts(home):
        return "personal", org, f"{where} is a configured account"
    return "other", org, f"{where} is not a configured account"


def git_remotes(cwd: Path) -> dict[str, set[str]] | None:
    """Every fetch and push URL per remote, with git's own URL rewrites. None when git cannot say."""
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")}
    try:
        result = subprocess.run(
            ["git", "remote", "-v"], cwd=cwd, env=env, capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    remotes: dict[str, set[str]] = {}
    for line in result.stdout.splitlines():
        name, _, rest = line.partition("\t")
        url = re.sub(r" \((?:fetch|push)\)(?: \[.*\])?$", "", rest)
        remotes.setdefault(name, set()).add(url)
    return remotes


def classify_repo(cwd: Path, home: Path | None = None, _depth: int = 0) -> tuple[str, str | None, str]:
    """``(kind, org, reason)`` for the repository that holds ``cwd``. Unsure means ``other``.

    Any work remote makes the repo work. It is personal only when every URL of ``origin`` and
    ``upstream`` (or of every remote, without an ``origin``) is under a configured account.
    A clone of a path on this machine takes the kind of the repo at that path.
    A GitHub fork without an ``upstream`` remote looks like any other repo of the account.
    """
    remotes = git_remotes(cwd)
    if remotes is None:
        if any((folder / ".git").exists() for folder in (cwd, *cwd.parents)):
            return "other", None, "git could not read this repository's remotes"
        return "local", None, "not a git repository"
    if not remotes:
        return "local", None, "no remote"
    deciding = {"origin", "upstream"} if "origin" in remotes else set(remotes)
    found: list[tuple[str, str | None, str]] = []
    for name, urls in remotes.items():
        for url in sorted(urls):
            result = classify_remote(url, home)
            if result[0] == "local":
                source = Path(os.path.expanduser(url.removeprefix("file://")))
                source = source if source.is_absolute() else cwd / source
                if _depth >= 3 or not source.is_dir():
                    result = ("other", None, "remote is a path that cannot be followed")
                else:
                    result = classify_repo(source, home, _depth + 1)
            if result[0] == "work" or name in deciding:
                found.append((result[0], result[1], f"{name}: {result[2]}"))
    for kind in ("work", "other", "personal"):
        for result in found:
            if result[0] == kind:
                return result
    return "local", None, "remote is a path to a repository without a remote"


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
