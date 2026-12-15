#!/usr/bin/env python3
"""Composable prompt constraint presets for /do, /d, /prompt, and build-dispatch.

Presets are short standalone flags (for example ``--strict-scope`` or
``--local-only``) that inject deterministic constraint rules into a dispatch
Task Specification and surface an explicit banner line in the dispatch header.

Stdlib only. Cross-platform safe.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

PRESETS: dict[str, dict[str, Any]] = {
    "strict-scope": {
        "name": "strict-scope",
        "flag": "--strict-scope",
        "summary": "Restrict edits strictly to the stated outcome",
        "constraint": (
            "Touch only the files and symbols required for the stated outcome; "
            "make zero opportunistic refactors or unrelated edits. "
            "Claim those paths first with `scope-claims.py claim <paths>` from the toolkit scripts directory, "
            "and release them when done. "
            "A single-pass Python or shell script may make a multi-file mechanical edit inside the claim; "
            "the post-Bash scope check reports any file it changes outside the claim."
        ),
    },
    "spike": {
        "name": "spike",
        "flag": "--spike",
        "summary": "Time-boxed prototype or investigation with disposable changes",
        "constraint": (
            "Time-boxed prototype or investigation; prioritize answering the question "
            "with evidence and keep changes disposable/unmerged."
        ),
    },
    "review-only": {
        "name": "review-only",
        "flag": "--review-only",
        "summary": "Read-only inspection with file:line evidence",
        "constraint": (
            "Read-only inspection and findings with file:line evidence; "
            "make zero file edits, commits, or mutating commands."
        ),
    },
    "ship": {
        "name": "ship",
        "flag": "--ship",
        "summary": "Deliver end-to-end through tests, PR, and green CI",
        "constraint": (
            "Deliver end-to-end: implement, run full relevant tests and linters, "
            "verify exit codes, open/update PR, and wait for green CI before merging."
        ),
    },
    "local-only": {
        "name": "local-only",
        "flag": "--local-only",
        "summary": "Keep all changes local with zero remote mutations",
        "constraint": ("Keep all changes local: make zero git pushes, PR creations, merges, or remote mutations."),
    },
    "deeper": {
        "name": "deeper",
        "flag": "--deeper",
        "summary": "Upgrade task depth with expert methods, raw sources, and an outside judge",
        "constraint": (
            "Produce a deeper version of the task rather than a bigger one: apply the 4-question "
            "Depth pass before execution (expert move, rawest primary material, real domain "
            "instruments/methods, and an executable outside judge that verifies the result independently)."
        ),
    },
}

PRESET_SIGNAL_MAP: dict[str, str] = {
    "strict_scope": "strict-scope",
    "spike_requested": "spike",
    "review_only": "review-only",
    "ship_requested": "ship",
    "local_only": "local-only",
    "deeper_worthy": "deeper",
}

CHORE_GATED_COMPLEXITIES: frozenset[str] = frozenset({"trivial", "simple"})

_PRESET_NAMES_ALT = "|".join(re.escape(name) for name in PRESETS)
# Match standalone --<preset> flags bounded by string edges or whitespace.
# Does not match inside words/paths (foo--ship, path/--ship/x) or longer flags (--shipping, --ship=1).
_FLAG_RE = re.compile(rf"(?:(?<=^)|(?<=\s))--({_PRESET_NAMES_ALT})(?=$|\s)", re.IGNORECASE)


def extract_presets(text: str) -> tuple[list[str], str]:
    """Extract standalone preset flags from *text* and return ``(names, cleaned_text)``.

    Flags are matched case-insensitively, normalized to lowercase preset names,
    and deduplicated in first-seen order. Non-standalone occurrences (substrings,
    file paths, longer flags such as ``--shipping`` or ``foo--ship``) stay untouched.
    """
    if not text:
        return [], text

    found: list[str] = []
    seen: set[str] = set()
    for match in _FLAG_RE.finditer(text):
        name = match.group(1).lower()
        if name not in seen:
            seen.add(name)
            found.append(name)

    if not found:
        return [], text

    cleaned_lines: list[str] = []
    for line in text.splitlines():
        if _FLAG_RE.search(line):
            updated = _FLAG_RE.sub("", line)
            updated = re.sub(r"[ \t]{2,}", " ", updated).strip()
            if updated:
                cleaned_lines.append(updated)
        else:
            cleaned_lines.append(line)

    return found, "\n".join(cleaned_lines)


def _normalize_preset_name(raw: object) -> str:
    if not isinstance(raw, str):
        raise ValueError(f"preset name must be a string, got {type(raw).__name__}")
    name = raw.strip().lower()
    if name.startswith("--"):
        name = name[2:]
    if name not in PRESETS:
        valid = ", ".join(PRESETS)
        raise ValueError(f"unknown prompt preset {raw!r}; valid presets: {valid}")
    return name


def resolve_presets(names: list[str] | None = None, text: str = "") -> list[dict[str, str]]:
    """Validate explicit *names*, merge with flags extracted from *text*, and deduplicate.

    Explicit names appear before extracted flags; first occurrence wins for order.
    Raises ``ValueError`` on any unknown preset name or invalid *names* container.
    """
    ordered: list[str] = []
    seen: set[str] = set()

    if names is not None:
        if isinstance(names, (str, bytes)) or not isinstance(names, (list, tuple)):
            raise ValueError("preset names must be a list of strings")
        for raw in names:
            name = _normalize_preset_name(raw)
            if name not in seen:
                seen.add(name)
                ordered.append(name)

    if text:
        extracted, _cleaned = extract_presets(text)
        for name in extracted:
            if name not in seen:
                seen.add(name)
                ordered.append(name)

    return [
        {
            "name": str(PRESETS[name]["name"]),
            "flag": str(PRESETS[name]["flag"]),
            "summary": str(PRESETS[name]["summary"]),
            "constraint": str(PRESETS[name]["constraint"]),
        }
        for name in ordered
    ]


def filter_auto_presets(
    auto_presets: list[str] | tuple[str, ...] | None,
    complexity: str | None = None,
    *,
    explicit_presets: list[str] | tuple[str, ...] | None = None,
) -> list[str]:
    """Merge explicit presets with complexity-gated auto-inferred presets.

    Auto-inferred ``deeper`` is dropped on Trivial and Simple tasks so
    mechanical chores stay lightweight. Explicit presets (including
    explicit ``--deeper``) always pass through untouched and appear first.
    """
    ordered: list[str] = []
    seen: set[str] = set()

    if explicit_presets is not None:
        if isinstance(explicit_presets, (str, bytes)) or not isinstance(explicit_presets, (list, tuple)):
            raise ValueError("explicit_presets must be a list of strings")
        for raw in explicit_presets:
            name = _normalize_preset_name(raw)
            if name not in seen:
                seen.add(name)
                ordered.append(name)

    norm_complexity = str(complexity).strip().lower() if complexity is not None else ""
    gate_deeper = norm_complexity in CHORE_GATED_COMPLEXITIES

    if auto_presets is not None:
        if isinstance(auto_presets, (str, bytes)) or not isinstance(auto_presets, (list, tuple)):
            raise ValueError("auto_presets must be a list of strings")
        for raw in auto_presets:
            name = _normalize_preset_name(raw)
            if name == "deeper" and gate_deeper:
                continue
            if name not in seen:
                seen.add(name)
                ordered.append(name)

    return ordered


def presets_from_signals(
    signals: dict[str, Any] | None,
    *,
    complexity: str | None = None,
    request_text: str = "",
    explicit_presets: list[str] | tuple[str, ...] | None = None,
    threshold: float = 0.6,
) -> list[str]:
    """Derive canonical preset names from explicit flags plus Jev/session signals.

    Explicit presets (from *explicit_presets* and standalone flags in
    *request_text*) are never gated. Auto-inferred presets come from
    ``PRESET_SIGNAL_MAP`` entries that are ``True`` or numeric ``>= threshold``
    and pass through ``filter_auto_presets`` for the Trivial/Simple chore gate.
    """
    explicit: list[str] = []
    if explicit_presets is not None:
        if isinstance(explicit_presets, (str, bytes)) or not isinstance(explicit_presets, (list, tuple)):
            raise ValueError("explicit_presets must be a list of strings")
        explicit.extend(explicit_presets)
    if request_text:
        extracted, _cleaned = extract_presets(request_text)
        explicit.extend(extracted)

    auto: list[str] = []
    if isinstance(signals, dict):
        for signal_key, preset_name in PRESET_SIGNAL_MAP.items():
            value = signals.get(signal_key)
            if isinstance(value, bool):
                fired = value
            elif isinstance(value, (int, float)):
                fired = float(value) >= threshold
            else:
                fired = False
            if fired:
                auto.append(preset_name)

    return filter_auto_presets(auto, complexity, explicit_presets=explicit)


def format_preset_constraints(presets: list[dict[str, str]]) -> str:
    """Format resolved presets as a compact constraint string for Task Specification."""
    if not presets:
        return ""
    return " ".join(f"[{preset['name']}] {preset['constraint']}" for preset in presets)


def format_preset_banner(presets: list[dict[str, str]]) -> str:
    """Format resolved presets as a visible dispatch header line."""
    if not presets:
        return ""
    flags = ", ".join(preset["flag"] for preset in presets)
    return f"Prompt presets: {flags}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect and extract composable prompt constraint presets.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--list", action="store_true", help="List all available prompt presets")
    group.add_argument("--extract", metavar="TEXT", help="Extract preset flags from a prompt string")
    group.add_argument(
        "--extract-file",
        metavar="PATH",
        help="Extract preset flags from a UTF-8 file, or stdin when PATH is '-'",
    )
    parser.add_argument("--json", action="store_true", dest="json_output", help="Emit JSON output")
    args = parser.parse_args(argv)

    if args.list:
        items = resolve_presets(list(PRESETS))
        if args.json_output:
            sys.stdout.write(json.dumps({"presets": items}, indent=2) + "\n")
        else:
            for item in items:
                sys.stdout.write(f"{item['flag']}: {item['constraint']}\n")
        return 0

    if args.extract_file is not None:
        if args.extract_file == "-":
            raw_text = sys.stdin.read()
        else:
            try:
                raw_text = Path(args.extract_file).read_text(encoding="utf-8")
            except OSError as exc:
                sys.stderr.write(f"error reading {args.extract_file}: {exc}\n")
                return 2
    else:
        raw_text = args.extract

    names, cleaned = extract_presets(raw_text)
    resolved = resolve_presets(names)
    payload = {
        "presets": names,
        "cleaned_text": cleaned,
        "banner": format_preset_banner(resolved),
        "constraints": format_preset_constraints(resolved),
        "resolved": resolved,
    }
    if args.json_output:
        sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    else:
        if payload["banner"]:
            sys.stdout.write(payload["banner"] + "\n")
            sys.stdout.write(f"Constraints: {payload['constraints']}\n")
        else:
            sys.stdout.write("Prompt presets: none\n")
        sys.stdout.write(f"Cleaned text: {cleaned}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
