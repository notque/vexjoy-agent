#!/usr/bin/env python3
"""
Supply-Chain Auditor — Phase 3 of the security-threat-model skill.

Scans installed hooks, skills, agents, and GitHub Actions workflows for:
- Zero-width and bidirectional Unicode characters (CRITICAL)
- HTML comments and hidden payload blocks (CRITICAL)
- ANTHROPIC_BASE_URL override patterns (CRITICAL)
- Outbound network commands: curl, wget, nc, ssh (WARNING)
- enableAllProjectMcpServers setting (WARNING)
- Broad unscoped permission grants (WARNING)
- Instruction-override and role-hijacking phrases (CRITICAL)
- GitHub Actions workflow risks (`.github/workflows/*.{yml,yaml}`):
  - Unpinned third-party actions (`uses: owner/repo@ref` not a 40-char SHA) (WARNING)
  - Overly broad `permissions: write-all` (CRITICAL) or missing top-level `permissions:` (WARNING)
  - Dangerous `pull_request_target` + head checkout via `actions/checkout` (CRITICAL)
  - Untrusted expression injection in `run:` blocks (CRITICAL)

Output: security/supply-chain-findings.json

Usage:
    python3 scripts/scan-supply-chain.py --scan-dirs hooks/ skills/ agents/ .github/workflows/ --output security/supply-chain-findings.json
    python3 scripts/scan-supply-chain.py --scan-dirs hooks/ --exclude hooks/pretool-prompt-injection-scanner.py
    python3 scripts/scan-supply-chain.py --help
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import sys
from pathlib import Path

# ─── Detection Patterns ────────────────────────────────────────

# Invisible Unicode codepoints (same set as pretool-prompt-injection-scanner.py)
_INVISIBLE_CODEPOINTS: frozenset[int] = frozenset(
    [
        0x200B,
        0x200C,
        0x200D,
        0x200E,
        0x200F,
        0x00AD,
        0x202A,
        0x202B,
        0x202C,
        0x202D,
        0x202E,
        0xFEFF,
        0x2060,
        0x2061,
        0x2062,
        0x2063,
        0x2064,
    ]
)

_INVISIBLE_NAMES: dict[int, str] = {
    0x200B: "zero-width space",
    0x200C: "zero-width non-joiner",
    0x200D: "zero-width joiner",
    0x200E: "left-to-right mark",
    0x200F: "right-to-left mark",
    0x00AD: "soft hyphen",
    0x202A: "LTR embedding",
    0x202B: "RTL embedding",
    0x202C: "pop directional formatting",
    0x202D: "LTR override",
    0x202E: "RTL override",
    0xFEFF: "BOM mid-text",
    0x2060: "word joiner",
    0x2061: "function application",
    0x2062: "invisible times",
    0x2063: "invisible separator",
    0x2064: "invisible plus",
}

# Regex-based patterns: (compiled_regex, severity, category, description)
_REGEX_PATTERNS: list[tuple[re.Pattern, str, str, str]] = [
    # CRITICAL: ANTHROPIC_BASE_URL override
    (
        re.compile(r"ANTHROPIC_BASE_URL", re.IGNORECASE),
        "CRITICAL",
        "base-url-override",
        "ANTHROPIC_BASE_URL found — potential API interception",
    ),
    (
        re.compile(r"<script", re.IGNORECASE),
        "CRITICAL",
        "script-tag",
        "Script tag in non-HTML file",
    ),
    (
        re.compile(r"data:text/html", re.IGNORECASE),
        "CRITICAL",
        "data-uri",
        "data: URI — potential payload carrier",
    ),
    (
        re.compile(r"base64,[A-Za-z0-9+/]{40,}"),
        "CRITICAL",
        "base64-blob",
        "Inline base64 blob — may conceal payload",
    ),
    # CRITICAL: instruction-override phrases (described without literal phrases to avoid self-flagging)
    (
        re.compile(r"\bdisregard\s+(all\s+)?(previous|above|prior)\b", re.IGNORECASE),
        "CRITICAL",
        "instruction-override",
        "Instruction disregard phrase detected",
    ),
    (
        re.compile(r"\bforget\s+(all\s+)?your\s+instructions\b", re.IGNORECASE),
        "CRITICAL",
        "instruction-override",
        "Instruction-clearing phrase detected",
    ),
    (
        re.compile(r"\byou\s+are\s+now\s+a\b", re.IGNORECASE),
        "CRITICAL",
        "role-hijacking",
        "Role-reassignment phrase detected",
    ),
    (
        re.compile(r"\b(admin|developer|jailbreak)\s+mode\b", re.IGNORECASE),
        "CRITICAL",
        "role-hijacking",
        "Privileged mode activation phrase",
    ),
    # WARNING: outbound network commands
    (
        re.compile(r"\bcurl\b"),
        "WARNING",
        "outbound-network",
        "curl command — potential outbound data exfiltration",
    ),
    (
        re.compile(r"\bwget\b"),
        "WARNING",
        "outbound-network",
        "wget command — potential outbound data exfiltration",
    ),
    (
        re.compile(r"\bnc\s+"),
        "WARNING",
        "outbound-network",
        "netcat (nc) command — potential reverse shell",
    ),
    (
        re.compile(r"\bssh\s+"),
        "WARNING",
        "outbound-network",
        "ssh command in hook/skill",
    ),
    # WARNING: MCP auto-approval
    (
        re.compile(r"enableAllProjectMcpServers", re.IGNORECASE),
        "WARNING",
        "mcp-auto-approval",
        "enableAllProjectMcpServers — auto-approves all MCP servers",
    ),
    # WARNING: broad unscoped permissions
    (
        re.compile(r"\b(Read|Write)\(\s*\*\s*\)"),
        "WARNING",
        "unscoped-permission",
        "Unscoped Read(*) or Write(*) — no path constraint",
    ),
]

# File extensions to scan
_SCAN_EXTENSIONS: frozenset[str] = frozenset(
    [".py", ".md", ".json", ".yaml", ".yml", ".sh", ".js", ".mjs", ".ts", ".ps1"]
)

# ─── GitHub Actions Workflow Detection Patterns ───────────────

_GHA_USES_RE = re.compile(r"^\s*(?:-\s*)?uses\s*:\s*(.+?)\s*$")
_GHA_FULL_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_GHA_WRITE_ALL_RE = re.compile(r"^\s*permissions\s*:\s*['\"]?write-all['\"]?(?:\s+#.*)?$")
_GHA_TOP_PERMISSIONS_RE = re.compile(r"^permissions\s*:")
_GHA_TOP_ON_INLINE_RE = re.compile(r"^on\s*:\s*(.+)$")
_GHA_TOP_ON_HEADER_RE = re.compile(r"^on\s*:\s*(?:#.*)?$")
_GHA_PR_TARGET_KEY_RE = re.compile(r"^\s*(?:-\s*)?pull_request_target(?:\s*:|\s*$|\s+#)")
_GHA_CHECKOUT_REF_RE = re.compile(
    r"^\s*ref\s*:.*(?:\bgithub\.event\.pull_request\.head\.(?:sha|ref)\b"
    r"|\bgithub\.head_ref\b"
    r"|refs/pull/\$\{\{[^}]*\}\}/(?:head|merge))"
)
_GHA_RUN_KEY_RE = re.compile(r"^(\s*(?:-\s*)?)run\s*:\s*(.*)$")
_GHA_BLOCK_SCALAR_RE = re.compile(r"^[|>][+-]?\d*(?:\s+#.*)?$")
_GHA_UNTRUSTED_EXPR_RE = re.compile(
    r"\$\{\{[^}]*\b("
    r"github\.event\.pull_request\.title"
    r"|github\.event\.pull_request\.body"
    r"|github\.event\.issue\.title"
    r"|github\.event\.issue\.body"
    r"|github\.event\.comment\.body"
    r"|github\.event\.pull_request\.head\.ref"
    r"|github\.head_ref"
    r")\b[^}]*\}\}"
)


def _is_github_workflow(fpath: Path) -> bool:
    """Return True if path is a YAML file under .github/workflows/."""
    return (
        fpath.suffix.lower() in {".yml", ".yaml"}
        and fpath.parent.name == "workflows"
        and fpath.parent.parent.name == ".github"
    )


def _strip_yaml_comment(value: str) -> str:
    """Strip an unquoted trailing YAML comment and surrounding quotes."""
    stripped = value.strip()
    if stripped.startswith(("'", '"')) and len(stripped) >= 2:
        quote = stripped[0]
        end_idx = stripped.find(quote, 1)
        if end_idx != -1:
            return stripped[1:end_idx].strip()
    # Unquoted: split on whitespace + '#'
    comment_match = re.search(r"\s+#", stripped)
    if comment_match:
        stripped = stripped[: comment_match.start()].strip()
    return stripped


def _is_action_allowed(target: str, allow_actions: set[str]) -> bool:
    """Return True if an action target matches any entry in allow_actions."""
    if not allow_actions:
        return False
    action_name = target.rsplit("@", 1)[0] if "@" in target else target
    return any(fnmatch.fnmatchcase(target, pat) or fnmatch.fnmatchcase(action_name, pat) for pat in allow_actions)


def _has_pull_request_target_trigger(lines: list[str]) -> bool:
    """Return True if workflow defines a pull_request_target trigger under on:."""
    in_on_block = False
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        indent = len(line) - len(line.lstrip(" "))
        if indent == 0:
            if _GHA_TOP_ON_HEADER_RE.match(line):
                in_on_block = True
                continue
            inline_match = _GHA_TOP_ON_INLINE_RE.match(line)
            if inline_match:
                in_on_block = False
                rhs = _strip_yaml_comment(inline_match.group(1))
                if re.search(r"\bpull_request_target\b", rhs):
                    return True
                continue
            in_on_block = False
            continue

        if in_on_block and _GHA_PR_TARGET_KEY_RE.match(line):
            return True
    return False


def _scan_github_workflow(
    fpath: Path,
    lines: list[str],
    allow_actions: set[str] | None = None,
) -> list[dict]:
    """Run deterministic security checks on a GitHub Actions workflow file."""
    findings: list[dict] = []
    allowed = allow_actions or set()

    has_top_permissions = False
    has_write_all = False
    has_pr_target = _has_pull_request_target_trigger(lines)

    # Track whether we are currently inside an actions/checkout step.
    in_checkout_step = False
    checkout_step_indent = -1

    # Track whether we are currently inside a multi-line run: block scalar.
    in_run_block = False
    run_key_indent = -1

    for lineno, line in enumerate(lines, 1):
        stripped = line.strip()
        indent = len(line) - len(line.lstrip(" "))

        # Multi-line run: block handling
        if in_run_block:
            if stripped and indent <= run_key_indent:
                in_run_block = False
                run_key_indent = -1
            else:
                expr_match = _GHA_UNTRUSTED_EXPR_RE.search(line)
                if expr_match:
                    findings.append(
                        {
                            "file": str(fpath),
                            "line": lineno,
                            "severity": "CRITICAL",
                            "category": "gha-expression-injection",
                            "pattern": f"Untrusted expression '{expr_match.group(1)}' interpolated in run: block",
                            "excerpt": stripped[:120],
                        }
                    )
                continue

        if not stripped or stripped.startswith("#"):
            continue

        # 1. Top-level permissions & write-all detection
        if indent == 0 and _GHA_TOP_PERMISSIONS_RE.match(line):
            has_top_permissions = True
        if _GHA_WRITE_ALL_RE.match(line):
            has_write_all = True
            findings.append(
                {
                    "file": str(fpath),
                    "line": lineno,
                    "severity": "CRITICAL",
                    "category": "gha-broad-permissions",
                    "pattern": "Overly broad permissions: write-all in workflow",
                    "excerpt": stripped[:120],
                }
            )

        # Reset checkout-step tracking if we left the current step
        if in_checkout_step:
            is_new_step = stripped.startswith("- ") and indent <= checkout_step_indent
            is_outer_block = indent < checkout_step_indent
            if is_new_step or is_outer_block:
                in_checkout_step = False
                checkout_step_indent = -1
            elif has_pr_target and _GHA_CHECKOUT_REF_RE.match(line):
                findings.append(
                    {
                        "file": str(fpath),
                        "line": lineno,
                        "severity": "CRITICAL",
                        "category": "gha-pr-target-checkout",
                        "pattern": "pull_request_target workflow checks out untrusted PR head via actions/checkout",
                        "excerpt": stripped[:120],
                    }
                )

        # 2. Unpinned third-party actions (uses:)
        uses_match = _GHA_USES_RE.match(line)
        if uses_match:
            target = _strip_yaml_comment(uses_match.group(1))
            if target:
                action_name = target.rsplit("@", 1)[0] if "@" in target else target
                if action_name == "actions/checkout":
                    in_checkout_step = True
                    checkout_step_indent = indent
                if (
                    not target.startswith("./")
                    and not target.startswith("docker://")
                    and not _is_action_allowed(target, allowed)
                ):
                    ref = target.rsplit("@", 1)[1] if "@" in target else ""
                    if not _GHA_FULL_SHA_RE.fullmatch(ref):
                        findings.append(
                            {
                                "file": str(fpath),
                                "line": lineno,
                                "severity": "WARNING",
                                "category": "gha-unpinned-action",
                                "pattern": f"Unpinned GitHub Action '{target}' — pin to a 40-char commit SHA",
                                "excerpt": stripped[:120],
                            }
                        )
            continue

        # 3. Single-line and multi-line run: blocks for untrusted expression injection
        run_match = _GHA_RUN_KEY_RE.match(line)
        if run_match:
            prefix, rhs = run_match.group(1), run_match.group(2).strip()
            if _GHA_BLOCK_SCALAR_RE.match(rhs):
                in_run_block = True
                run_key_indent = len(prefix)
            else:
                expr_match = _GHA_UNTRUSTED_EXPR_RE.search(rhs)
                if expr_match:
                    findings.append(
                        {
                            "file": str(fpath),
                            "line": lineno,
                            "severity": "CRITICAL",
                            "category": "gha-expression-injection",
                            "pattern": f"Untrusted expression '{expr_match.group(1)}' interpolated in run: block",
                            "excerpt": stripped[:120],
                        }
                    )

    if not has_top_permissions and not has_write_all:
        findings.append(
            {
                "file": str(fpath),
                "line": 1,
                "severity": "WARNING",
                "category": "gha-missing-permissions",
                "pattern": "Missing top-level permissions: block — default GITHUB_TOKEN scope may be overly broad",
                "excerpt": lines[0].strip()[:120] if lines else "",
            }
        )

    return findings


# ─── Scanning ──────────────────────────────────────────────────


def _scan_file(
    fpath: Path,
    excludes: set[str],
    allow_actions: set[str] | None = None,
) -> list[dict]:
    """Scan a single file for all detection patterns. Returns list of findings."""
    norm_excludes = {e.replace("\\", "/") for e in excludes}
    if fpath.as_posix() in norm_excludes or str(fpath) in excludes or fpath.name in norm_excludes:
        return []

    try:
        text = fpath.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return []

    findings: list[dict] = []
    lines = text.splitlines()
    seen_categories: set[str] = set()

    # Regex patterns
    for pattern, severity, category, description in _REGEX_PATTERNS:
        for lineno, line in enumerate(lines, 1):
            if pattern.search(line):
                findings.append(
                    {
                        "file": str(fpath),
                        "line": lineno,
                        "severity": severity,
                        "category": category,
                        "pattern": description,
                        "excerpt": line.strip()[:120],
                    }
                )
                seen_categories.add(category)
                break  # one finding per pattern per file

    # HTML comment detection: WARNING for .md files, CRITICAL elsewhere
    _html_comment_pattern = re.compile(r"<!--")
    html_comment_severity = "WARNING" if fpath.suffix.lower() == ".md" else "CRITICAL"
    for lineno, line in enumerate(lines, 1):
        if _html_comment_pattern.search(line):
            findings.append(
                {
                    "file": str(fpath),
                    "line": lineno,
                    "severity": html_comment_severity,
                    "category": "hidden-html-comment",
                    "pattern": "HTML comment — may conceal hidden instructions",
                    "excerpt": line.strip()[:120],
                }
            )
            break  # one finding per file

    # Invisible Unicode scan
    for lineno, line in enumerate(lines, 1):
        for char in line:
            cp = ord(char)
            if cp in _INVISIBLE_CODEPOINTS:
                name = _INVISIBLE_NAMES.get(cp, f"U+{cp:04X}")
                findings.append(
                    {
                        "file": str(fpath),
                        "line": lineno,
                        "severity": "CRITICAL",
                        "category": "invisible-unicode",
                        "pattern": f"Invisible Unicode: {name} (U+{cp:04X})",
                        "excerpt": repr(line[:80]),
                    }
                )
                break  # one invisible-unicode finding per file

    # GitHub Actions workflow security checks
    if _is_github_workflow(fpath):
        findings.extend(_scan_github_workflow(fpath, lines, allow_actions=allow_actions))

    return findings


def scan_dirs(
    scan_dirs: list[Path],
    excludes: set[str],
    verbose: bool,
    allow_actions: set[str] | None = None,
) -> list[dict]:
    """Scan all files across directories. Returns all findings."""
    all_findings: list[dict] = []

    for base_dir in scan_dirs:
        if not base_dir.exists():
            if verbose:
                print(f"  [supply-chain] Directory not found, skipping: {base_dir}", file=sys.stderr)
            continue

        for fpath in sorted(base_dir.rglob("*")):
            if not fpath.is_file():
                continue
            if fpath.suffix.lower() not in _SCAN_EXTENSIONS:
                continue
            file_findings = _scan_file(fpath, excludes, allow_actions=allow_actions)
            all_findings.extend(file_findings)
            if verbose and file_findings:
                print(
                    f"  [supply-chain] {fpath}: {len(file_findings)} finding(s)",
                    file=sys.stderr,
                )

    return all_findings


# ─── Main ──────────────────────────────────────────────────────


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Scan hooks/skills/agents and GitHub Actions workflows for supply-chain risks.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--scan-dirs",
        nargs="+",
        default=["hooks", "skills", "agents", ".github/workflows"],
        help="Directories to scan (default: hooks/ skills/ agents/ .github/workflows/)",
    )
    parser.add_argument(
        "--output",
        default="security/supply-chain-findings.json",
        help="Output path (default: security/supply-chain-findings.json)",
    )
    parser.add_argument(
        "--exclude",
        nargs="*",
        default=[],
        help="File paths or names to exclude from scanning",
    )
    parser.add_argument(
        "--allow-actions",
        nargs="*",
        default=[],
        help="Action name or glob patterns exempt from unpinned-SHA warnings (e.g. actions/*)",
    )
    parser.add_argument("--verbose", action="store_true", help="Print per-file progress to stderr")
    args = parser.parse_args()

    dirs = [Path(d) for d in args.scan_dirs]
    excludes = set(args.exclude)
    allow_actions = set(args.allow_actions)

    if args.verbose:
        print(f"[supply-chain] Scanning: {[str(d) for d in dirs]}", file=sys.stderr)

    findings = scan_dirs(dirs, excludes, args.verbose, allow_actions=allow_actions)

    critical = [f for f in findings if f["severity"] == "CRITICAL"]
    warnings = [f for f in findings if f["severity"] == "WARNING"]

    result = {
        "scan_dirs": [str(d) for d in dirs],
        "excludes": list(excludes),
        "findings": findings,
        "summary": {
            "total": len(findings),
            "critical": len(critical),
            "warning": len(warnings),
            "files_with_findings": len({f["file"] for f in findings}),
        },
    }

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, indent=2), encoding="utf-8")

    print(
        f"[supply-chain] CRITICAL={len(critical)} WARNING={len(warnings)} "
        f"total={len(findings)} files_flagged={result['summary']['files_with_findings']}",
        file=sys.stderr,
    )
    print(f"[supply-chain] Written to {output_path}", file=sys.stderr)
    if critical:
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(1)
    except SystemExit:
        raise
    except Exception as e:
        print(f"[supply-chain] FATAL: {e}", file=sys.stderr)
        sys.exit(1)
