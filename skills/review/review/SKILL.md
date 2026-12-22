---
name: review
description: "Code review with findings: single-file, multi-reviewer, persona critiques, full-repo audit, and PR diff review."
user-invocable: true
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
  - Task
  - Agent
routing:
  not_for: "security scanning (use security), linting (use code-quality), git push/commit/PR (use pr-workflow)"
  triggers:
    - "review code"
    - "code review"
    - "code review methodology"
    - "structured review"
    - "code audit"
    - "review methodology"
    - "comprehensive review"
    - "parallel review"
    - "3-reviewer review"
    - "multi-reviewer"
    - "concurrent review"
    - "full repo review"
    - "review entire repo"
    - "codebase health check"
    - "review all files"
    - "full codebase review"
    - "audit the codebase"
    - "codebase audit"
    - "review whole repo"
    - "sweep all source files"
    - "repo health"
    - "review this PR"
    - "review my PR"
    - "review my changes"
    - "PR review"
    - "should we merge this"
    - "is this PR worth merging"
    - "merge or close"
    - "pr-review"
    - "diff review"
    - "review code quality"
    - "code conventions"
    - "naming review"
    - "dead code review"
    - "performance review"
    - "type design review"
    - "test coverage review"
    - "config safety review"
    - "adr compliance"
    - "adr review"
    - "adr check"
    - "scope creep"
    - "business logic"
    - "domain review"
    - "edge cases"
    - "state machine"
    - "type export"
    - "anti-over-engineering"
    - "pragmatic builder"
    - "production gaps"
    - "operational readiness"
    - "newcomer perspective"
    - "fresh eyes review"
    - "production readiness"
    - "senior review"
    - "skeptical review"
    - "technical accuracy"
    - "spec compliance"
    - "pedantic review"
    - "challenge the premise"
    - "multi-persona critique"
    - "user advocate"
    - "usability review"
    - "is this worth the complexity"
    - "meta-process review"
    - "architecture health"
    - "single point of failure"
    - "complexity audit"
    - "authority concentration"
    - "reversibility check"
    - "system review"
    - "concurrency review"
    - "error handling review"
    - "observability review"
    - "API contract review"
    - "migration safety review"
    - "dependency audit"
    - "API doc accuracy review"
    - "architecture decision"
    - "decision record"
    - "documentation review"
    - "user impact"
    - "user perspective"
    - "user experience"
    - "system design review"
    - "indispensable component"
    - "review eval"
    - "eval the reviewer"
    - "measure review quality"
    - "code review eval"
  category: code-review
  pairs_with:
    - security
    - testing
    - workflow
---

# Review

Trace one representative journey across the changed boundary. Flag any gap between passing checks and what a user would see. State what you could not exercise.

| Request | Mode |
|---|---|
| Review a file, diff, or PR | Systematic (default) |
| "parallel review", "multi-reviewer", "3-reviewer" | Parallel |
| "full repo review", "codebase audit", "repo health", review ALL files | Full-repo |

## References

| When | Load |
|---|---|
| Reviewing Go code | `references/go-review-patterns.md` |
| Dispatching the Architecture reviewer | `references/architecture-smell-baseline.md` |
| Dispatching full-repo workers | `references/audit-playbook.md` |
| Before you report findings | `references/disprove-pass.md` |
| Measuring the reviewer on past PRs, tuning `REVIEW.md`, "review eval" | `references/review-eval.md` |
| One code, domain, or perspective lens: naming, dead code, tests, types, business logic, ADR compliance, newcomer, contrarian, user advocate | `references/reviewer-code.md` |
| One system lens: security, concurrency, silent failures, observability, API contracts, migrations, dependencies, docs | `references/reviewer-system.md` |
| Games, simulations, or interactive visual craft | `../../shared-patterns/make-the-movie.md` |

## Severity Classification

Shared across all modes. Rate each finding by the impact you can show: the input or state that triggers it and what breaks. When you cannot confirm a finding, do not raise its severity to cover the doubt. Start its text with `Unverified:`, rate it by the impact the evidence supports, and say what would confirm it. For a possible security, data-loss, or outage risk, try to confirm it before you report.

| Level | Scope |
|---|---|
| BLOCKING | Security, correctness, reliability, data loss, a failing test, or a critical failure nobody would see |
| SHOULD FIX | Missing tests, pattern violations, N+1 on a hot path, or error, retry, fallback, and bug-fix paths with no telemetry |
| SUGGESTION | Optional or stylistic |

## Verdict Rules

| Condition | Verdict |
|---|---|
| Any BLOCKING (parallel: CRITICAL) finding | **BLOCK** |
| SHOULD FIX (parallel: HIGH) findings, no BLOCKING | **NEEDS_CHANGES** |
| Only SUGGESTION or clean | **PASS** |

These are the only verdict words, the same PASS / NEEDS_CHANGES / BLOCK the reviewer references prescribe. An open question that stops a PASS is NEEDS_CHANGES with the question stated. The validator rejects a verdict that contradicts the findings (PASS over SHOULD FIX, anything but BLOCK over BLOCKING).

### Value verdict (merge, fix, or close)

When asked whether a PR (from an agent, a contributor, or a branch) is worth
merging, add a value verdict after the findings verdict:

| Value verdict | When |
|---|---|
| **MERGE** | It adds working behavior or tests the project wants, and its cost (complexity, risk, upkeep) is lower than that value |
| **FIX** | The value is real, but findings or scope creep must be fixed first; list the exact fixes |
| **CLOSE** | It duplicates something we have, removes more than it adds, or its upkeep outweighs its value; say what to keep, if anything |

Weigh what it adds against what it removes or replaces. Check overlap with
existing code before crediting a feature as new.

Omit empty severity sections. Include review scope, evidence, and limitations. Validate output (`--type parallel` for Mode 2):

```bash
python3 ~/.claude/scripts/validate-review-output.py --type systematic /tmp/review-output.md
```

Exit 0 = valid; 1 = schema errors; 2 = unparseable; 3 = missing jsonschema.

---

## Mode 1: Systematic Review (default)

1. **Understand**: read the repo's checklist from the default branch (`git show origin/main:REVIEW.md`) and apply the rows that match the diff. Read the repository instructions, the whole diff, and the code around each change. When a signature changes, find every caller and interface implementation. Trace each parameter to its source before you call it untrusted. Gate: every changed path accounted for.
2. **Verify**: run the relevant tests and required checks. Reuse earlier results only when they cover the current code and environment. Check claims in comments and the PR description against the code. A missing tool, skipped check, or inferred result is not a pass. Gate: required checks passed, or the gap is recorded.
3. **Assess**: security, performance, compatibility, scope, and telemetry. New behavior, retries, fallbacks, error boundaries, and bug fixes need a log, counter, timing, or reason code, with secrets and personal data redacted.
4. **Verify findings (Phase 3.5)**: for each finding, check the input sequence, existing guards, and proposed fix. Drop unreachable or already handled claims and merge duplicates. Then run `references/disprove-pass.md`, which drops findings refuted by quoted code.

### Phase 4: DOCUMENT

```text
Review Summary:
  Files Reviewed: N | Lines Changed: +X/-Y
  Test Status: PASS | FAIL | SKIPPED
  Risk Level: LOW | MEDIUM | HIGH | CRITICAL

BLOCKING:
  1. Issue and consequence — path/file.ext:42
SHOULD FIX:
  1. Issue and consequence — path/file.ext:52
SUGGESTIONS:
  1. Optional improvement — path/file.ext:62

Verdict: PASS | NEEDS_CHANGES | BLOCK
Rationale: Evidence, scope, and limitations.
```

---

## Mode 2: Parallel Review

### Step 1: Scope

Identify the diff or files and record the reviewed revision.

### Step 2: Dispatch

Dispatch three reviewers together, each a fresh `general-purpose` worker so the reviews stay independent. They edit nothing. Name the skills and files to load in each prompt.

| Reviewer | Focus | Loads |
|---|---|---|
| Security | Auth, input validation, secrets, silent failures, diagnostic telemetry | `~/.claude/skills/security/references/coverage.md`; `reviewer-system.md` (security, silent-failures, observability) |
| Business Logic | Requirements, edge cases, state transitions, failure modes | `reviewer-code.md` (business-logic) |
| Architecture | Design, structure, performance, maintainability, scope | `architecture-smell-baseline.md`, verbatim in the prompt; the `programming` skill, or `frontend` for web UI |

Require `[Reviewer] file:line` with severity and consequence.

### Step 3: Aggregate and Verdict

Merge duplicates and settle severity from evidence. Run `references/disprove-pass.md` on the merged list. Output one report: severity matrix, combined findings, summary by reviewer, and a recommendation line `**BLOCK**`, `**NEEDS_CHANGES**` or `**PASS**` followed by ` - ` and the rationale.

**Gate:** Every reviewer returned, or the report names the missing coverage and claims no approval for it.

---

## Mode 3: Full-Repo Review

Reviews every source file and produces a ranked backlog, not fixes. Options: `--directory [dir]`, `--skip-precheck`, `--min-severity [level]`.

1. **Discover**: list files with `git ls-files` (add `-- <dir>` for `--directory`). Never fall back to `git diff`. Drop vendored, generated, lock, and binary files, and record what you dropped.
2. **Score**: when the repo holds `skills/**/SKILL.md` and its own `scripts/score-component.py`, run `python3 scripts/score-component.py --all-agents --all-skills --json` and keep the scores as triage. Otherwise write "no component scores" in the report.
3. **Review**: run the comprehensive review in `~/.claude/skills/workflow/references/comprehensive-review.md` with `--review-only` and the full file list, waves 0-3. Paste the rules from `references/audit-playbook.md` into each worker's prompt.
4. **Report**: write `full-repo-review-report.md`: scope and dropped files, component scores, findings by severity, patterns seen in 3 or more files, and the ranked backlog. Name any part you did not review.

---

## Error Handling

| Error | Solution |
|---|---|
| Reviewer times out or returns nothing | Report the partial findings, name the gap, retry on a smaller scope |
| Disprove pass fails or returns unparseable output | Keep all findings and note the gap in the verdict |
| Validator script missing | Report without validation and say so |
| Too many files for one session | Split by top-level directory from `git ls-files` |
