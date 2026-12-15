#!/usr/bin/env python3
"""PR risk classification — deterministic path + size signals.

Maps a diff's file list and line counts to a risk level (low/medium/high)
and a size tier (small/medium/large). Emits a split recommendation when the
change exceeds 800 lines.

Policy: skills/process/pr-workflow/references/pr-risk-policy.md
Sizing:  scripts/right-size-review.py (tier data reused, not duplicated)

Usage:
    python3 scripts/pr-risk-classify.py --base main
    python3 scripts/pr-risk-classify.py --base main --head HEAD
    echo "10 5 hooks/pre-check.py" | python3 scripts/pr-risk-classify.py --stdin

Output: JSON {risk, size_tier, total_lines, file_count, recommend_split,
              reasons, high_risk_files, review_lane, blast_tier, tier_counts,
              codeowners, recovery_prompts, reason_codes}.

Blast-radius tiers (path-only, before size escalation): low (docs, tests,
comment-only diffs), standard, high (hooks, install, CI, settings, root policy,
security/auth/compliance paths). A CODEOWNERS entry keeps a file at standard
or above and names its reviewers. right-size-review.py reads blast_radius() to
size the reviewer roster.
Exit 0 always (advisory; PHILOSOPHY.md: a new check starts advisory).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

# --- Path risk patterns ------------------------------------------------------

# HIGH: infrastructure, safety hooks, install, sync, settings, root policy.
_HIGH_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"^hooks/"),
    re.compile(r"^\.github/"),
    re.compile(r"^install\.sh$"),
    re.compile(r"^scripts/sync-"),
    re.compile(r"^\.claude/settings\.json$"),
    re.compile(r"^\.claude/settings\.local\.json$"),
    re.compile(r"^AGENTS\.md$"),
    re.compile(r"^CLAUDE\.md$"),
    re.compile(r"^(?:docs/)?CODEOWNERS$"),
    # Whole path segment named for a security domain, or a file stem that
    # starts with one ("auth.py", "security-review-scan.py"). "author" and
    # "workflow-authoring" stay out. Markdown prose about security is not
    # security code, so .md files fall through to the other rules.
    re.compile(
        r"^(?!.*\.md$)(?:.*/)?(?:security|auth|authn|authz|oauth2?|compliance|secrets?|credentials?|permissions?|sudoers)"
        r"(?:/|\.|[-_]|$)"
    ),
]

# LOW: docs, ADRs, non-root markdown (excluding SKILL.md), INDEX.json,
# skill reference markdown.
_LOW_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"^docs/"),
    re.compile(r"^adr/"),
    re.compile(r"^.+/INDEX\.json$"),
    re.compile(r"^INDEX\.json$"),
    re.compile(r"^skills/.+/references/.*\.md$"),
    re.compile(r"^agents/.+/references/.*\.md$"),
    # Tests: test directories, fixtures, and test-file naming conventions.
    re.compile(r"(?:^|/)(?:tests?|__tests__|testdata|fixtures)/"),
    re.compile(r"(?:^|/)test_[^/]*\.py$"),
    re.compile(r"_test\.(?:py|go)$"),
    re.compile(r"\.(?:test|spec)\.[cm]?[jt]sx?$"),
]

_TIER_LABEL = {"low": "low", "medium": "standard", "high": "high"}
_CODEOWNERS_LOCATIONS = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")

# Comment prefixes per extension. Pragma comments change tool behavior, so
# they never count as comment-only.
_HASH_EXTS = {".py", ".sh", ".bash", ".yml", ".yaml", ".toml", ".rb", ".cfg", ".ini"}
_SLASH_EXTS = {".go", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".c", ".h", ".cc", ".cpp", ".java", ".rs", ".kt"}
_PRAGMA = re.compile(
    r"^(?:#!|#\s*(?:noqa|type:|pragma|fmt:|pylint:|ruff:|mypy:|nosec|shellcheck)|"
    r"//\s*(?:go:|\+build|eslint|@ts-|nolint|prettier-ignore)|///\s*<reference)"
)

# Rollback and recovery prompts for high-tier files, by category.
_RECOVERY_PROMPTS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"^hooks/"),
        "Hook recovery: name the settings entry or env toggle that disables this hook, "
        "and state whether it fails open or closed on error.",
    ),
    (
        re.compile(r"^(?:install\.sh$|scripts/sync-)"),
        "Installer recovery: run install.sh --dry-run in a temp HOME and state how a user "
        "returns to the previous install.",
    ),
    (
        re.compile(r"^\.github/|CODEOWNERS$"),
        "CI recovery: confirm a one-commit revert restores the workflow and that required "
        "checks still run on the PR head.",
    ),
    (
        re.compile(r"^(?:\.claude/settings(?:\.local)?\.json|AGENTS\.md|CLAUDE\.md)$"),
        "Policy recovery: list the permissions or rules that change and the one-commit revert.",
    ),
    (
        _HIGH_PATTERNS[-1],
        "Security recovery: state the revert path, any credential rotation or session "
        "invalidation it needs, and how a failure surfaces.",
    ),
]
_ROLLBACK_PROMPT = (
    "Rollback plan: name the revert commit or flag that undoes this change and the check that proves recovery."
)


# --- Size thresholds ---------------------------------------------------------

_SIZE_SMALL = 200
_SIZE_LARGE = 800  # Tier 3+ from right-size-review; triggers recommend_split.


def classify_path(path: str) -> str:
    """Return 'high', 'low', or 'medium' for a single file path."""
    for pat in _HIGH_PATTERNS:
        if pat.search(path):
            return "high"
    for pat in _LOW_PATTERNS:
        if pat.search(path):
            return "low"
    return "medium"


def _codeowners_regex(pattern: str) -> re.Pattern[str]:
    """Translate one CODEOWNERS (gitignore-style) pattern to a path regex."""
    anchored = pattern.startswith("/") or "/" in pattern.rstrip("/")
    pat = pattern.strip("/")
    out = ""
    i = 0
    while i < len(pat):
        if pat.startswith("**", i):
            out += ".*"
            i += 2
        elif pat[i] == "*":
            out += "[^/]*"
            i += 1
        elif pat[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(pat[i])
            i += 1
    prefix = "^" if anchored else "(?:^|.*/)"
    # A pattern matches the path itself or anything below a matching
    # directory, except "dir/*", which GitHub limits to direct children.
    subtree = "" if pat.endswith("/*") else "(?:/.*)?"
    return re.compile(prefix + out + subtree + "$")


def load_codeowners(repo_root: str | None) -> tuple[str | None, list[tuple[re.Pattern[str], str, list[str]]]]:
    """Return (codeowners_path, [(regex, pattern, reviewers)]) from the first file GitHub would use."""
    if not repo_root:
        return None, []
    for rel in _CODEOWNERS_LOCATIONS:
        path = os.path.join(repo_root, rel)
        if not os.path.isfile(path):
            continue
        rules: list[tuple[re.Pattern[str], str, list[str]]] = []
        with open(path, encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.split("#", 1)[0].strip()
                if not line:
                    continue
                parts = line.split()
                rules.append((_codeowners_regex(parts[0]), parts[0], parts[1:]))
        return rel, rules
    return None, []


def codeowners_for(path: str, rules: list[tuple[re.Pattern[str], str, list[str]]]) -> list[str] | None:
    """Reviewers from the last matching rule; None for no match or a catch-all rule."""
    match: tuple[str, list[str]] | None = None
    for regex, pattern, reviewers in rules:
        if regex.match(path):
            match = (pattern, reviewers)
    if match is None or match[0] in ("*", "/*", "**", "/**") or not match[1]:
        return None
    return match[1]


def _is_comment(line: str, ext: str) -> bool:
    text = line.strip()
    if not text:
        return True
    if _PRAGMA.match(text):
        return False
    if ext in _HASH_EXTS:
        return text.startswith("#")
    if ext in _SLASH_EXTS:
        return text.startswith(("//", "/*", "*", "*/"))
    return False


def parse_comment_only(diff_text: str) -> set[str]:
    """Files whose every added and removed line in a -U0 diff is blank or a comment."""
    verdict: dict[str, bool] = {}
    path: str | None = None
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            path = None
        elif line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
            if path is not None:
                verdict.setdefault(path, True)
        elif path and line[:1] in "+-" and not line.startswith(("+++", "---")):
            if not _is_comment(line[1:], os.path.splitext(path)[1]):
                verdict[path] = False
    return {p for p, ok in verdict.items() if ok}


def comment_only_files(base: str | None, head: str) -> set[str]:
    rng = [f"{base}...{head}"] if base else [head]
    try:
        out = subprocess.run(
            ["git", "diff", "-U0", "--no-color", "--no-ext-diff", *rng],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except (subprocess.CalledProcessError, FileNotFoundError):
        return set()
    return parse_comment_only(out)


def repo_root() -> str | None:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None


def blast_radius(
    paths: list[str],
    *,
    root: str | None = None,
    comment_only: set[str] | frozenset[str] = frozenset(),
) -> dict:
    """Path-only blast-radius tier for a change.

    Per file: path rule, then comment-only demotes standard to low, then a
    CODEOWNERS entry that names reviewers raises low to standard. High never
    drops. The change tier is the highest file tier.
    """
    co_path, rules = load_codeowners(root)
    reason_codes: list[str] = ["codeowners_present" if co_path else "codeowners_absent"]
    per_file: dict[str, str] = {}
    owned: list[dict] = []
    for path in paths:
        tier = classify_path(path)
        if tier == "medium" and path in comment_only:
            tier = "low"
            reason_codes.append("comment_only_demoted")
        reviewers = codeowners_for(path, rules) if rules else None
        if reviewers:
            owned.append({"file": path, "reviewers": reviewers})
            if tier == "low":
                tier = "medium"
                reason_codes.append("codeowners_floor")
        per_file[path] = tier
    counts = {label: 0 for label in ("low", "standard", "high")}
    for tier in per_file.values():
        counts[_TIER_LABEL[tier]] += 1
    if not paths:
        change_tier = "unknown"
    elif counts["high"]:
        change_tier = "high"
    elif counts["standard"]:
        change_tier = "standard"
    else:
        change_tier = "low"
    high_files = [p for p, t in per_file.items() if t == "high"]
    prompts: list[str] = []
    if high_files:
        prompts.append(_ROLLBACK_PROMPT)
        for regex, prompt in _RECOVERY_PROMPTS:
            if any(regex.search(p) for p in high_files) and prompt not in prompts:
                prompts.append(prompt)
        reason_codes.append("blast_high_recovery_prompts")
    return {
        "blast_tier": change_tier,
        "per_file": per_file,
        "tier_counts": counts,
        "high_files": high_files,
        "codeowners": {"file": co_path, "owned_files": owned[:10], "owned_count": len(owned)},
        "recovery_prompts": prompts,
        "reason_codes": sorted(set(reason_codes), key=reason_codes.index),
    }


def size_tier(total_lines: int) -> str:
    """Map total changed lines to a size label."""
    if total_lines <= _SIZE_SMALL:
        return "small"
    if total_lines <= _SIZE_LARGE:
        return "medium"
    return "large"


def classify(
    files: list[tuple[str, int]],
    *,
    root: str | None = None,
    comment_only: set[str] | frozenset[str] = frozenset(),
) -> dict:
    """Classify risk from a list of (path, added+deleted lines) tuples.

    Returns the full result dict ready for JSON serialization.
    """
    if not files:
        return {
            "risk": "low",
            "size_tier": "small",
            "total_lines": 0,
            "file_count": 0,
            "recommend_split": False,
            "reasons": ["empty diff"],
            "high_risk_files": [],
            "review_lane": "quick-single",
            "blast_tier": "unknown",
            "tier_counts": {"low": 0, "standard": 0, "high": 0},
            "codeowners": {"file": None, "owned_files": [], "owned_count": 0},
            "recovery_prompts": [],
            "reason_codes": ["empty_diff"],
        }

    total_lines = sum(lines for _, lines in files)
    file_count = len(files)
    st = size_tier(total_lines)

    blast = blast_radius([p for p, _ in files], root=root, comment_only=comment_only)
    path_risks = list(blast["per_file"].values())
    high_files = blast["high_files"]

    has_high = len(high_files) > 0
    all_low = all(r == "low" for r in path_risks)

    reasons: list[str] = []

    # Risk resolution (policy rules 1-6).
    if has_high:
        risk = "high"
        reasons.append(f"high-risk paths: {', '.join(high_files[:5])}")
        if len(high_files) > 5:
            reasons.append(f"...and {len(high_files) - 5} more high-risk files")
    elif all_low:
        if st == "small":
            risk = "low"
            reasons.append(f"{file_count} files changed, all in low-risk paths")
        elif st == "medium":
            risk = "medium"
            reasons.append("all low-risk paths but size escalates to medium")
        else:
            risk = "high"
            reasons.append("all low-risk paths but size escalates to high (801+ lines)")
    else:
        risk = "medium"
        reasons.append(f"{file_count} files changed across medium-risk paths")

    recommend_split = total_lines > _SIZE_LARGE
    if recommend_split:
        reasons.append(f"{total_lines} lines changed exceeds 800-line ceiling; consider splitting")

    # Review lane.
    lane_map = {
        "low": "quick-single",
        "medium": "full-roster",
        "high": "full-roster-plus-sign-off",
    }

    return {
        "risk": risk,
        "size_tier": st,
        "total_lines": total_lines,
        "file_count": file_count,
        "recommend_split": recommend_split,
        "reasons": reasons,
        "high_risk_files": high_files,
        "review_lane": lane_map[risk],
        "blast_tier": blast["blast_tier"],
        "tier_counts": blast["tier_counts"],
        "codeowners": blast["codeowners"],
        "recovery_prompts": blast["recovery_prompts"],
        "reason_codes": blast["reason_codes"],
    }


# --- Git integration ---------------------------------------------------------


def _git_numstat(base: str | None, head: str) -> list[tuple[str, int]]:
    """Parse git diff --numstat into (path, added+deleted) tuples."""
    if base:
        cmd = ["git", "diff", "--numstat", f"{base}...{head}"]
    else:
        cmd = ["git", "diff", "--numstat", head]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    except (subprocess.CalledProcessError, FileNotFoundError):
        return []
    return _parse_numstat(out)


def _parse_numstat(raw: str) -> list[tuple[str, int]]:
    """Parse raw numstat output into (path, total_changed_lines) tuples.

    Binary files show as '-\t-\tpath'; count those as 0 lines.
    """
    result: list[tuple[str, int]] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split("\t", 2)
        if len(parts) < 3:
            continue
        added_s, deleted_s, path = parts
        try:
            added = int(added_s)
            deleted = int(deleted_s)
        except ValueError:
            # Binary file: '-' for added/deleted.
            added, deleted = 0, 0
        result.append((path, added + deleted))
    return result


def _parse_stdin() -> list[tuple[str, int]]:
    """Read numstat-format lines from stdin."""
    return _parse_numstat(sys.stdin.read())


# --- CLI ---------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description="PR risk classification.")
    parser.add_argument("--base", help="git base ref (e.g. main)")
    parser.add_argument("--head", default="HEAD", help="git head ref (default: HEAD)")
    parser.add_argument(
        "--stdin",
        action="store_true",
        help="read numstat-format lines from stdin instead of running git",
    )
    args = parser.parse_args()

    root = repo_root()
    comment_only: set[str] = set()
    if args.stdin:
        files = _parse_stdin()
    else:
        if args.base is None:
            print(
                "warning: no --base given; diffing against the working tree, not a branch",
                file=sys.stderr,
            )
        files = _git_numstat(args.base, args.head)
        comment_only = comment_only_files(args.base, args.head)

    result = classify(files, root=root, comment_only=comment_only)
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
