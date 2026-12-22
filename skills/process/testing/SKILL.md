---
name: testing
description: "Testing: test-first work, test-value audits, mutation checks, polluter isolation, bounded long runs, and verification before a completion claim."
user-invocable: false
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
  - Task
  - Skill
  - Agent
agent: general-purpose
routing:
  not_for: "code review (use review), linting (use code-quality)"
  triggers:
    - "TDD"
    - "test first"
    - "red green refactor"
    - "write tests first"
    - "test-driven"
    - "tests before code"
    - "flaky test"
    - "brittle test"
    - "test smell"
    - "test quality issue"
    - "slow tests"
    - "over-mocking"
    - "test audit"
    - "audit tests"
    - "low-value tests"
    - "prune tests"
    - "test bloat"
    - "delete useless tests"
    - "run vitest"
    - "JavaScript tests"
    - "TypeScript tests"
    - "playwright"
    - "E2E test"
    - "end-to-end"
    - "browser test"
    - "verify completion"
    - "run tests"
    - "final verification"
    - "testing"
    - "E2E"
    - "vitest"
    - "test automation"
  category: testing
  pairs_with:
    - review
    - code-quality
    - workflow
---

# Testing

Project conventions override this file. Test the behavior a real caller sees, plus one failure the check must catch.

**Use real data.** Tests, simulations, and harnesses that stand in for real use run on recorded inputs, production-shaped fixtures, or real game data.
Never make up records, results, or real-world facts to fill a fixture. When no real data is available, say so and use the smallest synthetic case, labeled as synthetic.
Strip personal data and secrets from copied data.

## Pick the reference

| Task | Load |
|---|---|
| Write or change a test; audit or prune low-value tests | `references/audit-test-value.md` |
| Run a suite, build, or sim that may outlast a tool call | `references/bounded-runs.md` |
| Mutation-test `jev_limits.py` or `jev_router_common.py` | `references/mutation-testing.md` |

Every new or changed test must pass the authoring gate in `references/audit-test-value.md`.

## Test first

Write the failing test, run it, and confirm that it fails because the behavior is missing, not because of a syntax, import, or setup error.
Then write the code, and run the new test and the full suite.
Commit only when asked.

## Flaky tests

Do not skip a flaky test, add a sleep, or rerun it until it passes. Find the race, shared state, network call, or timing assumption, and fix that.
Replace `time.sleep` with explicit synchronization or a condition wait. If you cannot find the cause, delete the test and give the reason in the commit message or report.

## Tools

| Need | Command |
|---|---|
| Find the test file that leaves files behind or changes shared state | `python3 ~/.claude/scripts/find-test-polluter.py --target PATH TEST_FILES...` |
| Find hook or validator tests that miss real bugs | `python3 scripts/mutation-check.py --hook hooks/NAME.py` (`--all`, `--json`) |
| Run Vitest once, without watch mode or a download | `npx --no vitest run` |

## Verify before you claim completion

1. Read the diff for debug code, secrets, placeholders, and unintended edits.
2. Run the checks the repo requires. Confirm that more than zero tests ran and that they cover the change.
3. For an integration, check four levels: the artifact **exists**, has a **real implementation**, is **wired** into its callers, and **real data flows** through it. An unused file or a hardcoded empty result is not a working feature.
4. Reuse an earlier pass only if the files, dependencies, and environment are unchanged.
5. Report the commands, counts, and results, and name the checks you did not run. A check that could not run is not a pass.
