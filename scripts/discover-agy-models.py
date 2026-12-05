#!/usr/bin/env python3
"""Discover live Antigravity CLI (`agy`) models with short-TTL caching and static fallback.

Runs `agy models`, strips terminal spinner frames, parses `<model_id> <display_name>`
rows, classifies each model into its family (`neon`, `carbon`, `hydrogen`,
`orchestrator`, `claude`, `other`), and caches results in
`~/.gemini/state/agy-models-cache.json` (or `$VEXJOY_AGY_MODELS_CACHE`) for 1 hour.

Pure stdlib. Exit 0 always (CLI falls back to static model defaults when `agy` is
missing or fails).

Usage:
    python3 scripts/discover-agy-models.py
    python3 scripts/discover-agy-models.py --refresh
    python3 scripts/discover-agy-models.py --no-cache
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

DEFAULT_CACHE_TTL_SECONDS = 3600
DEFAULT_TIMEOUT_SECONDS = 5.0

FALLBACK_MODELS: tuple[dict[str, str], ...] = (
    {"id": "gemini-4-neon-low", "label": "Gemini 4 Neon (Low)", "family": "neon"},
    {"id": "gemini-4-neon-medium", "label": "Gemini 4 Neon (Medium)", "family": "neon"},
    {"id": "gemini-4-neon-high", "label": "Gemini 4 Neon (High)", "family": "neon"},
    {"id": "gemini-4-neon-xhigh", "label": "Gemini 4 Neon (XHigh)", "family": "neon"},
    {"id": "gemini-4-carbon-low", "label": "Gemini 4 Carbon (Low)", "family": "carbon"},
    {"id": "gemini-4-carbon-medium", "label": "Gemini 4 Carbon (Medium)", "family": "carbon"},
    {"id": "gemini-4-carbon-high", "label": "Gemini 4 Carbon (High)", "family": "carbon"},
    {"id": "gemini-4-hydrogen-low", "label": "Gemini 4 Hydrogen (Low)", "family": "hydrogen"},
    {"id": "gemini-4-hydrogen-medium", "label": "Gemini 4 Hydrogen (Medium)", "family": "hydrogen"},
    {"id": "gemini-4-hydrogen-high", "label": "Gemini 4 Hydrogen (High)", "family": "hydrogen"},
    {"id": "gemini-4-hydrogen-xhigh", "label": "Gemini 4 Hydrogen (XHigh)", "family": "hydrogen"},
    {"id": "gemini-pro-orchestrator-neon", "label": "Orchestrator (Neon)", "family": "orchestrator"},
    {"id": "gemini-pro-orchestrator", "label": "Orchestrator (Carbon)", "family": "orchestrator"},
    {"id": "gemini-pro-orchestrator-argon", "label": "Orchestrator (Argon)", "family": "orchestrator"},
    {"id": "claude-opus-5-5-low", "label": "Claude Opus 5.5 (Low)", "family": "claude"},
    {"id": "claude-opus-5-5-medium", "label": "Claude Opus 5.5 (Medium)", "family": "claude"},
    {"id": "claude-opus-5-5-high", "label": "Claude Opus 5.5 (High)", "family": "claude"},
    {"id": "claude-sonnet-5-5-low", "label": "Claude Sonnet 5.5 (Low)", "family": "claude"},
    {"id": "claude-sonnet-5-5-medium", "label": "Claude Sonnet 5.5 (Medium)", "family": "claude"},
    {"id": "claude-sonnet-5-5-high", "label": "Claude Sonnet 5.5 (High)", "family": "claude"},
)

_MODEL_ROW_RE = re.compile(r"^\s*([a-z0-9][a-z0-9._-]{2,})\s{2,}(.+?)\s*$", re.IGNORECASE)
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def cache_path() -> Path:
    """Return the cache file path, honoring `$VEXJOY_AGY_MODELS_CACHE`."""
    override = os.environ.get("VEXJOY_AGY_MODELS_CACHE", "").strip()
    if override:
        return Path(override)
    return Path.home() / ".gemini" / "state" / "agy-models-cache.json"


def classify_family(model_id: str, label: str = "") -> str:
    """Classify a live `agy models` identifier into its model family."""
    m = model_id.strip().lower()
    lbl = label.strip().lower()
    if "orchestrator" in m or "orchestrator" in lbl:
        return "orchestrator"
    if "neon" in m:
        return "neon"
    if "carbon" in m:
        return "carbon"
    if "hydrogen" in m:
        return "hydrogen"
    if "claude" in m or "opus" in m or "sonnet" in m or "haiku" in m:
        return "claude"
    return "other"


def parse_agy_models_output(raw: str) -> list[dict[str, str]]:
    """Parse `agy models` stdout, stripping spinner frames and ANSI sequences."""
    models: list[dict[str, str]] = []
    seen: set[str] = set()
    cleaned = _ANSI_RE.sub("", raw or "")
    for line in cleaned.splitlines():
        # Spinner frames use `\r` before the final line; inspect the last segment.
        segment = line.rsplit("\r", 1)[-1].strip()
        if not segment or "fetching available models" in segment.lower():
            continue
        match = _MODEL_ROW_RE.match(segment)
        if not match:
            continue
        model_id = match.group(1).strip().lower()
        label = " ".join(match.group(2).split())
        if model_id in seen:
            continue
        seen.add(model_id)
        models.append({"id": model_id, "label": label, "family": classify_family(model_id, label)})
    return models


def _read_cache(path: Path, ttl: int) -> list[dict[str, str]] | None:
    try:
        if not path.is_file():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return None
        ts = float(payload.get("timestamp", 0.0))
        if time.time() - ts > ttl:
            return None
        models = payload.get("models")
        if isinstance(models, list) and models:
            valid = [
                {
                    "id": str(m["id"]).lower(),
                    "label": str(m.get("label") or m["id"]),
                    "family": str(m.get("family") or classify_family(str(m["id"]), str(m.get("label") or ""))),
                }
                for m in models
                if isinstance(m, dict) and isinstance(m.get("id"), str) and m["id"].strip()
            ]
            if valid:
                return valid
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None
    return None


def _write_cache(path: Path, models: list[dict[str, str]]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        payload = {"timestamp": time.time(), "models": models}
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def discover_models_with_source(
    *,
    use_cache: bool = True,
    refresh: bool = False,
    ttl: int = DEFAULT_CACHE_TTL_SECONDS,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> tuple[str, list[dict[str, str]]]:
    """Return `(source, models)` where source is `'cache'`, `'agy'`, or `'fallback'`."""
    cpath = cache_path()
    if use_cache and not refresh:
        cached = _read_cache(cpath, ttl)
        if cached is not None:
            return "cache", cached

    try:
        proc = subprocess.run(
            ["agy", "models"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        if proc.returncode == 0:
            parsed = parse_agy_models_output(proc.stdout)
            if parsed:
                if use_cache:
                    _write_cache(cpath, parsed)
                return "agy", parsed
    except (OSError, subprocess.SubprocessError):
        pass

    return "fallback", [dict(item) for item in FALLBACK_MODELS]


def discover_models(
    *,
    use_cache: bool = True,
    refresh: bool = False,
    ttl: int = DEFAULT_CACHE_TTL_SECONDS,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> list[dict[str, str]]:
    """Return discovered Antigravity model dicts (`id`, `label`, `family`)."""
    _source, models = discover_models_with_source(
        use_cache=use_cache,
        refresh=refresh,
        ttl=ttl,
        timeout=timeout,
    )
    return models


def known_agy_model_ids(*, use_cache: bool = True) -> frozenset[str]:
    """Return the set of lower-case Antigravity model IDs."""
    return frozenset(m["id"] for m in discover_models(use_cache=use_cache))


def group_by_family(models: list[dict[str, str]]) -> dict[str, list[dict[str, str]]]:
    """Group model dicts by their `family` key."""
    grouped: dict[str, list[dict[str, str]]] = {}
    for item in models:
        fam = item.get("family") or "other"
        grouped.setdefault(fam, []).append(item)
    return grouped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--refresh", action="store_true", help="Bypass the cached model list and re-query `agy models`."
    )
    parser.add_argument("--no-cache", action="store_true", help="Do not read or write the disk cache.")
    parser.add_argument("--ttl", type=int, default=DEFAULT_CACHE_TTL_SECONDS, help="Cache TTL in seconds.")
    args = parser.parse_args(argv)

    source, models = discover_models_with_source(
        use_cache=not args.no_cache,
        refresh=args.refresh,
        ttl=max(0, args.ttl),
    )
    output: dict[str, Any] = {
        "source": source,
        "models": models,
        "by_family": group_by_family(models),
    }
    sys.stdout.write(json.dumps(output, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception:
        fallback = [dict(item) for item in FALLBACK_MODELS]
        sys.stdout.write(
            json.dumps({"source": "fallback", "models": fallback, "by_family": group_by_family(fallback)}) + "\n"
        )
        sys.exit(0)
