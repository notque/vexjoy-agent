"""Scope claim ledger shared by scripts/scope-claims.py and the post-Bash hook.

A claim records which repo-relative paths or globs one holder (a worker, a
branch, a fan-out task) intends to edit. Claims live in the git common dir, so
every worktree of one repository sees the same ledger:

    <git-common-dir>/vexjoy-scope-claims/claim-<id>.json   one file per claim
    <git-common-dir>/vexjoy-scope-claims/.lock             writer lock
    <git-common-dir>/vexjoy-scope-claims/events.jsonl      telemetry, rotated

A claim goes stale when its TTL expires or its recorded PID is dead on this
host. Every write path prunes stale claims under the lock first. The ledger
only ever deletes its own claim files; it never touches working-tree files.

Pattern semantics (repo-relative, forward slashes):
    ``scripts/foo.py``   the file, or everything under it if it is a directory
    ``skills/meta/``     everything under the directory
    ``scripts/*.py``     ``*`` and ``?`` stay inside one path segment
    ``skills/**/SKILL.md``  ``**`` spans segments
Every pattern also covers descendants of whatever it matches.

Glob-versus-glob overlap is a conservative estimate: two globs overlap when
their literal directory prefixes nest and their literal tails are
suffix-compatible. It may report an overlap that no real file hits; it does
not miss one for the common ``dir/*.ext`` shapes.

Stdlib only. Import cost is kept low because the hook imports this module.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

SCHEMA = 1
LEDGER_DIRNAME = "vexjoy-scope-claims"
CLAIM_PREFIX = "claim-"
EVENTS_NAME = "events.jsonl"
EVENTS_MAX_BYTES = 512 * 1024
DEFAULT_TTL_S = 2 * 60 * 60
MAX_TTL_S = 24 * 60 * 60
LOCK_TIMEOUT_S = 5.0
_WILDCARD_CHARS = frozenset("*?[")
_HOLDER_RE = re.compile(r"[^A-Za-z0-9._:@/-]")


def hostname() -> str:
    """This host's name; ``os.uname`` avoids importing ``socket`` on the hook path."""
    if hasattr(os, "uname"):
        return os.uname().nodename
    import socket  # pragma: no cover - Windows

    return socket.gethostname()


class ClaimError(ValueError):
    """Bad input: an unusable pattern, holder, or TTL."""


# ---------------------------------------------------------------------------
# Git layout discovery without spawning git (the hook's fast path)
# ---------------------------------------------------------------------------


def find_git_layout(start: str | os.PathLike[str]) -> tuple[Path, Path] | None:
    """Return ``(toplevel, common_dir)`` for the checkout holding ``start``.

    Walks up looking for ``.git``. A ``.git`` file (linked worktree) points at
    ``.git/worktrees/<id>``, whose ``commondir`` file names the shared dir.
    Returns None outside a repository or on any unreadable layout.
    """
    try:
        current = Path(start).resolve()
    except OSError:
        return None
    for candidate in (current, *current.parents):
        dotgit = candidate / ".git"
        try:
            if dotgit.is_dir():
                return candidate, dotgit
            if dotgit.is_file():
                text = dotgit.read_text(encoding="utf-8", errors="replace").strip()
                if not text.startswith("gitdir:"):
                    return None
                gitdir = Path(text.split(":", 1)[1].strip())
                if not gitdir.is_absolute():
                    gitdir = (candidate / gitdir).resolve()
                commondir_file = gitdir / "commondir"
                if commondir_file.is_file():
                    raw = commondir_file.read_text(encoding="utf-8", errors="replace").strip()
                    common = Path(raw)
                    if not common.is_absolute():
                        common = (gitdir / common).resolve()
                    return candidate, common
                return candidate, gitdir
        except OSError:
            return None
    return None


def ledger_dir(common_dir: Path) -> Path:
    return Path(common_dir) / LEDGER_DIRNAME


# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------


def has_wildcard(pattern: str) -> bool:
    return any(ch in _WILDCARD_CHARS for ch in pattern)


def normalize_pattern(raw: str, toplevel: Path | None = None) -> str:
    """Return a repo-relative forward-slash pattern or raise ClaimError.

    Absolute paths inside ``toplevel`` become relative. Absolute paths outside
    it, ``..`` segments, and empty patterns are rejected.
    """
    text = (raw or "").strip().replace("\\", "/")
    if not text:
        raise ClaimError("empty pattern")
    trailing_slash = text.endswith("/")
    if text.startswith("/"):
        if toplevel is None:
            raise ClaimError(f"absolute pattern needs a repository root: {raw}")
        root = str(Path(toplevel).resolve()).replace("\\", "/").rstrip("/") + "/"
        if not text.startswith(root):
            raise ClaimError(f"pattern is outside the repository: {raw}")
        text = text[len(root) :]
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise ClaimError(f"pattern may not contain '..': {raw}")
    if not parts:
        raise ClaimError(f"pattern covers the whole repository; list specific paths: {raw}")
    if parts == ["**"] or parts == ["*"]:
        raise ClaimError(f"pattern covers the whole repository; list specific paths: {raw}")
    normalized = "/".join(parts)
    return normalized + "/" if trailing_slash else normalized


def _glob_to_regex(pattern: str) -> str:
    body = pattern.rstrip("/")
    out: list[str] = []
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == "*":
            if body[i : i + 2] == "**":
                i += 2
                if body[i : i + 1] == "/":
                    i += 1
                    out.append("(?:.*/)?")
                else:
                    out.append(".*")
                continue
            out.append("[^/]*")
        elif ch == "?":
            out.append("[^/]")
        elif ch == "[":
            end = body.find("]", i + 1)
            if end == -1:
                out.append(re.escape(ch))
            else:
                inner = body[i + 1 : end].replace("\\", "\\\\")
                if inner.startswith("!"):
                    inner = "^" + inner[1:]
                out.append(f"[{inner}]")
                i = end
        else:
            out.append(re.escape(ch))
        i += 1
    return "^" + "".join(out) + "(?:/.*)?$"


_REGEX_CACHE: dict[str, re.Pattern[str]] = {}


def pattern_matches(pattern: str, relpath: str) -> bool:
    """True when ``relpath`` is the pattern's target or lies beneath it."""
    relpath = relpath.strip("/")
    if not has_wildcard(pattern):
        base = pattern.rstrip("/")
        return relpath == base or relpath.startswith(base + "/")
    compiled = _REGEX_CACHE.get(pattern)
    if compiled is None:
        compiled = re.compile(_glob_to_regex(pattern))
        _REGEX_CACHE[pattern] = compiled
    return compiled.match(relpath) is not None


def _literal_prefix_dir(pattern: str) -> str:
    """Directory part before the first segment holding a wildcard."""
    segments = pattern.rstrip("/").split("/")
    literal: list[str] = []
    for segment in segments:
        if has_wildcard(segment):
            break
        literal.append(segment)
    return "/".join(literal)


def _literal_tail(pattern: str) -> str:
    body = pattern.rstrip("/")
    cut = max(body.rfind(ch) for ch in _WILDCARD_CHARS)
    return body[cut + 1 :] if cut >= 0 else body


def _dirs_nest(a: str, b: str) -> bool:
    if not a or not b:
        return True
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def _segments_meet(glob_segs: list[str], literal_segs: list[str]) -> bool:
    """True when the glob matches the literal path, an ancestor of it, or something beneath it.

    Walks both segment lists together; ``**`` consumes zero or more literal
    segments. Running out of either list means the two paths nest.
    """
    if not glob_segs or not literal_segs:
        return True
    head = glob_segs[0]
    if head == "**":
        return _segments_meet(glob_segs[1:], literal_segs) or _segments_meet(glob_segs, literal_segs[1:])
    if not pattern_matches(head, literal_segs[0]):
        return False
    return _segments_meet(glob_segs[1:], literal_segs[1:])


def patterns_overlap(a: str, b: str) -> bool:
    """Conservative overlap test between two normalized patterns."""
    wild_a, wild_b = has_wildcard(a), has_wildcard(b)
    if not wild_a and not wild_b:
        x, y = a.rstrip("/"), b.rstrip("/")
        return x == y or x.startswith(y + "/") or y.startswith(x + "/")
    if wild_a and not wild_b:
        a, b = b, a
        wild_a, wild_b = wild_b, wild_a
    if not wild_a:
        return _segments_meet(b.rstrip("/").split("/"), a.rstrip("/").split("/"))
    if not _dirs_nest(_literal_prefix_dir(a), _literal_prefix_dir(b)):
        return False
    tail_a, tail_b = _literal_tail(a), _literal_tail(b)
    return tail_a.endswith(tail_b) or tail_b.endswith(tail_a)


def matching_patterns(patterns: list[str], relpath: str) -> list[str]:
    return [pattern for pattern in patterns if pattern_matches(pattern, relpath)]


# ---------------------------------------------------------------------------
# Liveness and staleness
# ---------------------------------------------------------------------------


def pid_alive(pid: int) -> bool:
    """True when ``pid`` exists on this host. Unknown states count as alive."""
    if pid <= 0:
        return False
    if os.name == "nt":  # pragma: no cover - exercised on Windows only
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            code = ctypes.c_ulong()
            kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            kernel32.CloseHandle(handle)
            return code.value == 259  # STILL_ACTIVE
        except Exception:
            return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return True
    return True


def stale_reason(claim: dict, now: float, host: str | None = None) -> str | None:
    """Return ``ttl-expired``, ``pid-dead``, or None for a live claim."""
    try:
        if float(claim.get("expires_at", 0)) <= now:
            return "ttl-expired"
    except (TypeError, ValueError):
        return "ttl-expired"
    pid = claim.get("pid")
    if isinstance(pid, int) and pid > 0 and claim.get("host") == (host or hostname()):
        if not pid_alive(pid):
            return "pid-dead"
    return None


# ---------------------------------------------------------------------------
# Ledger I/O
# ---------------------------------------------------------------------------


def _write_json_atomic(path: Path, payload: dict) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, sort_keys=True)
        handle.write("\n")
    os.replace(tmp, path)


def read_claims(ledger: Path) -> list[dict]:
    """Every parseable claim file in the ledger; unreadable files are skipped."""
    claims: list[dict] = []
    try:
        entries = list(os.scandir(ledger))
    except OSError:
        return claims
    for entry in entries:
        if not (entry.name.startswith(CLAIM_PREFIX) and entry.name.endswith(".json")):
            continue
        try:
            with open(entry.path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("claim_id"):
            data["_path"] = entry.path
            claims.append(data)
    claims.sort(key=lambda item: (item.get("created_at", 0), item.get("claim_id", "")))
    return claims


class LedgerLock:
    """Exclusive writer lock: ``fcntl.flock`` on POSIX, O_EXCL file elsewhere."""

    def __init__(self, ledger: Path, timeout_s: float = LOCK_TIMEOUT_S) -> None:
        self.path = ledger / ".lock"
        self.timeout_s = timeout_s
        self._fd: int | None = None
        self._excl = False

    def __enter__(self) -> LedgerLock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self.timeout_s
        try:
            import fcntl
        except ImportError:  # pragma: no cover - non-POSIX fallback
            fcntl = None  # type: ignore[assignment]
        if fcntl is not None:
            self._fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
            while True:
                try:
                    fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return self
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        os.close(self._fd)
                        self._fd = None
                        raise TimeoutError(f"scope-claims ledger lock busy: {self.path}") from None
                    time.sleep(0.02)
        while True:  # pragma: no cover - non-POSIX fallback
            try:
                self._fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                self._excl = True
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > 30:
                        self.path.unlink()
                        continue
                except OSError:
                    pass
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"scope-claims ledger lock busy: {self.path}") from None
                time.sleep(0.02)

    def __exit__(self, *exc: object) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
        if self._excl:  # pragma: no cover - non-POSIX fallback
            try:
                self.path.unlink()
            except OSError:
                pass


def append_event(ledger: Path, event: dict) -> None:
    """Append one telemetry line; rotate to ``events.jsonl.1`` past the cap. Never raises."""
    try:
        ledger.mkdir(parents=True, exist_ok=True)
        path = ledger / EVENTS_NAME
        try:
            if path.stat().st_size > EVENTS_MAX_BYTES:
                os.replace(path, ledger / (EVENTS_NAME + ".1"))
        except FileNotFoundError:
            pass
        record = {"ts": round(time.time(), 3), **event}
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
    except Exception:
        pass


def prune_stale(ledger: Path, now: float | None = None, host: str | None = None) -> list[dict]:
    """Delete stale claim files (call under LedgerLock). Returns pruned summaries."""
    now = time.time() if now is None else now
    pruned: list[dict] = []
    for claim in read_claims(ledger):
        reason = stale_reason(claim, now, host)
        if reason is None:
            continue
        try:
            os.unlink(claim["_path"])
        except FileNotFoundError:
            continue
        except OSError:
            continue
        summary = {"claim_id": claim.get("claim_id"), "holder": claim.get("holder"), "reason": reason}
        pruned.append(summary)
        append_event(ledger, {"event": "pruned", **summary})
    return pruned


def active_claims(ledger: Path, now: float | None = None, host: str | None = None) -> list[dict]:
    """Live claims without pruning (read-only view for the hook)."""
    now = time.time() if now is None else now
    return [claim for claim in read_claims(ledger) if stale_reason(claim, now, host) is None]


def validate_holder(holder: str) -> str:
    holder = (holder or "").strip()
    if not holder:
        raise ClaimError("holder must not be empty")
    if len(holder) > 120 or _HOLDER_RE.search(holder):
        raise ClaimError("holder may use letters, digits, and . _ : @ / - (max 120 chars)")
    return holder


def find_conflicts(patterns: list[str], holder: str, claims: list[dict]) -> list[dict]:
    """Overlaps between ``patterns`` and live claims held by other holders."""
    conflicts: list[dict] = []
    for claim in claims:
        if claim.get("holder") == holder:
            continue
        pairs = [
            {"pattern": mine, "claimed": theirs}
            for mine in patterns
            for theirs in claim.get("paths", [])
            if patterns_overlap(mine, theirs)
        ]
        if pairs:
            conflicts.append(
                {
                    "claim_id": claim.get("claim_id"),
                    "holder": claim.get("holder"),
                    "worktree": claim.get("worktree"),
                    "overlaps": pairs,
                }
            )
    return conflicts


def make_claim(
    common_dir: Path,
    toplevel: Path,
    holder: str,
    raw_patterns: list[str],
    *,
    ttl_s: int = DEFAULT_TTL_S,
    pid: int | None = None,
    enforce: bool = False,
    note: str = "",
    baseline: dict[str, int | None] | None = None,
    allow_overlap: bool = False,
    now: float | None = None,
    host: str | None = None,
) -> dict:
    """Create or extend this holder's claim in this worktree.

    Returns ``{"ok": bool, "claim": dict|None, "conflicts": [...], "pruned": [...]}``.
    With conflicts and no ``allow_overlap`` nothing is written.
    """
    holder = validate_holder(holder)
    if not isinstance(ttl_s, int) or ttl_s <= 0 or ttl_s > MAX_TTL_S:
        raise ClaimError(f"ttl must be between 1 and {MAX_TTL_S} seconds")
    toplevel = Path(toplevel).resolve()
    patterns = sorted({normalize_pattern(raw, toplevel) for raw in raw_patterns})
    if not patterns:
        raise ClaimError("claim needs at least one path or glob")
    now = time.time() if now is None else now
    host = host or hostname()
    ledger = ledger_dir(common_dir)
    with LedgerLock(ledger):
        pruned = prune_stale(ledger, now, host)
        live = read_claims(ledger)
        conflicts = find_conflicts(patterns, holder, live)
        if conflicts and not allow_overlap:
            append_event(
                ledger,
                {
                    "event": "claim-collision",
                    "holder": holder,
                    "conflicting_holders": sorted({str(c["holder"]) for c in conflicts}),
                    "pattern_count": len(patterns),
                },
            )
            return {"ok": False, "claim": None, "conflicts": conflicts, "pruned": pruned}
        existing = next(
            (c for c in live if c.get("holder") == holder and c.get("worktree") == str(toplevel)),
            None,
        )
        if existing:
            claim_id = existing["claim_id"]
            merged_paths = sorted(set(existing.get("paths", [])) | set(patterns))
            merged_baseline = dict(existing.get("baseline") or {})
            for path, mtime in (baseline or {}).items():
                merged_baseline.setdefault(path, mtime)
            created_at = existing.get("created_at", now)
            enforce = enforce or bool(existing.get("enforce"))
            if not (isinstance(pid, int) and pid > 0):
                pid = existing.get("pid")
        else:
            claim_id = f"{int(now)}-{os.getpid()}-{os.urandom(3).hex()}"
            merged_paths = patterns
            merged_baseline = dict(baseline or {})
            created_at = now
        record = {
            "schema": SCHEMA,
            "claim_id": claim_id,
            "holder": holder,
            "worktree": str(toplevel),
            "paths": merged_paths,
            "pid": pid if isinstance(pid, int) and pid > 0 else None,
            "host": host,
            "created_at": created_at,
            "refreshed_at": now,
            "expires_at": now + ttl_s,
            "ttl_s": ttl_s,
            "enforce": bool(enforce),
            "note": note[:200],
            "baseline": merged_baseline,
        }
        _write_json_atomic(ledger / f"{CLAIM_PREFIX}{claim_id}.json", record)
        append_event(
            ledger,
            {
                "event": "claimed" if not existing else "claim-extended",
                "claim_id": claim_id,
                "holder": holder,
                "pattern_count": len(merged_paths),
                "ttl_s": ttl_s,
                "pid_tracked": record["pid"] is not None,
                "enforce": record["enforce"],
                "overlap_allowed": bool(conflicts),
            },
        )
        return {"ok": True, "claim": record, "conflicts": conflicts, "pruned": pruned}


def release_claims(
    common_dir: Path,
    *,
    holder: str | None = None,
    claim_id: str | None = None,
    worktree: Path | None = None,
) -> list[str]:
    """Remove matching claims. Returns released claim ids."""
    if not holder and not claim_id:
        raise ClaimError("release needs --holder or --claim-id")
    ledger = ledger_dir(common_dir)
    released: list[str] = []
    if not ledger.is_dir():
        return released
    wt = str(Path(worktree).resolve()) if worktree else None
    with LedgerLock(ledger):
        for claim in read_claims(ledger):
            if claim_id and claim.get("claim_id") != claim_id:
                continue
            if holder and claim.get("holder") != holder:
                continue
            if wt and not claim_id and claim.get("worktree") != wt:
                continue
            try:
                os.unlink(claim["_path"])
            except OSError:
                continue
            released.append(str(claim.get("claim_id")))
            append_event(
                ledger, {"event": "released", "claim_id": claim.get("claim_id"), "holder": claim.get("holder")}
            )
    return released


def list_claims(common_dir: Path, now: float | None = None, host: str | None = None) -> tuple[list[dict], list[dict]]:
    """Prune, then return ``(live_claims, pruned)``."""
    ledger = ledger_dir(common_dir)
    if not ledger.is_dir():
        return [], []
    with LedgerLock(ledger):
        pruned = prune_stale(ledger, now, host)
        return read_claims(ledger), pruned


def check_paths(
    common_dir: Path, toplevel: Path, raw_paths: list[str], holder: str | None, now: float | None = None
) -> list[dict]:
    """Paths claimed by an holder other than ``holder``."""
    ledger = ledger_dir(common_dir)
    claims = active_claims(ledger, now)
    hits: list[dict] = []
    for raw in raw_paths:
        rel = normalize_pattern(raw, toplevel)
        for claim in claims:
            if holder and claim.get("holder") == holder:
                continue
            for pattern in claim.get("paths", []):
                if patterns_overlap(rel, pattern):
                    hits.append(
                        {
                            "path": rel,
                            "claim_id": claim.get("claim_id"),
                            "holder": claim.get("holder"),
                            "worktree": claim.get("worktree"),
                            "pattern": pattern,
                        }
                    )
                    break
    return hits


# ---------------------------------------------------------------------------
# Reconciliation: which changed files sit outside this worktree's claims
# ---------------------------------------------------------------------------


def parse_porcelain_z(raw: str) -> list[str]:
    """Paths from ``git status --porcelain=v1 -z`` (both sides of renames)."""
    paths: list[str] = []
    fields = raw.split("\0")
    i = 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if len(entry) < 4:
            continue
        status, path = entry[:2], entry[3:]
        paths.append(path)
        if "R" in status or "C" in status:
            if i < len(fields) and fields[i]:
                paths.append(fields[i])
            i += 1
    return paths


def file_mtimes(toplevel: Path, relpaths: list[str]) -> dict[str, int | None]:
    """``mtime_ns`` per path; None for a deleted path."""
    result: dict[str, int | None] = {}
    for rel in relpaths:
        try:
            result[rel] = os.lstat(Path(toplevel) / rel).st_mtime_ns
        except OSError:
            result[rel] = None
    return result


def git_changed_files(toplevel: Path, timeout_s: float = 2.0) -> list[str] | None:
    """Changed and untracked paths, or None when git fails or times out."""
    import subprocess

    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        proc = subprocess.run(
            [
                "git",
                "--no-optional-locks",
                "-C",
                str(toplevel),
                "status",
                "--porcelain=v1",
                "-z",
                "--untracked-files=all",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            env=env,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return parse_porcelain_z(proc.stdout)


def reconcile(
    toplevel: Path,
    own_claims: list[dict],
    other_claims: list[dict],
    changed: dict[str, int | None],
) -> dict:
    """Classify changed files against claims.

    ``out_of_scope``: changed, matched by none of this worktree's claims, and
    not an untouched baseline entry (same mtime as at claim time).
    ``claimed_by_other``: changed and matched by another holder's live claim.
    """
    own_patterns = sorted({p for claim in own_claims for p in claim.get("paths", [])})
    baseline: dict[str, int | None] = {}
    for claim in own_claims:
        for path, mtime in (claim.get("baseline") or {}).items():
            baseline.setdefault(path, mtime)
    own_holders = {claim.get("holder") for claim in own_claims}
    out_of_scope: list[str] = []
    claimed_by_other: list[dict] = []
    for rel, mtime in sorted(changed.items()):
        if rel.startswith(".claude/worktrees/"):
            continue
        if rel in baseline and baseline[rel] == mtime:
            continue
        if not matching_patterns(own_patterns, rel):
            out_of_scope.append(rel)
        for claim in other_claims:
            if claim.get("holder") in own_holders:
                continue
            if matching_patterns(claim.get("paths", []), rel):
                claimed_by_other.append({"path": rel, "holder": claim.get("holder"), "claim_id": claim.get("claim_id")})
                break
    return {
        "own_patterns": own_patterns,
        "out_of_scope": out_of_scope,
        "claimed_by_other": claimed_by_other,
        "enforce": any(bool(claim.get("enforce")) for claim in own_claims),
    }


def split_claims_for_worktree(claims: list[dict], toplevel: Path) -> tuple[list[dict], list[dict]]:
    wt = str(Path(toplevel).resolve())
    own = [claim for claim in claims if claim.get("worktree") == wt]
    other = [claim for claim in claims if claim.get("worktree") != wt]
    return own, other
