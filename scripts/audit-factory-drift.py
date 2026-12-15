#!/usr/bin/env python3
"""One-shot toolkit drift audit: broken path refs, stale CLI flags, unindexed components, count drift.

Runs the existing validators and one new check, then prints one report.
Reads files and git metadata only; never runs the scripts that docs
reference (CLI flags are read from argparse with ``ast``).

Checks:
  path-refs     inline-code repo paths in skills/** markdown (`scripts/x.py`,
                `references/y.md`) that resolve nowhere. New here: the link
                validator skips code spans. A path to a file that moved into
                ``references/<doc-stem>/`` is reported with its new location.
  doc-links     markdown links in docs/ and root guides, and in skills/,
                hooks/, commands/ (validate-doc-links.py, both scopes).
  cli-flags     script calls in skills/, agents/, commands/ and docs/
                markdown vs the script's argparse (validate-doc-commands.py).
  doc-counts    "N skills", "N scripts" claims vs the filesystem
                (validate-doc-counts.py).
  index         SKILL.md files missing from skills/INDEX.json, index entries
                with no file (validate-index-integrity.py), and index entries
                missing from the routing manifest (check-routing-drift.py).

Advisory by default: exit 0 with findings listed. ``--strict`` exits 1 when
any check has findings or fails to run.

Allowlist for path-refs: scripts/factory-drift-allowlist.txt, one
``doc-glob :: target-glob :: reason`` per line. An entry that matches nothing
is itself reported, so the list cannot go stale.

Usage:
    python3 scripts/audit-factory-drift.py
    python3 scripts/audit-factory-drift.py --json
    python3 scripts/audit-factory-drift.py --check path-refs --check cli-flags
    python3 scripts/audit-factory-drift.py --strict
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
ALLOWLIST = SCRIPTS_DIR / "factory-drift-allowlist.txt"
sys.path.insert(0, str(SCRIPTS_DIR))

from lib.script_loader import load_script_module

CHECKS = ("path-refs", "doc-links", "cli-flags", "doc-counts", "index")
FLAG_DIRS = ("skills", "agents", "commands", "docs")
VALIDATOR_TIMEOUT_S = 120

# `scripts/x.py`, `skills/a/b.md`, `references/y.md` inside one code span.
INLINE_PATH = re.compile(r"(?<!`)`((?:scripts|hooks|skills|docs|agents|commands|references)/[A-Za-z0-9_./\-]+)`(?!`)")
FENCE = re.compile(r"^\s*(```|~~~)")
# A path segment that names an example, not a file: `scripts/X.py`, `hooks/my-hook.py`.
PLACEHOLDER_SEGMENT = re.compile(
    r"^(?:[A-Z]|[a-z]\.[A-Za-z0-9]+|foo|bar|baz|example|examples?-.*|your-.*|my-.*|old-.*|new-.*|some-.*|"
    r"tool-name|file-name|skill-name|name|path|thing)(?:\.[A-Za-z0-9]+)?$"
)
PLACEHOLDER_CHARS = set("*{}<>$")


# ─── Shared helpers ──────────────────────────────────────────────────────────


def _git_lines(root: Path, *args: str) -> list[str]:
    try:
        out = subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True, timeout=30, check=True
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [line for line in out.splitlines() if line]


def _validator(name: str) -> Any:
    return load_script_module(SCRIPTS_DIR / f"{name}.py", f"_drift_{name.replace('-', '_')}")


def _run_json(script: str, *args: str) -> tuple[dict[str, Any] | None, str]:
    """Run one validator with --json; return (payload, error)."""
    try:
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / script), *args, "--json"],
            capture_output=True,
            text=True,
            timeout=VALIDATOR_TIMEOUT_S,
            cwd=str(REPO_ROOT),
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"{script}: {type(exc).__name__}"
    try:
        return json.loads(proc.stdout), ""
    except json.JSONDecodeError:
        return None, f"{script}: exit {proc.returncode}, no JSON ({proc.stderr.strip()[:200]})"


# ─── path-refs (new check) ───────────────────────────────────────────────────


def _is_placeholder(target: str) -> bool:
    if PLACEHOLDER_CHARS & set(target):
        return True
    return any(PLACEHOLDER_SEGMENT.match(segment) for segment in target.split("/")[1:])


def inline_refs(text: str) -> list[tuple[int, str]]:
    """(line number, path) for every inline-code repo path outside fenced blocks."""
    refs: list[tuple[int, str]] = []
    in_fence = False
    for number, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for match in INLINE_PATH.finditer(line):
            target = match.group(1).rstrip(".,:;").rstrip("/")
            refs.append((number, target))
    return refs


def _resolves(target: str, doc: Path, root: Path) -> bool:
    if (root / target).exists():
        return True
    return any((parent / target).exists() for parent in doc.parents if root in parent.parents)


def _suggest(target: str, doc: Path, root: Path, by_name: dict[str, list[str]]) -> tuple[str, str]:
    """(reason, suggestion) for an unresolved target.

    folded:    a `references/x.md` written before its doc moved into a skill's
               references/; the file sits in ``<doc-stem>/``, ``<doc-stem>/references/``,
               or beside the doc. The suggestion is the file's real path.
    same-name: exactly one tracked file anywhere has the same name. The
               suggestion is a candidate; confirm it before rewriting.
    missing:   nothing matches; the file was deleted or never existed.
    """
    if target.startswith("references/"):
        rest = target.removeprefix("references/")
        for folded in (doc.parent / doc.stem / rest, doc.parent / doc.stem / "references" / rest, doc.parent / rest):
            if folded.exists():
                return "folded", folded.relative_to(root).as_posix()
    matches = by_name.get(target.rsplit("/", 1)[-1], [])
    if len(matches) == 1:
        return "same-name", matches[0]
    return "missing", ""


def check_path_refs(root: Path = REPO_ROOT, allowlist: Path | None = None) -> dict[str, Any]:
    allowlist = allowlist if allowlist is not None else root / ALLOWLIST.relative_to(REPO_ROOT)
    vdc = _validator("validate-doc-commands")
    entries = vdc.load_allowlist(allowlist)
    used: set[Any] = set()
    tracked = _git_lines(root, "ls-files", "--cached", "--others", "--exclude-standard")
    by_name: dict[str, list[str]] = {}
    for path in tracked:
        by_name.setdefault(path.rsplit("/", 1)[-1], []).append(path)
    docs = sorted(p for p in tracked if p.startswith("skills/") and p.endswith(".md"))
    unresolved: list[tuple[str, int, str]] = []
    skipped = {"placeholder": 0, "gitignored": 0, "allowlisted": 0}
    checked = 0
    for rel in docs:
        doc = root / rel
        try:
            text = doc.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for number, target in inline_refs(text):
            checked += 1
            if _is_placeholder(target):
                skipped["placeholder"] += 1
                continue
            if _resolves(target, doc, root):
                continue
            unresolved.append((rel, number, target))
    ignored = _gitignored(root, sorted({t for _, _, t in unresolved}))
    findings: list[dict[str, Any]] = []
    for rel, number, target in unresolved:
        if target in ignored:
            skipped["gitignored"] += 1
            continue
        entry = next((e for e in entries if e.matches(rel, target)), None)
        if entry is not None:
            used.add(entry)
            skipped["allowlisted"] += 1
            continue
        reason, suggestion = _suggest(target, root / rel, root, by_name)
        finding = {"file": rel, "line": number, "target": target, "reason": reason}
        if suggestion:
            finding["suggestion"] = suggestion
        findings.append(finding)
    for entry in entries:
        if entry not in used:
            findings.append(
                {"file": allowlist.name, "line": 0, "target": entry.target, "reason": f"stale entry for {entry.doc}"}
            )
    return {"checked": checked, "skipped": skipped, "findings": findings}


def _gitignored(root: Path, targets: list[str]) -> set[str]:
    if not targets:
        return set()
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "check-ignore", "--no-index", "--stdin"],
            input="\n".join(targets),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    return set(out.splitlines())


# ─── Wrapped validators ──────────────────────────────────────────────────────


def check_doc_links(root: Path = REPO_ROOT) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    checked = 0
    for scope in ("docs", "toolkit"):
        payload, error = _run_json("validate-doc-links.py", "--scope", scope)
        if payload is None:
            return {"error": error}
        checked += int(payload.get("checked", 0))
        for item in payload.get("broken", []):
            findings.append({"scope": scope, **item} if isinstance(item, dict) else {"scope": scope, "item": item})
    return {"checked": checked, "findings": findings}


def check_cli_flags(root: Path = REPO_ROOT) -> dict[str, Any]:
    vdc = _validator("validate-doc-commands")
    checked, findings = vdc.check_toolkit(root, dirs=FLAG_DIRS)
    return {"checked": checked, "findings": findings}


def check_doc_counts(root: Path = REPO_ROOT) -> dict[str, Any]:
    payload, error = _run_json("validate-doc-counts.py", "--repo-root", str(root))
    if payload is None:
        return {"error": error}
    return {"checked": payload.get("checked", 0), "findings": payload.get("drifts", [])}


def check_index(root: Path = REPO_ROOT) -> dict[str, Any]:
    index_path = root / "skills" / "INDEX.json"
    if not index_path.is_file():
        return {"error": "skills/INDEX.json missing; run python3 scripts/generate-skill-index.py"}
    vii = _validator("validate-index-integrity")
    index = vii.merge_skill_indexes(index_path)
    findings: list[dict[str, Any]] = []
    errors, _ = vii.check_skill_coverage(index, root)
    findings += [{"source": "index-coverage", "detail": line.strip()} for line in errors]
    errors, _ = vii.check_skill_files(index, root, vii.build_overlay_roots(root))
    findings += [{"source": "index-files", "detail": line.strip()} for line in errors]
    try:
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "check-routing-drift.py")],
            capture_output=True,
            text=True,
            timeout=VALIDATOR_TIMEOUT_S,
            cwd=str(root),
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"error": f"check-routing-drift.py: {type(exc).__name__}"}
    if proc.returncode != 0:
        detail = (proc.stdout + proc.stderr).strip()[:500]
        findings.append({"source": "routing-manifest", "detail": detail})
    return {"checked": len(index.get("skills", {})), "findings": findings}


RUNNERS: dict[str, Callable[[Path], dict[str, Any]]] = {
    "path-refs": check_path_refs,
    "doc-links": check_doc_links,
    "cli-flags": check_cli_flags,
    "doc-counts": check_doc_counts,
    "index": check_index,
}


def run_checks(names: list[str], root: Path = REPO_ROOT) -> dict[str, Any]:
    """Run the named checks; a check that crashes reports status=error with a reason, never aborts the audit."""
    results: dict[str, Any] = {}
    for name in names:
        started = time.perf_counter()
        try:
            result = RUNNERS[name](root)
        except Exception as exc:  # one broken validator must not hide the others
            result = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        result["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
        if "error" in result:
            result["status"] = "error"
        else:
            result["status"] = "findings" if result["findings"] else "ok"
        results[name] = result
    total = sum(len(r.get("findings", [])) for r in results.values())
    errored = [name for name, r in results.items() if r["status"] == "error"]
    return {"checks": results, "total_findings": total, "errored": errored}


def _format_finding(item: dict[str, Any]) -> str:
    if "file" in item and "target" in item:
        line = f"{item['file']}:{item['line']}: `{item['target']}` [{item['reason']}]"
        return f"{line} -> {item['suggestion']}" if item.get("suggestion") else line
    if "source" in item and "problem" in item:
        return f"{item['source']}:{item['line']}: {item['target']}: {item['problem']}"
    return json.dumps(item, sort_keys=True)


def render_text(report: dict[str, Any], limit: int) -> str:
    lines = ["Factory drift audit (advisory)"]
    for name, result in report["checks"].items():
        if result["status"] == "error":
            lines.append(f"\n[{name}] ERROR ({result['elapsed_ms']} ms): {result['error']}")
            continue
        extra = f", skipped {result['skipped']}" if result.get("skipped") else ""
        lines.append(
            f"\n[{name}] {len(result['findings'])} finding(s), checked {result['checked']}{extra} "
            f"({result['elapsed_ms']} ms)"
        )
        for item in result["findings"][:limit]:
            lines.append(f"  {_format_finding(item)}")
        hidden = len(result["findings"]) - limit
        if hidden > 0:
            lines.append(f"  ... {hidden} more (use --json or --limit)")
    lines.append(f"\nTotal findings: {report['total_findings']}; checks errored: {report['errored'] or 'none'}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="append", choices=CHECKS, help="run only this check (repeatable)")
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")
    parser.add_argument("--limit", type=int, default=25, help="findings shown per check in text output (default 25)")
    parser.add_argument("--strict", action="store_true", help="exit 1 on any finding or errored check")
    args = parser.parse_args(argv)
    names = list(dict.fromkeys(args.check)) if args.check else list(CHECKS)
    report = run_checks(names)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(render_text(report, args.limit))
    for name, result in report["checks"].items():
        print(
            f"[audit-factory-drift] check={name} status={result['status']} "
            f"findings={len(result.get('findings', []))} elapsed_ms={result['elapsed_ms']}",
            file=sys.stderr,
        )
    if args.strict and (report["total_findings"] or report["errored"]):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
