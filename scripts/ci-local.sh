#!/usr/bin/env bash
# ci-local.sh - run the CI lint job (.github/workflows/test.yml, job "lint")
# locally, in workflow order.
#
# Usage:
#   bash scripts/ci-local.sh                        # lint job only
#   bash scripts/ci-local.sh --tests                # lint job, then the fast pytest tier
#   bash scripts/ci-local.sh --all                  # lint, hook health, routing checks, node tests, then fast pytest
#   bash scripts/ci-local.sh --allow-missing-tools  # warn instead of failing if mypy or node is absent
#
# Every step runs, even after a failure. A summary at the end lists the failures.
# Exit: 0 when every step passes, 1 when any step fails, 2 on an unknown argument.
# tests/test_ci_local_script.py fails when this list and the workflow differ.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"
PY="${PYTHON:-$(command -v python3 || command -v python)}"

usage() {
    echo "Usage:"
    echo "  bash scripts/ci-local.sh                        # lint job only"
    echo "  bash scripts/ci-local.sh --tests                # lint job, then the fast pytest tier"
    echo "  bash scripts/ci-local.sh --all                  # lint, hook health, routing checks, node tests, then fast pytest"
    echo "  bash scripts/ci-local.sh --allow-missing-tools  # warn instead of failing if mypy or node is absent"
}

RUN_TESTS=0
RUN_ALL=0
ALLOW_MISSING_TOOLS=0
while [[ $# -gt 0 ]]; do
    case "$1" in
        --tests) RUN_TESTS=1 ;;
        --all) RUN_ALL=1; RUN_TESTS=1 ;;
        --allow-missing-tools) ALLOW_MISSING_TOOLS=1 ;;
        *)
            echo "ci-local: unknown argument: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
    shift
done

# A step that fails does not stop the run; Ctrl-C does.
trap 'echo "ci-local: interrupted" >&2; exit 130' INT

COUNT=0
FAILED_COUNT=0
FAILURES=""
record_failure() {
    echo "ci-local: FAILED at step $COUNT: $1" >&2
    FAILED_COUNT=$((FAILED_COUNT + 1))
    FAILURES+="  step $COUNT: $1"$'\n'
}

step() {
    COUNT=$((COUNT + 1))
    echo "==> $1"
    if ! eval "$1"; then
        record_failure "$1"
    fi
}

# --- ruff version check ---
CI_RUFF_VERSION="$(grep -o 'ruff==[0-9.]*' .github/workflows/test.yml | head -1 | cut -d= -f3)"
LOCAL_RUFF_VERSION="$(ruff --version 2>/dev/null | awk '{print $2}' || true)"
if [[ -n "$CI_RUFF_VERSION" && -n "$LOCAL_RUFF_VERSION" && "$CI_RUFF_VERSION" != "$LOCAL_RUFF_VERSION" ]]; then
    echo "warning: local ruff $LOCAL_RUFF_VERSION differs from CI pin $CI_RUFF_VERSION" >&2
fi

# --- routing-map uncommitted check ---
if [[ -n "$(git status --porcelain -- docs/routing-map.md)" ]]; then
    echo "warning: docs/routing-map.md has uncommitted changes; the regenerate step will report them" >&2
fi

# --- lint steps, in workflow order ---
step '"$PY" scripts/generate-skill-index.py && "$PY" scripts/generate-agent-index.py'
step 'ruff check . --config pyproject.toml'
step 'ruff format --check . --config pyproject.toml'
if command -v mypy >/dev/null 2>&1; then
    step 'mypy hooks/lib scripts/vexinstall scripts/lib'
elif [[ "$ALLOW_MISSING_TOOLS" -eq 1 ]]; then
    echo "warning: mypy not installed; skipping mypy hooks/lib scripts/vexinstall scripts/lib" >&2
else
    COUNT=$((COUNT + 1))
    record_failure "mypy not installed (install mypy or pass --allow-missing-tools)"
fi
step '"$PY" scripts/validate-references.py --check-do-framing'
step '"$PY" scripts/validate-references.py --check-placeholders'
step '"$PY" scripts/validate-references.py --check-size'
step '"$PY" scripts/validate-references.py --check-skill-calls'
step '"$PY" scripts/validate_positive_instruction_docs.py --fleet'
step '"$PY" scripts/validate-doc-commands.py --check-sdir'
step '"$PY" scripts/validate-skill-frontmatter.py'
step '"$PY" scripts/validate-index-integrity.py'
step '"$PY" scripts/validate-promoted-successors.py'
step '"$PY" scripts/validate-pipeline-index.py'
step '"$PY" scripts/generate-routing-map.py --check'
step '"$PY" scripts/generate-skills-doc.py --check'
step '"$PY" scripts/validate-skill-names.py'

# No tracked INDEX.local.json
COUNT=$((COUNT + 1))
echo "==> no tracked INDEX.local.json"
if git ls-files | grep -E '(^|/)INDEX\.local\.json$'; then
    echo "tracked INDEX.local.json found (private-inclusive index must stay local)"
    record_failure "no tracked INDEX.local.json"
fi

step '"$PY" scripts/generate-routing-map.py && git diff --exit-code -- docs/routing-map.md'
step '"$PY" scripts/validate-negative-controls.py --strict'
step '"$PY" scripts/validate-merged-index.py --strict'
step '"$PY" scripts/validate-do-references.py'
step '"$PY" scripts/docs-catalog.py --check'
step '"$PY" scripts/prompt-eval.py'
step '"$PY" scripts/validate-doc-links.py'
step '"$PY" scripts/validate-doc-links.py --scope toolkit'
step '"$PY" scripts/validate-references.py --check-skill-paths'
step '"$PY" scripts/validate-references.py --report-skill-orphans'
step '"$PY" scripts/skill-eval.py gate --base origin/main'
step '"$PY" scripts/validate-entrypoints.py'
step '"$PY" scripts/check-agy-skill-budget.py'
step '"$PY" scripts/validate-doc-counts.py'
step '"$PY" scripts/validate-doc-commands.py'
step '"$PY" scripts/validate-doc-commands.py --scope toolkit'
step '"$PY" scripts/validate_component_models.py'
step '"$PY" scripts/validate-workflow-conformance.py'

run_register_hook_validate() {
    local tmp_home
    tmp_home="$(mktemp -d)"
    (
        trap 'rm -rf "$tmp_home"' EXIT
        mkdir -p "$tmp_home/.claude/hooks/lib"
        cp hooks/*.py "$tmp_home/.claude/hooks/"
        cp hooks/lib/*.py "$tmp_home/.claude/hooks/lib/" 2>/dev/null || true
        cp .claude/settings.json "$tmp_home/.claude/settings.json"
        HOME="$tmp_home" "$PY" scripts/register-hook.py validate
    )
}

# --- optional: hook health, routing checks, and node tests (--all) ---
if [[ "$RUN_ALL" -eq 1 ]]; then
    step '"$PY" scripts/hook-pyguard.py --check'
    step 'run_register_hook_validate'
    step '"$PY" scripts/validate-hook-health.py --ci'
    step '"$PY" scripts/smoke-test-hooks.py --ci --repo-root . --hooks-dir hooks'
    step '"$PY" scripts/routing-benchmark.py --verbose'
    step '"$PY" scripts/check-routing-drift.py --verbose'
    step '"$PY" scripts/router-self-audit.py'
    if command -v node >/dev/null 2>&1; then
        step 'node --test plugins/jev-auto-compact/tests/*.test.mjs scripts/jev_gateway/tests/*.test.mjs'
    elif [[ "$ALLOW_MISSING_TOOLS" -eq 1 ]]; then
        echo "warning: node not installed; skipping node tests" >&2
    else
        COUNT=$((COUNT + 1))
        record_failure "node not installed (install node or pass --allow-missing-tools)"
    fi
fi

# --- optional: fast pytest tier ---
if [[ "$RUN_TESTS" -eq 1 ]]; then
    COUNT=$((COUNT + 1))
    echo "==> pytest (fast tier)"
    if ! nice -n 10 "$PY" -m pytest --tb=short -q; then
        record_failure "pytest"
    fi
fi

if [[ "$FAILED_COUNT" -gt 0 ]]; then
    echo "ci-local: $FAILED_COUNT of $COUNT steps failed:" >&2
    printf '%s' "$FAILURES" >&2
    exit 1
fi

echo "ci-local: all $COUNT steps passed"
