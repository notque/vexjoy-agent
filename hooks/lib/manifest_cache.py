"""Hash-gated routing-manifest cache (ADR router-improvement-program C5).

Keeps a disk copy of `routing-manifest.py` output so /do Phase 2 reads a
file instead of starting Python. Staleness = sha256 over the generator's
inputs: routing-manifest.py, routing_index_merge.py, skills/INDEX.json,
skills/INDEX.local.json, pipeline-index.json, and the installed index
``<index dir>/skills.json`` (installer spec 7.2). The cached (request-less)
manifest lists no agents: the specialist agents retired (plans/009) and
overlay agents render only for a request, which bypasses the cache. So agent
indexes are not inputs — missing files are skipped, so the digest is
byte-identical to the bash check in scripts/get-routing-manifest.sh:
`cat <inputs> 2>/dev/null | sha256sum`. Keep both sides in step.

Index dir: ``$VEXJOY_INDEX_DIR``, else ``<runtime>/vexjoy/index`` when the
scripts dir sits in a ``~/.<runtime>`` root, else ``~/.claude/vexjoy/index``.

Writers: hooks/session-manifest-cache.py (SessionStart) and the two
posttooluse-sync-*-index.py hooks (after INDEX regeneration).
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .atomic_io import atomic_write_text
else:
    try:
        from .atomic_io import atomic_write_text
    except ImportError:
        from atomic_io import atomic_write_text

CACHE_DIR = Path.home() / ".claude" / "cache"
CACHE_FILE = CACHE_DIR / "routing-manifest.txt"
HASH_FILE = CACHE_DIR / "routing-manifest.hash"

# Same search order as the SDIR resolution in skills/meta/do/SKILL.md Phase 2.
_SCRIPT_DIR_CANDIDATES = (".claude", ".gemini", ".hermes", ".factory", ".codex", ".reasonix")

GENERATOR_TIMEOUT = 20  # seconds; full manifest generation completes in ~1s


def resolve_scripts_dir(home: Path | None = None) -> Path | None:
    """First deployed scripts dir containing routing-manifest.py, or None."""
    home = home or Path.home()
    for name in _SCRIPT_DIR_CANDIDATES:
        scripts = home / name / "scripts"
        if (scripts / "routing-manifest.py").is_file():
            return scripts
    return None


def installed_index_dir(scripts_dir: Path) -> Path:
    """Where the installed routing indexes live for this scripts dir."""
    env = os.environ.get("VEXJOY_INDEX_DIR")
    if env:
        return Path(env)
    base = scripts_dir.parent
    if base.name.startswith("."):
        return base / "vexjoy" / "index"
    return Path.home() / ".claude" / "vexjoy" / "index"


def input_paths(scripts_dir: Path) -> list[Path]:
    """Generator inputs in the fixed order the digest concatenates them."""
    # Resolve the symlink for the hashed repo files; keep the invoked path for the index dir.
    base = scripts_dir.resolve().parent
    index_dir = installed_index_dir(scripts_dir)
    return [
        base / "scripts" / "routing-manifest.py",
        base / "scripts" / "routing_index_merge.py",
        base / "skills" / "INDEX.json",
        base / "skills" / "INDEX.local.json",
        base / "skills" / "workflow" / "references" / "pipeline-index.json",
        base / "skills" / "process" / "workflow" / "references" / "pipeline-index.json",
        index_dir / "skills.json",
    ]


def compute_input_hash(scripts_dir: Path) -> str:
    """sha256 hex over the concatenated input files; missing files skipped."""
    digest = hashlib.sha256()
    for path in input_paths(scripts_dir):
        try:
            digest.update(path.read_bytes())
        except OSError:
            continue
    return digest.hexdigest()


def _stored_hash() -> str:
    try:
        return HASH_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _atomic_write(path: Path, text: str) -> None:
    atomic_write_text(path, text)


def refresh(scripts_dir: Path, force: bool = False) -> str:
    """Verify the cache; regenerate only when stale, absent, or forced.

    Returns "fresh" (hash matched, no generator run), "refreshed"
    (generator ran, cache + sidecar rewritten), or "failed: <why>"
    (generator failed; any existing cache is left untouched).

    The input hash is computed BEFORE the generator runs: if an input
    changes mid-generation, the stored sidecar no longer matches and the
    next check regenerates — the race resolves toward regeneration.
    """
    current = compute_input_hash(scripts_dir)
    if not force and CACHE_FILE.is_file() and _stored_hash() == current:
        return "fresh"

    import subprocess  # lazy: the fresh path (every session) never pays for it

    try:
        result = subprocess.run(
            [sys.executable, str(scripts_dir / "routing-manifest.py")],
            capture_output=True,
            encoding="utf-8",  # the generator writes UTF-8 on every platform
            errors="replace",
            timeout=GENERATOR_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"failed: generator did not run ({type(e).__name__})"

    if result.returncode != 0:
        return f"failed: generator exit {result.returncode}"
    if not result.stdout.strip():
        return "failed: generator produced empty output"
    if "\ufffd" in result.stdout:
        return "failed: generator output is not UTF-8 (not cached)"

    # Refuse to cache a manifest with zero entries — the fallback headers
    # ("SKILLS:\n\nPIPELINES:") contain no routable items and would hide the
    # real cause (logged to stderr by routing-manifest.py). Test for entries,
    # not for exact text: the set of headings has changed before.
    if all(line.endswith(":") and not line[0].isspace() for line in result.stdout.splitlines() if line.strip()):
        stderr_hint = (result.stderr or "").strip()[:200]
        return f"failed: manifest has zero entries (not cached){'; cause: ' + stderr_hint if stderr_hint else ''}"

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    # Cache first, sidecar second: a crash between the writes leaves a
    # mismatched sidecar, which reads as stale — never as falsely fresh.
    _atomic_write(CACHE_FILE, result.stdout)
    _atomic_write(HASH_FILE, current + "\n")
    return "refreshed"
