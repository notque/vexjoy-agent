#!/usr/bin/env python3
"""Test review output schemas against valid and invalid examples.

Generates realistic example outputs for each review type (systematic and
parallel), validates them, then generates intentionally broken
outputs and confirms they fail validation with the expected errors.

Run with: python3 -m pytest scripts/tests/test_review_schemas.py -v
"""

from __future__ import annotations

# Import the validator module from the scripts/ directory.
# The filename uses hyphens (validate-review-output.py) so we use importlib.
import copy
import importlib.util
import textwrap
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("jsonschema", exc_type=ImportError)

_validator_path = Path(__file__).resolve().parent.parent / "validate-review-output.py"
_spec = importlib.util.spec_from_file_location("validate_review_output", _validator_path)
assert _spec is not None and _spec.loader is not None
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

load_schema = _mod.load_schema
parse_markdown = _mod.parse_markdown
validate_structure = _mod.validate_structure

# ---------------------------------------------------------------------------
# Test Fixtures: Valid Examples
# ---------------------------------------------------------------------------

VALID_SYSTEMATIC_MD = textwrap.dedent("""\
    # Code Review: feat/add-user-endpoint

    ## Summary
    Added a new REST endpoint for user creation with input validation and database persistence.
    The implementation follows existing patterns but has security concerns around input sanitization.

    ## Findings

    ### BLOCKING
    1. **SQL injection in user lookup** - `internal/api/handler.go:42`
       - Issue: Raw string interpolation in SQL query
       - Recommendation: Use parameterized queries via sqlx

    ### SHOULD FIX
    1. **Missing test for error path** - `internal/api/handler_test.go:15`
       - Issue: Only happy path tested, no test for duplicate user error
       - Recommendation: Add test case for 409 conflict response
    2. **Debug logging left in** - `internal/api/handler.go:67`
       - Issue: fmt.Println used instead of structured logger
       - Recommendation: Replace with log.Info

    ### SUGGESTIONS
    1. **Consider extracting validation** - `internal/api/handler.go:30`
       - Issue: Inline validation could be a reusable middleware
       - Recommendation: Extract to validation middleware (optional, low priority)

    ## POSITIVE NOTES
    - Clean separation of handler and service layers
    - Good use of context propagation

    Risk Level: HIGH

    Verdict: BLOCK

    Rationale: SQL injection risk must be addressed before merge.
""")

VALID_SYSTEMATIC_JSON: dict[str, Any] = {
    "verdict": "NEEDS_CHANGES",
    "summary": "Clean implementation with good test coverage and proper error handling throughout.",
    "risk_level": "LOW",
    "findings": {
        "blocking": [],
        "should_fix": [
            {
                "title": "Missing edge case test",
                "location": "internal/api/handler_test.go:88",
                "description": "No test for empty input",
                "recommendation": "Add test case",
            }
        ],
        "suggestions": [],
    },
    "positives": ["Good error handling", "Clean code structure"],
}

VALID_PARALLEL_MD = textwrap.dedent("""\
    ## Parallel Review Complete

    ### Severity Matrix

    | Severity | Count | Summary |
    |----------|-------|---------|
    | Critical | 1     | SQL injection found |
    | High     | 2     | Logic errors in auth flow |
    | Medium   | 3     | Code quality issues |
    | Low      | 1     | Minor naming suggestion |

    ### Combined Findings

    #### CRITICAL
    1. [Security] SQL injection in user query - `internal/db/users.go:55`
       - Issue: Unparameterized query with user input
       - Recommendation: Use prepared statements

    #### HIGH
    1. [Business Logic] Race condition in concurrent updates - `internal/api/handler.go:102`
       - Issue: No mutex or transaction isolation for balance update
       - Recommendation: Wrap in transaction with row-level lock
    2. [Architecture] Circular dependency between packages - `internal/service/auth.go:15`
       - Issue: auth imports user, user imports auth
       - Recommendation: Extract shared interface to common package

    #### MEDIUM
    1. [Security] Missing rate limiting on login endpoint - `internal/api/routes.go:33`
       - Issue: No rate limit on POST /login
       - Recommendation: Add rate limiter middleware
    2. [Business Logic] Silent failure on notification send - `internal/service/notify.go:28`
       - Issue: Error from email service swallowed
       - Recommendation: Log error and return to caller
    3. [Architecture] Large handler function - `internal/api/handler.go:45`
       - Issue: 200+ line handler function
       - Recommendation: Extract into smaller functions

    #### LOW
    1. [Architecture] Inconsistent naming - `internal/models/user.go:12`
       - Issue: Mix of camelCase and snake_case in struct tags
       - Recommendation: Standardize on camelCase for JSON tags

    ### Summary by Reviewer

    | Reviewer       | CRITICAL | HIGH | MEDIUM | LOW |
    |----------------|----------|------|--------|-----|
    | Security       | 1        | 0    | 1      | 0   |
    | Business Logic | 0        | 1    | 1      | 0   |
    | Architecture   | 0        | 1    | 1      | 1   |

    ## What Was Done Well
    - Comprehensive error types defined
    - Good middleware chain structure

    ### Recommendation
    **BLOCK** - Critical SQL injection vulnerability must be fixed before merge.
""")

VALID_PARALLEL_JSON: dict[str, Any] = {
    "verdict": "NEEDS_CHANGES",
    "summary": "Several high-priority issues found across security and architecture domains.",
    "severity_matrix": {"critical": 0, "high": 3, "medium": 2, "low": 1},
    "reviewer_summary": [
        {"reviewer": "Security", "critical": 0, "high": 1, "medium": 1, "low": 0},
        {"reviewer": "Business Logic", "critical": 0, "high": 1, "medium": 0, "low": 0},
        {"reviewer": "Architecture", "critical": 0, "high": 1, "medium": 1, "low": 1},
    ],
    "findings": {
        "critical": [],
        "high": [
            {
                "title": "Missing auth check on admin endpoint",
                "location": "internal/api/admin.go:22",
                "reviewer": "Security",
            },
            {
                "title": "Incorrect balance calculation",
                "location": "internal/service/billing.go:89",
                "reviewer": "Business Logic",
            },
            {
                "title": "Monolithic handler needs splitting",
                "location": "internal/api/handler.go:15",
                "reviewer": "Architecture",
            },
        ],
        "medium": [
            {
                "title": "Missing input validation",
                "location": "internal/api/handler.go:44",
                "reviewer": "Security",
            },
            {
                "title": "Dead code in router",
                "location": "internal/api/routes.go:90",
                "reviewer": "Architecture",
            },
        ],
        "low": [
            {
                "title": "Inconsistent naming style",
                "location": "internal/models/user.go:5",
                "reviewer": "Architecture",
            },
        ],
    },
    "positives": ["Clean error types"],
}

# ---------------------------------------------------------------------------
# Test Fixtures: Invalid Examples
# ---------------------------------------------------------------------------


def _invalid_systematic_cases() -> list[tuple[str, dict[str, Any], str]]:
    """Return (name, data, expected_error_substring) tuples for systematic review."""
    return [
        (
            "missing_verdict",
            {
                "findings": {"blocking": [], "should_fix": [], "suggestions": []},
                "risk_level": "LOW",
            },
            "MISSING: verdict",
        ),
        (
            "bad_verdict_enum",
            {
                "verdict": "LGTM",
                "findings": {"blocking": [], "should_fix": [], "suggestions": []},
                "risk_level": "LOW",
            },
            "VALUE: verdict",
        ),
        (
            "missing_risk_level",
            {
                "verdict": "PASS",
                "findings": {"blocking": [], "should_fix": [], "suggestions": []},
            },
            "MISSING: risk_level",
        ),
        (
            "bad_risk_level",
            {
                "verdict": "PASS",
                "findings": {"blocking": [], "should_fix": [], "suggestions": []},
                "risk_level": "EXTREME",
            },
            "VALUE: risk_level",
        ),
        (
            "bad_location_format",
            {
                "verdict": "BLOCK",
                "findings": {
                    "blocking": [{"title": "Issue", "location": "handler.go"}],
                    "should_fix": [],
                    "suggestions": [],
                },
                "risk_level": "LOW",
            },
            "FORMAT: findings.blocking.0.location",
        ),
        (
            "missing_finding_title",
            {
                "verdict": "BLOCK",
                "findings": {
                    "blocking": [{"location": "handler.go:42"}],
                    "should_fix": [],
                    "suggestions": [],
                },
                "risk_level": "LOW",
            },
            "MISSING: title",
        ),
    ]


def _invalid_parallel_cases() -> list[tuple[str, dict[str, Any], str]]:
    """Return (name, data, expected_error_substring) tuples for parallel review."""
    return [
        (
            "missing_severity_matrix",
            {
                "verdict": "PASS",
                "findings": {"critical": [], "high": [], "medium": [], "low": []},
                "reviewer_summary": [
                    {"reviewer": "Security", "critical": 0, "high": 0, "medium": 0, "low": 0},
                ],
            },
            "MISSING: severity_matrix",
        ),
        (
            "missing_reviewer_summary",
            {
                "verdict": "PASS",
                "findings": {"critical": [], "high": [], "medium": [], "low": []},
                "severity_matrix": {"critical": 0, "high": 0, "medium": 0, "low": 0},
            },
            "MISSING: reviewer_summary",
        ),
        (
            "bad_verdict",
            {
                "verdict": "NEEDS-DISCUSSION",
                "findings": {"critical": [], "high": [], "medium": [], "low": []},
                "severity_matrix": {"critical": 0, "high": 0, "medium": 0, "low": 0},
                "reviewer_summary": [],
            },
            "VALUE: verdict",
        ),
        (
            "finding_missing_reviewer",
            {
                "verdict": "BLOCK",
                "findings": {
                    "critical": [{"title": "SQL injection", "location": "db.go:55"}],
                    "high": [],
                    "medium": [],
                    "low": [],
                },
                "severity_matrix": {"critical": 1, "high": 0, "medium": 0, "low": 0},
                "reviewer_summary": [
                    {"reviewer": "Security", "critical": 1, "high": 0, "medium": 0, "low": 0},
                ],
            },
            "MISSING: reviewer",
        ),
        (
            "negative_count_in_matrix",
            {
                "verdict": "PASS",
                "findings": {"critical": [], "high": [], "medium": [], "low": []},
                "severity_matrix": {"critical": -1, "high": 0, "medium": 0, "low": 0},
                "reviewer_summary": [],
            },
            "VALUE: severity_matrix.critical",
        ),
        (
            "missing_matrix_field",
            {
                "verdict": "PASS",
                "findings": {"critical": [], "high": [], "medium": [], "low": []},
                "severity_matrix": {"critical": 0, "high": 0, "medium": 0},
                "reviewer_summary": [],
            },
            "MISSING: low",
        ),
    ]


# ---------------------------------------------------------------------------
# Test Fixtures: Valid Markdown Examples (parsed then validated)
# ---------------------------------------------------------------------------

VALID_MD_FIXTURES: dict[str, str] = {
    "systematic": VALID_SYSTEMATIC_MD,
    "parallel": VALID_PARALLEL_MD,
}

VALID_JSON_FIXTURES: dict[str, dict[str, Any]] = {
    "systematic": VALID_SYSTEMATIC_JSON,
    "parallel": VALID_PARALLEL_JSON,
}

INVALID_CASES: dict[str, list[tuple[str, dict[str, Any], str]]] = {
    "systematic": _invalid_systematic_cases(),
    "parallel": _invalid_parallel_cases(),
}


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

ALL_TYPES = ("systematic", "parallel")


@pytest.mark.parametrize("rtype", ALL_TYPES)
def test_valid_json_validates(rtype: str) -> None:
    assert validate_structure(copy.deepcopy(VALID_JSON_FIXTURES[rtype]), rtype) == []


@pytest.mark.parametrize("rtype", ALL_TYPES)
def test_valid_markdown_parses_and_validates(rtype: str) -> None:
    parsed = parse_markdown(VALID_MD_FIXTURES[rtype], rtype)
    assert "verdict" in parsed, list(parsed)
    assert any(len(v) > 0 for v in parsed.get("findings", {}).values() if isinstance(v, list)), parsed
    assert validate_structure(parsed, rtype) == []


@pytest.mark.parametrize(
    ("rtype", "case_name", "data", "expected_error"),
    [(rtype, name, data, expected) for rtype in ALL_TYPES for name, data, expected in INVALID_CASES[rtype]],
    ids=lambda v: v if isinstance(v, str) else None,
)
def test_invalid_json_is_rejected(rtype: str, case_name: str, data: dict[str, Any], expected_error: str) -> None:
    errors = validate_structure(copy.deepcopy(data), rtype)
    assert errors, f"{rtype}/{case_name}: expected validation errors but got none"
    assert any(expected_error in err for err in errors), errors


@pytest.mark.parametrize("rtype", ALL_TYPES)
def test_schema_loads(rtype: str) -> None:
    assert load_schema(rtype)["type"] == "object"


# The Phase 4 template in skills/review/review/SKILL.md: label lines, not headings.
SKILL_TEMPLATE_MD = textwrap.dedent("""\
    Review Summary:
      Files Reviewed: 3 | Lines Changed: +40/-5
      Test Status: PASS
      Risk Level: MEDIUM

    BLOCKING:
      1. Token compared with == leaks timing - internal/auth/token.go:42
    SHOULD FIX:
      1. Error message drops the cause - internal/auth/login.go:52
      2. No test for the expired-token path - internal/auth/token_test.go:12
    SUGGESTIONS:
      1. Name the 3600 constant - internal/auth/token.go:62

    Verdict: BLOCK
    Rationale: The timing leak must be fixed; evidence at the cited lines.
""")


def test_skill_template_label_sections_are_counted() -> None:
    parsed = parse_markdown(SKILL_TEMPLATE_MD, "systematic")
    findings = parsed["findings"]
    assert [f["location"] for f in findings["blocking"]] == ["internal/auth/token.go:42"]
    assert [f["location"] for f in findings["should_fix"]] == [
        "internal/auth/login.go:52",
        "internal/auth/token_test.go:12",
    ]
    assert [f["location"] for f in findings["suggestions"]] == ["internal/auth/token.go:62"]
    assert parsed["verdict"] == "BLOCK"
    assert parsed["risk_level"] == "MEDIUM"
    assert validate_structure(parsed, "systematic") == []


def test_pass_over_blocking_label_findings_is_rejected() -> None:
    md = SKILL_TEMPLATE_MD.replace("Verdict: BLOCK", "Verdict: PASS")
    errors = validate_structure(parse_markdown(md, "systematic"), "systematic")
    assert any("VERDICT: PASS" in e and "blocking" in e for e in errors), errors


def test_needs_changes_over_blocking_is_rejected() -> None:
    md = SKILL_TEMPLATE_MD.replace("Verdict: BLOCK", "Verdict: NEEDS_CHANGES")
    errors = validate_structure(parse_markdown(md, "systematic"), "systematic")
    assert any("VERDICT: NEEDS_CHANGES" in e and "BLOCK" in e for e in errors), errors


def test_pass_over_should_fix_is_rejected() -> None:
    md = SKILL_TEMPLATE_MD.replace(
        "BLOCKING:\n  1. Token compared with == leaks timing - internal/auth/token.go:42\n", ""
    )
    md = md.replace("Verdict: BLOCK", "Verdict: PASS")
    errors = validate_structure(parse_markdown(md, "systematic"), "systematic")
    assert any("VERDICT: PASS" in e and "should_fix" in e for e in errors), errors
    ok = md.replace("Verdict: PASS", "Verdict: NEEDS_CHANGES")
    assert validate_structure(parse_markdown(ok, "systematic"), "systematic") == []


def test_parallel_pass_over_high_matrix_is_rejected() -> None:
    data = copy.deepcopy(VALID_PARALLEL_JSON)
    data["verdict"] = "PASS"
    errors = validate_structure(data, "parallel")
    assert any("VERDICT: PASS" in e and "high" in e for e in errors), errors


@pytest.mark.parametrize("legacy", ["APPROVE", "REQUEST-CHANGES", "REQUEST_CHANGES", "NEEDS-DISCUSSION", "FIX"])
@pytest.mark.parametrize("rtype", ["systematic", "parallel"])
def test_legacy_verdicts_are_rejected_with_the_replacement(rtype: str, legacy: str) -> None:
    data = copy.deepcopy(VALID_JSON_FIXTURES[rtype])
    data["verdict"] = legacy
    errors = validate_structure(data, rtype)
    assert any(f'"{legacy}"' in e and "use" in e and "instead" in e for e in errors), errors


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("Verdict: NEEDS_CHANGES", "NEEDS_CHANGES"),
        ("VERDICT: BLOCK", "BLOCK"),
        ("7. VERDICT: PASS", "PASS"),
        ("## 1. VERDICT: NEEDS_CHANGES", "NEEDS_CHANGES"),
        ("## 1. COMPOSITE VERDICT: BLOCK", "BLOCK"),
        ("## VERDICT: PASS", "PASS"),
        ("**NEEDS_CHANGES** - two HIGH findings", "NEEDS_CHANGES"),
        ("**Verdict**: **PASS** - nothing found", "PASS"),
    ],
)
def test_verdict_line_shapes(line: str, expected: str) -> None:
    assert parse_markdown(f"# Review\n\n{line}\n", "systematic")["verdict"] == expected


@pytest.mark.parametrize(
    ("text", "location"),
    [
        ("Cron runs at 02:00 every night", None),
        ("Server listens on localhost:8080", None),
        ("See http://localhost:8080/health", None),
        ("Bound to 127.0.0.1:8000", None),
        ("Leak in `internal/api/handler.go:42`", "internal/api/handler.go:42"),
        ("Leak in handler_test.go:15 under load", "handler_test.go:15"),
        ("Workflow .github/workflows/test.yml:7 pins nothing", ".github/workflows/test.yml:7"),
        ("Leak in /home/user/repo/scripts/x.py:12", "/home/user/repo/scripts/x.py:12"),
        ("See https://example.com/a/b.py:12", None),
        ("Target has no .PHONY - Makefile:12", "Makefile:12"),
        ("Runs as root - `Dockerfile:3`", "Dockerfile:3"),
    ],
)
def test_file_line_needs_a_path(text: str, location: str | None) -> None:
    match = _mod.FILE_LINE_RE.search(text)
    assert (match.group(1) if match else None) == location
