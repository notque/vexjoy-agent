#!/usr/bin/env python3
"""Stateful cross-platform GitHub PR watcher using REST-first polling.

Watches one GitHub pull request (github.com or GitHub Enterprise Server) and
emits one concise line per real event to stdout (or JSONL with ``--json``).
Diagnostics, lock messages, and transient retries go to stderr.

Exit codes:
  0  PR is ready to merge (checks stable green, no blockers) or already merged
  1  Action needed: failed check, changes requested, unresolved human/gating
     review comment, merge conflict, base file overlap, or closed unmerged
  2  Usage/configuration error or duplicate watcher lock held for this PR
  3  Timeout reached (or checks still pending when ``--once`` is used)
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX
    msvcrt = None  # type: ignore[assignment]

_LIB_DIR = Path(__file__).resolve().parent / "lib"
if str(_LIB_DIR) not in sys.path:
    sys.path.insert(0, str(_LIB_DIR))

try:
    from atomic_io import atomic_write_text as _shared_atomic_write_text
except ImportError:  # pragma: no cover - standalone execution fallback
    _shared_atomic_write_text = None


DEFAULT_INTERVAL = 30
DEFAULT_TIMEOUT = 1800
DEFAULT_STATE_DIR_ENV = "VEXJOY_PR_WAIT_STATE_DIR"
DEFAULT_IGNORE_BOTS: tuple[str, ...] = (
    "github-actions[bot]",
    "vercel[bot]",
    "codecov[bot]",
    "dependabot[bot]",
)

_MAX_GH_RETRIES = 5
_TRANSIENT_RE = re.compile(
    r"HTTP (?:5\d\d|429)|secondary rate limit|rate limit|timed? ?out|"
    r"connection (?:reset|refused)|EOF|temporar|could not resolve host|"
    r"TLS handshake|Something went wrong",
    re.IGNORECASE,
)
_HTTP_403_404_RE = re.compile(r"HTTP 40[34]\b|404 Not Found|403 Forbidden|Branch not protected", re.IGNORECASE)
_PR_URL_RE = re.compile(r"^https?://([^/\s]+)/([^/\s]+/[^/\s]+)/pull/(\d+)(?:[/?#]\S*)?$")
_REPO_RE = re.compile(r"^[\w.-]+/[\w.-]+$")
_SAFE_KEY_RE = re.compile(r"[^A-Za-z0-9._-]+")

_BUCKET_RANK: dict[str, int] = {
    "fail": 4,
    "cancel": 3,
    "pending": 2,
    "pass": 1,
    "skipping": 0,
}

JsonDict = dict[str, Any]
GhRunner = Callable[..., subprocess.CompletedProcess[str]]


class GhError(Exception):
    """Error raised when a ``gh`` CLI invocation fails."""

    def __init__(self, message: str, *, transient: bool = False, status_hint: str = "") -> None:
        super().__init__(message)
        self.transient = transient
        self.status_hint = status_hint


class LockError(Exception):
    """Error raised when another watcher already holds the per-PR lock."""


@dataclass(frozen=True)
class WatchTarget:
    """Resolved GitHub PR target."""

    hostname: str
    repo: str
    pr_number: int

    @property
    def owner(self) -> str:
        return self.repo.split("/", 1)[0]

    @property
    def name(self) -> str:
        return self.repo.split("/", 1)[1]

    @property
    def safe_key(self) -> str:
        raw = f"{self.hostname}__{self.owner}__{self.name}__{self.pr_number}"
        return _SAFE_KEY_RE.sub("_", raw)


@dataclass
class WatchConfig:
    """Runtime options for ``PRWatcher``."""

    target: WatchTarget
    interval: int = DEFAULT_INTERVAL
    timeout: int = DEFAULT_TIMEOUT
    once: bool = False
    gating_bots: set[str] = field(default_factory=set)
    advisory_bots: set[str] = field(default_factory=set)
    ignore_bots: set[str] = field(default_factory=lambda: set(DEFAULT_IGNORE_BOTS))
    state_dir: Path = field(default_factory=lambda: default_state_dir())
    json_output: bool = False
    reset_state: bool = False


def default_state_dir() -> Path:
    """Return the default state directory, honoring ``VEXJOY_PR_WAIT_STATE_DIR``."""
    override = os.environ.get(DEFAULT_STATE_DIR_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".claude" / "state" / "pr-wait"


def normalize_login(login: str | None) -> str:
    """Normalize a GitHub login for case-insensitive comparison."""
    return (login or "").strip().lower()


def _login_matches_set(login: str | None, candidates: set[str]) -> bool:
    """True when *login* matches any entry in *candidates* (with or without ``[bot]``)."""
    norm = normalize_login(login)
    if not norm:
        return False
    stripped = norm.removesuffix("[bot]")
    for cand in candidates:
        c_norm = normalize_login(cand)
        if not c_norm:
            continue
        if norm == c_norm or stripped == c_norm.removesuffix("[bot]"):
            return True
    return False


def _plain_text(body: str | None) -> str:
    """Strip HTML comments and tags from a GitHub comment body."""
    cleaned = re.sub(r"<!--.*?-->", " ", body or "", flags=re.DOTALL)
    return html.unescape(re.sub(r"<[^>]+>", " ", cleaned))


def _snippet(body: str | None, limit: int = 120) -> str:
    """Collapse whitespace and truncate a comment body to one readable line."""
    text = re.sub(r"\s+", " ", _plain_text(body)).strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _ensure_state_dir(state_dir: Path) -> None:
    """Create *state_dir* and restrict permissions to ``0o700`` on POSIX."""
    state_dir.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        try:
            os.chmod(state_dir, 0o700)
        except OSError:
            pass


def _atomic_write_state(path: Path, text: str) -> None:
    """Atomically write *text* to *path* and enforce ``0o600`` mode on POSIX."""
    _ensure_state_dir(path.parent)
    if _shared_atomic_write_text is not None:
        _shared_atomic_write_text(path, text, encoding="utf-8", mode=0o600)
    else:  # pragma: no cover - standalone fallback
        fd = -1
        tmp_path: str | None = None
        try:
            fd, tmp_path = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
            with os.fdopen(fd, "wb") as handle:
                fd = -1
                handle.write(text.encode("utf-8"))
                handle.flush()
                os.fsync(handle.fileno())
            if os.name == "posix":
                try:
                    os.chmod(tmp_path, 0o600)
                except OSError:
                    pass
            os.replace(tmp_path, path)
            tmp_path = None
        except BaseException:
            if fd >= 0:
                os.close(fd)
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            raise


class PerPRLock:
    """Cross-platform non-blocking per-PR file lock."""

    def __init__(self, lock_path: Path) -> None:
        self.lock_path = lock_path
        self._handle: Any = None
        self._locked_win = False

    def acquire(self) -> None:
        """Acquire the lock or raise ``LockError`` if held by another process."""
        _ensure_state_dir(self.lock_path.parent)
        if os.name == "nt" and msvcrt is not None:
            self._acquire_windows()
        elif fcntl is not None:
            self._acquire_posix()
        else:  # pragma: no cover - exotic platform without fcntl or msvcrt
            self._handle = self.lock_path.open("a+", encoding="utf-8")

    def _acquire_posix(self) -> None:
        handle = self.lock_path.open("a+", encoding="utf-8")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.seek(0)
            pid = handle.read().strip() or "unknown"
            handle.close()
            raise LockError(f"another watcher (pid {pid}) already holds {self.lock_path.name}") from exc
        if os.name == "posix":
            try:
                os.chmod(self.lock_path, 0o600)
            except OSError:
                pass
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()}\n")
        handle.flush()
        self._handle = handle

    def _acquire_windows(self) -> None:  # pragma: no cover - exercised via unit mocks on POSIX
        handle = self.lock_path.open("a+b")
        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b" ")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            self._locked_win = True
        except OSError as exc:
            handle.close()
            raise LockError(f"another watcher already holds {self.lock_path.name}") from exc
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()}\n".encode("ascii"))
        handle.flush()
        self._handle = handle

    def release(self) -> None:
        """Release the lock if held."""
        handle = self._handle
        self._handle = None
        if handle is None:
            return
        try:
            if self._locked_win and msvcrt is not None:  # pragma: no cover - Windows
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                self._locked_win = False
            elif fcntl is not None:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                handle.close()
            except OSError:
                pass

    def __enter__(self) -> PerPRLock:
        self.acquire()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()


def _default_subprocess_run(cmd: list[str], *, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


class GhClient:
    """Thin REST-first wrapper around ``gh api`` and ``gh pr view``."""

    def __init__(
        self,
        *,
        hostname: str = "github.com",
        runner: GhRunner | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        log_fn: Callable[[str], None] | None = None,
    ) -> None:
        self.hostname = hostname or "github.com"
        self._runner = runner or _default_subprocess_run
        self._sleep = sleep_fn
        self._log = log_fn or (lambda msg: print(f"pr-wait: {msg}", file=sys.stderr, flush=True))

    def run_gh(self, args: list[str], *, timeout: int = 30) -> subprocess.CompletedProcess[str]:
        """Run ``gh <args>`` with exponential backoff on transient failures."""
        delay = 2.0
        for attempt in range(_MAX_GH_RETRIES):
            try:
                proc = self._runner(["gh", *args], timeout=timeout)
            except FileNotFoundError as exc:
                raise GhError("gh CLI not found on PATH", transient=False) from exc
            except subprocess.TimeoutExpired as exc:
                message = f"gh {' '.join(args[:2])} timed out after {timeout}s"
                if attempt == _MAX_GH_RETRIES - 1:
                    raise GhError(message, transient=True) from exc
                self._log(f"{message}; retry in {int(delay)}s")
                self._sleep(delay)
                delay *= 2
                continue

            if proc.returncode == 0:
                return proc

            stderr = (proc.stderr or "").strip()
            lines = stderr.splitlines()
            message = lines[-1] if lines else f"gh exited {proc.returncode}"
            is_transient = bool(_TRANSIENT_RE.search(stderr))
            if not is_transient or attempt == _MAX_GH_RETRIES - 1:
                raise GhError(message, transient=is_transient, status_hint=stderr)
            self._log(f"gh {' '.join(args[:2])}: {message}; retry in {int(delay)}s")
            self._sleep(delay)
            delay *= 2
        raise AssertionError("unreachable")  # pragma: no cover

    def api_json(self, endpoint: str, *, hostname: str | None = None) -> Any:
        """Call ``gh api <endpoint>`` and parse the JSON response."""
        host = (hostname or self.hostname or "github.com").strip()
        args = ["api"]
        if host and host.lower() != "github.com":
            args.extend(["--hostname", host])
        args.append(endpoint)
        proc = self.run_gh(args)
        raw = proc.stdout.strip()
        if not raw:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise GhError(f"invalid JSON from gh api {endpoint}: {exc}", transient=False) from exc

    def pr_view_json(self, pr_selector: str | None, *, repo: str | None = None) -> JsonDict:
        """Call ``gh pr view`` to resolve current-branch or selector PR metadata."""
        args = ["pr", "view"]
        if pr_selector:
            args.append(pr_selector)
        if repo:
            args.extend(["-R", repo])
        args.extend(["--json", "number,url,baseRefName,headRefOid"])
        proc = self.run_gh(args)
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise GhError(f"invalid JSON from gh pr view: {exc}", transient=False) from exc
        if not isinstance(data, dict):
            raise GhError("unexpected response shape from gh pr view", transient=False)
        return data


def parse_pr_url(url: str) -> tuple[str, str, int] | None:
    """Extract ``(hostname, owner/repo, pr_number)`` from a GitHub or GHES PR URL."""
    match = _PR_URL_RE.match(url.strip())
    if not match:
        return None
    hostname = match.group(1).lower()
    repo = match.group(2)
    pr_number = int(match.group(3))
    if pr_number <= 0:
        return None
    return hostname, repo, pr_number


def resolve_target(
    pr_arg: str | None,
    *,
    repo_arg: str | None,
    hostname_arg: str | None,
    client: GhClient,
) -> WatchTarget:
    """Resolve hostname, owner/repo, and PR number from CLI args or current branch."""
    hostname = (hostname_arg or "").strip().lower() or None
    repo = (repo_arg or "").strip() or None
    pr_number: int | None = None

    if pr_arg is not None:
        raw = pr_arg.strip()
        if not raw:
            raise ValueError("empty PR selector")
        parsed_url = parse_pr_url(raw)
        if parsed_url is not None:
            url_host, url_repo, url_num = parsed_url
            hostname = hostname or url_host
            repo = repo or url_repo
            pr_number = url_num
        elif re.fullmatch(r"#?\d+", raw):
            pr_number = int(raw.lstrip("#"))
            if pr_number <= 0:
                raise ValueError(f"invalid PR number: {raw!r}")
        else:
            raise ValueError(f"{raw!r} is not a PR number or PR URL")

    if pr_number is None or repo is None:
        selector = str(pr_number) if pr_number is not None else None
        repo_selector = repo
        if repo_selector and hostname and hostname != "github.com" and "/" in repo_selector:
            repo_selector = f"{hostname}/{repo_selector}"
        info = client.pr_view_json(selector, repo=repo_selector)
        url = str(info.get("url") or "")
        parsed = parse_pr_url(url) if url else None
        if parsed is not None:
            url_host, url_repo, url_num = parsed
            hostname = hostname or url_host
            repo = repo or url_repo
            pr_number = pr_number or url_num
        if pr_number is None and isinstance(info.get("number"), int) and info["number"] > 0:
            pr_number = info["number"]
        if not hostname and url:
            netloc = urlparse(url).netloc.lower()
            if netloc:
                hostname = netloc

    if pr_number is None or pr_number <= 0:
        raise ValueError("could not resolve PR number from arguments or current branch")
    if not repo or not _REPO_RE.fullmatch(repo):
        raise ValueError(f"invalid or missing repository (expected owner/repo, got {repo!r})")

    return WatchTarget(hostname=hostname or "github.com", repo=repo, pr_number=pr_number)


def _check_run_bucket(run: JsonDict) -> str:
    """Normalize a GitHub check-run payload to pass/fail/cancel/pending/skipping."""
    status = str(run.get("status") or "").lower()
    if status != "completed":
        return "pending"
    conclusion = str(run.get("conclusion") or "").lower()
    if conclusion == "success":
        return "pass"
    if conclusion in ("skipped", "neutral"):
        return "skipping"
    if conclusion == "cancelled":
        return "cancel"
    if conclusion in ("failure", "timed_out", "action_required", "stale"):
        return "fail"
    return "pending"


def _commit_status_bucket(state: str | None) -> str:
    """Normalize a GitHub commit-status state to pass/fail/pending."""
    norm = (state or "").strip().lower()
    if norm == "success":
        return "pass"
    if norm in ("failure", "error"):
        return "fail"
    return "pending"


def _default_state() -> JsonDict:
    return {
        "head_sha": None,
        "base_sha": None,
        "last_checks_digest": None,
        "stable_green_polls": 0,
        "seen_comment_ids": [],
        "seen_review_ids": [],
        "merge_state_status": None,
        "pr_files": [],
    }


class PRWatcher:
    """Stateful REST-first GitHub pull request watcher."""

    def __init__(
        self,
        config: WatchConfig,
        *,
        client: GhClient | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
        out_stream: Any = None,
        err_stream: Any = None,
    ) -> None:
        self.config = config
        self.target = config.target
        self.sleep_fn = sleep_fn
        self.monotonic_fn = monotonic_fn
        self.out_stream = out_stream if out_stream is not None else sys.stdout
        self.err_stream = err_stream if err_stream is not None else sys.stderr
        self.client = client or GhClient(
            hostname=self.target.hostname,
            sleep_fn=sleep_fn,
            log_fn=self.log,
        )
        self.state_path = config.state_dir / f"{self.target.safe_key}.json"
        self.lock_path = config.state_dir / f"{self.target.safe_key}.lock"
        if config.reset_state and self.state_path.exists():
            try:
                self.state_path.unlink()
            except OSError:
                pass
        self.state: JsonDict = self.load_state()
        self._required_cache: dict[str, set[str]] = {}

    def log(self, message: str) -> None:
        print(f"pr-wait: {message}", file=self.err_stream, flush=True)

    def load_state(self) -> JsonDict:
        """Load persisted JSON state, returning fresh defaults if missing or corrupt."""
        base = _default_state()
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return base
        if not isinstance(raw, dict):
            return base
        for key in base:
            if key in raw:
                base[key] = raw[key]
        # Normalize list fields defensively.
        for list_key in ("seen_comment_ids", "seen_review_ids", "pr_files"):
            if not isinstance(base[list_key], list):
                base[list_key] = []
        if not isinstance(base["stable_green_polls"], int):
            base["stable_green_polls"] = 0
        return base

    def save_state(self) -> None:
        """Persist state atomically."""
        payload = json.dumps(self.state, indent=2, sort_keys=True) + "\n"
        _atomic_write_state(self.state_path, payload)

    def emit_event(
        self,
        event: str,
        message: str,
        *,
        head_sha: str | None = None,
        details: JsonDict | None = None,
    ) -> None:
        """Write one event line to stdout (human text or JSONL)."""
        if self.config.json_output:
            record: JsonDict = {
                "event": event,
                "pr": self.target.pr_number,
                "repo": self.target.repo,
                "hostname": self.target.hostname,
                "head_sha": head_sha or self.state.get("head_sha") or "",
                "message": message,
            }
            if details:
                record["details"] = details
            print(json.dumps(record, sort_keys=True), file=self.out_stream, flush=True)
        else:
            print(f"{event} #{self.target.pr_number} {message}", file=self.out_stream, flush=True)

    def fetch_required_checks(self, base_ref: str) -> set[str]:
        """Merge required status checks from branch rulesets and classic branch protection."""
        if base_ref in self._required_cache:
            return self._required_cache[base_ref]

        names: set[str] = set()
        repo = self.target.repo

        # 1. Repository rulesets for the base branch.
        try:
            rules = self.client.api_json(f"repos/{repo}/rules/branches/{base_ref}")
            if isinstance(rules, list):
                for rule in rules:
                    if not isinstance(rule, dict) or rule.get("type") != "required_status_checks":
                        continue
                    params = rule.get("parameters") or {}
                    for entry in params.get("required_status_checks") or []:
                        if isinstance(entry, dict) and entry.get("context"):
                            names.add(str(entry["context"]))
        except GhError as exc:
            if not _HTTP_403_404_RE.search(f"{exc} {exc.status_hint}"):
                self.log(f"could not read branch rulesets for {base_ref}: {exc}")

        # 2. Classic branch protection required status checks.
        try:
            prot = self.client.api_json(f"repos/{repo}/branches/{base_ref}/protection/required_status_checks")
            if isinstance(prot, dict):
                for ctx in prot.get("contexts") or []:
                    if ctx:
                        names.add(str(ctx))
                for chk in prot.get("checks") or []:
                    if isinstance(chk, dict) and chk.get("context"):
                        names.add(str(chk["context"]))
        except GhError as exc:
            if not _HTTP_403_404_RE.search(f"{exc} {exc.status_hint}"):
                self.log(f"could not read branch protection for {base_ref}: {exc}")

        self._required_cache[base_ref] = names
        return names

    def fetch_checks(self, head_sha: str) -> dict[str, JsonDict]:
        """Merge check-runs and commit statuses for *head_sha*."""
        repo = self.target.repo
        merged: dict[str, JsonDict] = {}

        # Check runs (REST).
        runs_resp = self.client.api_json(f"repos/{repo}/commits/{head_sha}/check-runs?per_page=100")
        check_runs = runs_resp.get("check_runs") if isinstance(runs_resp, dict) else []
        if isinstance(check_runs, list):
            for run in check_runs:
                if not isinstance(run, dict) or not run.get("name"):
                    continue
                name = str(run["name"])
                bucket = _check_run_bucket(run)
                run_id = run.get("id") if isinstance(run.get("id"), int) else -1
                app_slug = str((run.get("app") or {}).get("slug") or "")
                entry: JsonDict = {
                    "name": name,
                    "bucket": bucket,
                    "id": run_id,
                    "url": str(run.get("html_url") or run.get("details_url") or ""),
                    "app": app_slug,
                    "source": "check_run",
                }
                existing = merged.get(name)
                if existing is None:
                    merged[name] = entry
                elif run_id >= 0 and existing["id"] >= 0 and run_id != existing["id"]:
                    if run_id > existing["id"]:
                        merged[name] = entry
                elif _BUCKET_RANK.get(bucket, 2) > _BUCKET_RANK.get(existing["bucket"], 2):
                    merged[name] = entry

        # Commit statuses (REST).
        status_resp = self.client.api_json(f"repos/{repo}/commits/{head_sha}/status")
        statuses = status_resp.get("statuses") if isinstance(status_resp, dict) else []
        if isinstance(statuses, list):
            for st in statuses:
                if not isinstance(st, dict) or not st.get("context"):
                    continue
                name = str(st["context"])
                bucket = _commit_status_bucket(st.get("state"))
                entry = {
                    "name": name,
                    "bucket": bucket,
                    "id": st.get("id") if isinstance(st.get("id"), int) else -1,
                    "url": str(st.get("target_url") or ""),
                    "app": "",
                    "source": "status",
                }
                existing = merged.get(name)
                if existing is None or _BUCKET_RANK.get(bucket, 2) > _BUCKET_RANK.get(existing["bucket"], 2):
                    merged[name] = entry

        return merged

    def _is_advisory_check(self, name: str, entry: JsonDict) -> bool:
        """True when a check belongs to a configured advisory bot."""
        if not self.config.advisory_bots:
            return False
        return _login_matches_set(name, self.config.advisory_bots) or _login_matches_set(
            entry.get("app"), self.config.advisory_bots
        )

    def fetch_pr_files(self) -> list[str]:
        """Return filenames modified by the PR."""
        repo = self.target.repo
        files_resp = self.client.api_json(f"repos/{repo}/pulls/{self.target.pr_number}/files?per_page=100")
        if not isinstance(files_resp, list):
            return []
        return sorted({str(item["filename"]) for item in files_resp if isinstance(item, dict) and item.get("filename")})

    def check_base_overlap(self, old_base: str, new_base: str, pr_files: list[str]) -> list[str]:
        """Return sorted filenames touched by both base commits and this PR."""
        if not pr_files:
            return []
        repo = self.target.repo
        compare = self.client.api_json(f"repos/{repo}/compare/{old_base}...{new_base}")
        if not isinstance(compare, dict):
            return []
        changed_in_base = {
            str(item["filename"])
            for item in (compare.get("files") or [])
            if isinstance(item, dict) and item.get("filename")
        }
        return sorted(set(pr_files).intersection(changed_in_base))

    def _classify_actor(self, login: str | None, pr_author: str) -> str:
        """Classify a comment/review author: self, ignore, advisory, gating, or human."""
        norm = normalize_login(login)
        if not norm or norm == normalize_login(pr_author):
            return "self"
        if _login_matches_set(norm, self.config.ignore_bots):
            return "ignore"
        if _login_matches_set(norm, self.config.advisory_bots):
            return "advisory"
        if _login_matches_set(norm, self.config.gating_bots):
            return "gating"
        return "human"

    def poll_once(self) -> int | None:
        """Execute one REST poll.

        Returns an exit code (``0`` or ``1``) when a terminal or actionable
        condition is reached, or ``None`` when polling should continue.
        """
        repo = self.target.repo
        pr_num = self.target.pr_number
        pr = self.client.api_json(f"repos/{repo}/pulls/{pr_num}")
        if not isinstance(pr, dict):
            raise GhError(f"unexpected pull request payload for {repo}#{pr_num}", transient=False)

        pr_url = str(pr.get("html_url") or "")
        head_info = pr.get("head") or {}
        base_info = pr.get("base") or {}
        head_sha = str(head_info.get("sha") or "")
        base_ref = str(base_info.get("ref") or "")
        base_sha = str(base_info.get("sha") or "")
        pr_author = str((pr.get("user") or {}).get("login") or "")
        merged = bool(pr.get("merged"))
        pr_state = str(pr.get("state") or "").lower()
        mergeable_state = str(pr.get("mergeable_state") or "").lower()
        mergeable = pr.get("mergeable")

        # 1. Terminal PR state: merged or closed.
        if merged or pr_state == "merged":
            self.emit_event("MERGED", pr_url or "pull request merged", head_sha=head_sha, details={"url": pr_url})
            self.save_state()
            return 0
        if pr_state == "closed":
            self.emit_event(
                "CLOSED",
                f"closed without merging {pr_url}".strip(),
                head_sha=head_sha,
                details={"url": pr_url},
            )
            self.save_state()
            return 1

        # Reset check stability and refresh PR file cache when head_sha changes.
        head_changed = bool(head_sha and self.state.get("head_sha") != head_sha)
        if head_changed:
            self.state["head_sha"] = head_sha
            self.state["last_checks_digest"] = None
            self.state["stable_green_polls"] = 0
            self.state["pr_files"] = []

        action_needed = False

        # 2. Merge conflict check.
        if mergeable_state:
            self.state["merge_state_status"] = mergeable_state.upper()
        if mergeable_state == "dirty" or mergeable is False:
            self.emit_event(
                "MERGE_CONFLICT",
                f"branch conflicts with {base_ref or 'base'} (mergeable_state={mergeable_state or 'dirty'})",
                head_sha=head_sha,
                details={"base_ref": base_ref, "mergeable_state": mergeable_state or "dirty"},
            )
            action_needed = True

        # 3. Base-branch overlap detection.
        old_base_sha = self.state.get("base_sha")
        if base_sha and old_base_sha and base_sha != old_base_sha:
            pr_files: list[str] = self.state.get("pr_files") or []
            if not pr_files:
                pr_files = self.fetch_pr_files()
                self.state["pr_files"] = pr_files
            overlap = self.check_base_overlap(old_base_sha, base_sha, pr_files)
            if overlap:
                shown = ", ".join(overlap[:5])
                more = f" (+{len(overlap) - 5} more)" if len(overlap) > 5 else ""
                self.emit_event(
                    "BASE_OVERLAP",
                    f"{base_ref or 'base'} moved {old_base_sha[:7]}..{base_sha[:7]} touching: {shown}{more}",
                    head_sha=head_sha,
                    details={"old_base": old_base_sha, "new_base": base_sha, "files": overlap},
                )
                action_needed = True
        if base_sha:
            self.state["base_sha"] = base_sha
        if not self.state.get("pr_files") and head_sha:
            try:
                self.state["pr_files"] = self.fetch_pr_files()
            except GhError as exc:
                self.log(f"could not cache PR files: {exc}")

        # 4. Reviews, inline review comments, and issue comments.
        seen_reviews: set[str] = set(self.state.get("seen_review_ids") or [])
        seen_comments: set[str] = set(self.state.get("seen_comment_ids") or [])

        reviews = self.client.api_json(f"repos/{repo}/pulls/{pr_num}/reviews?per_page=100")
        if isinstance(reviews, list):
            for rev in reviews:
                if not isinstance(rev, dict) or rev.get("id") is None:
                    continue
                rev_id = str(rev["id"])
                if rev_id in seen_reviews:
                    continue
                seen_reviews.add(rev_id)
                login = str((rev.get("user") or {}).get("login") or "")
                role = self._classify_actor(login, pr_author)
                if role in ("self", "ignore"):
                    continue
                rstate = str(rev.get("state") or "").upper()
                body = str(rev.get("body") or "")
                url = str(rev.get("html_url") or "")
                if role == "advisory":
                    if body.strip() or rstate == "CHANGES_REQUESTED":
                        self.emit_event(
                            "ADVISORY_COMMENT",
                            f"{login} ({rstate.lower()}): {_snippet(body)} {url}".strip(),
                            head_sha=head_sha,
                            details={"author": login, "review_id": rev_id, "state": rstate, "url": url},
                        )
                    continue
                if rstate == "CHANGES_REQUESTED":
                    self.emit_event(
                        "CHANGES_REQUESTED",
                        f"{login}: {_snippet(body) or 'changes requested'} {url}".strip(),
                        head_sha=head_sha,
                        details={"author": login, "review_id": rev_id, "url": url},
                    )
                    action_needed = True
                elif rstate == "COMMENTED" and body.strip():
                    self.emit_event(
                        "REVIEW_COMMENT",
                        f"{login}: {_snippet(body)} {url}".strip(),
                        head_sha=head_sha,
                        details={"author": login, "review_id": rev_id, "url": url},
                    )
                    action_needed = True

        review_comments = self.client.api_json(f"repos/{repo}/pulls/{pr_num}/comments?per_page=100")
        if isinstance(review_comments, list):
            for cmt in review_comments:
                if not isinstance(cmt, dict) or cmt.get("id") is None:
                    continue
                cid = f"rc:{cmt['id']}"
                if cid in seen_comments:
                    continue
                seen_comments.add(cid)
                login = str((cmt.get("user") or {}).get("login") or "")
                role = self._classify_actor(login, pr_author)
                if role in ("self", "ignore"):
                    continue
                path = str(cmt.get("path") or "")
                line = cmt.get("line") or cmt.get("original_line")
                where = f" on {path}:{line}" if path and line else (f" on {path}" if path else "")
                url = str(cmt.get("html_url") or "")
                msg = f"{login}{where}: {_snippet(cmt.get('body'))} {url}".strip()
                if role == "advisory":
                    self.emit_event(
                        "ADVISORY_COMMENT",
                        msg,
                        head_sha=head_sha,
                        details={"author": login, "comment_id": cid, "path": path, "url": url},
                    )
                else:
                    self.emit_event(
                        "REVIEW_COMMENT",
                        msg,
                        head_sha=head_sha,
                        details={"author": login, "comment_id": cid, "path": path, "url": url},
                    )
                    action_needed = True

        issue_comments = self.client.api_json(f"repos/{repo}/issues/{pr_num}/comments?per_page=100")
        if isinstance(issue_comments, list):
            for cmt in issue_comments:
                if not isinstance(cmt, dict) or cmt.get("id") is None:
                    continue
                cid = f"ic:{cmt['id']}"
                if cid in seen_comments:
                    continue
                seen_comments.add(cid)
                login = str((cmt.get("user") or {}).get("login") or "")
                role = self._classify_actor(login, pr_author)
                if role in ("self", "ignore"):
                    continue
                url = str(cmt.get("html_url") or "")
                msg = f"{login}: {_snippet(cmt.get('body'))} {url}".strip()
                if role == "advisory":
                    self.emit_event(
                        "ADVISORY_COMMENT",
                        msg,
                        head_sha=head_sha,
                        details={"author": login, "comment_id": cid, "url": url},
                    )
                else:
                    self.emit_event(
                        "REVIEW_COMMENT",
                        msg,
                        head_sha=head_sha,
                        details={"author": login, "comment_id": cid, "url": url},
                    )
                    action_needed = True

        self.state["seen_review_ids"] = sorted(seen_reviews)
        self.state["seen_comment_ids"] = sorted(seen_comments)

        # 5. Required checks + check runs + commit statuses.
        required = self.fetch_required_checks(base_ref) if base_ref else set()
        checks = self.fetch_checks(head_sha) if head_sha else {}

        # Synthesize missing required checks as pending (never green-by-omission).
        effective_checks: dict[str, str] = {}
        for name, entry in checks.items():
            if self._is_advisory_check(name, entry) and name not in required:
                continue
            effective_checks[name] = str(entry["bucket"])
        for req_name in required:
            if req_name not in effective_checks:
                effective_checks[req_name] = "pending"

        failing = sorted(name for name, b in effective_checks.items() if b in ("fail", "cancel"))
        pending = sorted(name for name, b in effective_checks.items() if b == "pending")
        passing = sorted(name for name, b in effective_checks.items() if b in ("pass", "skipping"))

        if failing:
            self.state["stable_green_polls"] = 0
            self.state["last_checks_digest"] = None
            links = [checks[n]["url"] for n in failing if n in checks and checks[n].get("url")]
            suffix = f" ({links[0]})" if links else ""
            self.emit_event(
                "CHECKS_FAILED",
                f"failing checks on {head_sha[:7]}: {', '.join(failing)}{suffix}",
                head_sha=head_sha,
                details={"failing": failing, "links": links},
            )
            action_needed = True

        if action_needed:
            self.save_state()
            return 1

        # All checks green check + 2-consecutive-identical-polls stability guard.
        snapshot = sorted(effective_checks.items())
        digest = hashlib.sha256(json.dumps(snapshot, separators=(",", ":")).encode("utf-8")).hexdigest()[:16]
        is_all_green = (not pending) and (not failing) and (bool(passing) or not required)

        if not is_all_green:
            self.state["stable_green_polls"] = 0
            self.state["last_checks_digest"] = digest
            self.save_state()
            return None

        # When there are zero reported checks and zero required checks, require
        # 2 consecutive empty polls even in --once mode to avoid premature green
        # right after a push before workflows register.
        if not passing and self.config.once and self.state.get("stable_green_polls", 0) < 1:
            self.state["stable_green_polls"] = 1
            self.state["last_checks_digest"] = digest
            self.save_state()
            return None

        if self.state.get("last_checks_digest") == digest and self.state.get("stable_green_polls", 0) >= 1:
            self.state["stable_green_polls"] = int(self.state["stable_green_polls"]) + 1
        else:
            self.state["stable_green_polls"] = 1
            self.state["last_checks_digest"] = digest

        required_stable = 1 if (self.config.once and passing) else 2
        if self.state["stable_green_polls"] >= required_stable:
            self.emit_event(
                "CHECKS_GREEN",
                f"all {len(passing)} check(s) green on {head_sha[:7]}",
                head_sha=head_sha,
                details={"passing": passing, "required": sorted(required)},
            )
            self.emit_event(
                "READY",
                f"ready to merge on {head_sha[:7]} (merge_state={self.state.get('merge_state_status') or 'UNKNOWN'})",
                head_sha=head_sha,
                details={"merge_state": self.state.get("merge_state_status") or "UNKNOWN"},
            )
            self.save_state()
            return 0

        self.log(
            f"checks green on {head_sha[:7]} ({len(passing)} passed); "
            f"waiting for stability confirmation ({self.state['stable_green_polls']}/{required_stable})"
        )
        self.save_state()
        return None

    def run(self) -> int:
        """Run the watch loop under the per-PR lock and return the process exit code."""
        try:
            lock = PerPRLock(self.lock_path)
            lock.acquire()
        except LockError as exc:
            self.log(str(exc))
            return 2

        try:
            deadline = self.monotonic_fn() + self.config.timeout
            while True:
                try:
                    code = self.poll_once()
                except GhError as exc:
                    self.log(f"GitHub API error: {exc}")
                    if not exc.transient:
                        return 1
                    if self.config.once or self.monotonic_fn() >= deadline:
                        return 3
                    remaining = max(0.0, deadline - self.monotonic_fn())
                    self.sleep_fn(min(float(self.config.interval), remaining))
                    continue

                if code is not None:
                    return code
                if self.config.once:
                    self.log("single poll complete; checks not yet ready")
                    return 3
                now = self.monotonic_fn()
                if now >= deadline:
                    self.log(
                        f"timeout after {self.config.timeout}s waiting for {self.target.repo}#{self.target.pr_number}"
                    )
                    return 3
                remaining = max(0.0, deadline - now)
                self.sleep_fn(min(float(self.config.interval), remaining))
        finally:
            lock.release()


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="pr-wait.py",
        description="Stateful REST-first GitHub pull request watcher.",
    )
    parser.add_argument("pr", nargs="?", help="PR number or URL (optional; defaults to current branch PR)")
    parser.add_argument("--pr", dest="pr_opt", help="PR number or URL")
    parser.add_argument("--repo", help="Repository in owner/repo format (auto-extracted from URL or branch)")
    parser.add_argument("--hostname", help="GitHub hostname (default: github.com or extracted from PR URL)")
    parser.add_argument("--interval", type=int, default=DEFAULT_INTERVAL, help="Poll interval in seconds (default: 30)")
    parser.add_argument(
        "--timeout", type=int, default=DEFAULT_TIMEOUT, help="Max watch time in seconds (default: 1800)"
    )
    parser.add_argument("--once", action="store_true", help="Run a single poll and exit")
    parser.add_argument(
        "--gating-bot",
        action="append",
        default=[],
        help="Bot login whose comments/reviews block readiness (repeatable)",
    )
    parser.add_argument(
        "--advisory-bot",
        action="append",
        default=[],
        help="Bot login whose comments are reported as advisory without blocking (repeatable)",
    )
    parser.add_argument(
        "--ignore-bot",
        action="append",
        default=[],
        help="Bot login to ignore completely (repeatable; extends default CI/deploy ignore list)",
    )
    parser.add_argument(
        "--state-dir",
        help=f"State and lock directory (default: ~/.claude/state/pr-wait or ${DEFAULT_STATE_DIR_ENV})",
    )
    parser.add_argument("--json", dest="json_output", action="store_true", help="Emit JSONL events on stdout")
    parser.add_argument("--reset-state", action="store_true", help="Clear stored state for this PR before polling")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.pr and args.pr_opt and args.pr.strip() != args.pr_opt.strip():
        print("pr-wait: conflicting positional PR and --pr values", file=sys.stderr)
        return 2
    pr_selector = args.pr_opt or args.pr

    if args.interval <= 0:
        print("pr-wait: --interval must be > 0", file=sys.stderr)
        return 2
    if args.timeout < 0:
        print("pr-wait: --timeout must be >= 0", file=sys.stderr)
        return 2

    state_dir = Path(args.state_dir).expanduser() if args.state_dir else default_state_dir()
    bootstrap_client = GhClient(hostname=args.hostname or "github.com")
    try:
        target = resolve_target(
            pr_selector,
            repo_arg=args.repo,
            hostname_arg=args.hostname,
            client=bootstrap_client,
        )
    except (ValueError, GhError) as exc:
        print(f"pr-wait: {exc}", file=sys.stderr)
        return 2

    ignore_bots = set(DEFAULT_IGNORE_BOTS) | set(args.ignore_bot)
    config = WatchConfig(
        target=target,
        interval=args.interval,
        timeout=args.timeout,
        once=args.once,
        gating_bots=set(args.gating_bot),
        advisory_bots=set(args.advisory_bot),
        ignore_bots=ignore_bots,
        state_dir=state_dir,
        json_output=args.json_output,
        reset_state=args.reset_state,
    )
    watcher = PRWatcher(config)
    return watcher.run()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
