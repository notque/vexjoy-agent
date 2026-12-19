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
    - "sapcc structural"
    - "sapcc structural review"
    - "go-bits design"
    - "go-bits usage"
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

Trace a representative journey across the changed boundary. Flag any gap between passing checks and observed usability or recovery. State what could not be exercised.

Three modes. Pick one by request shape, default to systematic.

| Request matches | Mode |
|---|---|
| Review a file, diff, or PR | Systematic (default) |
| "parallel review", "multi-reviewer", "3-reviewer" | Parallel |
| "full repo review", "codebase audit", "repo health", review ALL files | Full-repo |

## Deep References

| Signal | Load | Why |
|---|---|---|
| Reviewing Go code | `references/go-review-patterns.md` | Exports, concurrency, resources, metrics, tests |
| Dispatching Architecture reviewer in parallel mode | `references/architecture-smell-baseline.md` | 12 Fowler smells with language counter-examples and severity cap |
| Writing full-repo report | `references/report-template.md` | Report structure and field definitions |
| Dispatching full-repo wave agents | `references/audit-playbook.md` | 8-category checklists with evidence requirements |
| Disproving findings before report (Systematic Phase 3.5, Parallel Step 3) | `references/disprove-pass.md` | Refuter dispatch, drop rule, fail-open cases, model choice |
| Receiving review feedback | `references/receiving-feedback.md` | Feedback-handling patterns |
| Measuring the reviewer on past PRs, tuning `REVIEW.md`, "review eval" | `references/review-eval.md` | Agent-driven eval loop with `scripts/review_eval.py`: prepare, review, judge, score, compare |
| Code-quality review: conventions, naming, dead code, comments, performance, types, tests, config | `references/reviewer-code.md` | Code-quality reviewer method; dimension files in `references/reviewer-code/` |
| System review: security, concurrency, silent failures, errors, observability, API contracts, migrations, dependencies, docs | `references/reviewer-system.md` | System reviewer method; domain files in `references/reviewer-system/` |
| Domain review: ADR compliance, business logic, SAP CC structural, pragmatic builder | `references/reviewer-domain.md` | Domain reviewer method; files in `references/reviewer-domain/` |
| Perspective review: newcomer, skeptical senior, pedant, contrarian, user advocate, meta-process | `references/reviewer-perspectives.md` | Perspective reviewer method; files in `references/reviewer-perspectives/` |
| Reviewing any UI, game screen, form, or user flow | `../../shared-patterns/interaction-feel.md` | Coyote time, hitstop, impact frame, perceived latency, optimistic UI, graceful degradation, progressive disclosure, information scent |
| Reviewing concurrent, async, distributed, or stateful code, or any "all checks passed" claim | `../../shared-patterns/system-correctness.md` | Liveness, deadlock freedom, linearizability, vacuous truth |
| Reviewing games, simulations, or interactive UX/visual craft | `../../shared-patterns/make-the-movie.md` | Authenticity floor, micro-detail checklist, and pre-completion review questions |

## Severity Classification

Shared across all modes. Rate each finding by the impact you can show: the input or state that triggers it and what breaks. When you cannot confirm a finding, do not raise its severity to cover the doubt. Start its text with `Unverified:`, rate it by the impact the evidence supports, and say what would confirm it. For a possible security, data-loss, or outage risk, try to confirm it before you report.

| Level | Scope | Examples |
|---|---|---|
| BLOCKING | Security, correctness, reliability | Auth bypass, race condition, resource leak, logic error, test failure, invisible critical outage |
| SHOULD FIX | Material quality, patterns, tests, telemetry | Missing tests, unhelpful errors, missing diagnostic telemetry on error/fallback/retry/bug-fix paths, pattern violations, N+1 in hot paths |
| SUGGESTION | Optional, stylistic | Naming preferences, comments, micro-optimizations |

Decision: security/correctness/reliability risk or invisible critical production failure? -> BLOCKING. Violates patterns, creates maintenance burden, or leaves failure/fallback/retry/bug-fix paths unmeasured? -> SHOULD FIX. Purely stylistic? -> SUGGESTION.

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

Single-reviewer, 4-phase review of a named file, diff, or PR.

### Phase 1: UNDERSTAND

Read the repo's diff-triggered checklist from the default branch (`git show origin/main:REVIEW.md`) and apply matching rows to the diff. Read repository instructions and the complete diff. Read surrounding code to understand each changed path and its consumers. When signatures change, find all callers and interface implementations. Trace parameters to their source: query params may hold any user string; tokens may be server-issued IDs; enums have bounded values. Check validation at each caller.

**Gate:** Every changed path accounted for, callers traced where needed.

### Phase 2: VERIFY

Run relevant tests and required repository checks. Reuse prior results only when they cover current code and environment. Check material claims in comments and PR description against code and tests. Missing tools, skipped checks, and inferred outcomes are not passes.

**Gate:** Claims have supporting evidence; required checks passed or the gap is recorded.

### Phase 3: ASSESS

Assess risks: security (auth, validation, injection, secrets), telemetry and observability (verify new code paths, bug fixes, retries, fallbacks, and error boundaries emit structured logs, counters, timings, or reason codes with secrets/PII redacted; suggest concrete telemetry additions where issues would go unmeasured), performance (N+1, unbounded work, allocations on hot paths), architecture (conventions, compatibility, scope, unnecessary abstractions). For extracted helpers, recheck contract and callers.

**Gate:** Relevant risks and remaining uncertainty are explicit.

### Phase 3.5: VERIFY FINDINGS

Before reporting, check each finding's input sequence, existing guards, and proposed fix. Drop unreachable or already-handled claims. Deduplicate when combining reviews; resolve severity from evidence. Then run the disprove pass in `references/disprove-pass.md`: it drops findings refuted by quoted code and keeps the rest.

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

Three concurrent reviewers, then aggregate.

### Step 1: Scope

Identify the diff or files. Record the reviewed revision.

```bash
git diff --name-only HEAD
gh pr view --json files -q '.files[].path'
```

Select the Architecture reviewer's reference by language: Go -> `programming` skill, `golang-general.md`; Python -> `programming`, `python-general.md`; TypeScript -> `frontend`, `typescript-frontend.md`; mixed -> built-in `Explore` with no reference.

### Step 2: Dispatch

Dispatch three reviewers together, each a fresh `general-purpose` worker (Agent tool `subagent_type: "general-purpose"`) so each review stays independent. Read-only; no code edits. Start each prompt with the reviewer's Skill call and reference read line: "Read ~/.claude/skills/<skill>/references/<file> and follow it; load every file its Reference Loading Table matches."

| Reviewer | Focus | Loads |
|---|---|---|
| Security | Auth, authorization, input validation, secrets, OWASP, silent failures, diagnostic telemetry | `review`, `reviewer-system.md` (security, silent-failures, observability domains) |
| Business Logic | Requirements, edge cases, state transitions, failure modes | `review`, `reviewer-domain.md` (business-logic domain) |
| Architecture | Design, structure, performance, maintainability, scope | language reference from Step 1 |

Pass `references/architecture-smell-baseline.md` verbatim to the Architecture reviewer. Require `[Reviewer] file:line` format with severity and consequence.

### Step 3: Aggregate and Verdict

Deduplicate findings, resolve severity disagreements from evidence. Run the disprove pass in `references/disprove-pass.md` on the merged list. Apply shared verdict rules. Output a single combined report with severity matrix, combined findings, summary by reviewer, and a recommendation line `**BLOCK**`, `**NEEDS_CHANGES**` or `**PASS**` followed by ` - ` and the rationale.

**Gate:** Every reviewer returned, or missing coverage is explicitly stated without claiming approval.

---

## Mode 3: Full-Repo Review

All source files through a 4-wave comprehensive review. Produces a prioritized backlog, not auto-fixes. Use for quarterly health checks, post-refactor audits, or new codebase onboarding.

Options: `--directory [dir]` (scope to one dir), `--skip-precheck`, `--min-severity [level]`.

### Step 1: Discover and Pre-check

List every tracked file. Never fall back to git diff.

```bash
git ls-files            # add -- <dir> for --directory
```

Drop vendored, generated, lock, and binary files, and record what you dropped. Review the rest.

When the repo holds agent or skill components (`agents/*.md`, `skills/**/SKILL.md`) and its own `scripts/score-component.py`, score them. Otherwise skip this step and write "no component scores" in the report:

```bash
python3 scripts/score-component.py --all-agents --all-skills --json
```

Save scores as triage context. A score alone never determines severity.

### Step 2: Run Comprehensive Review

Call `comprehensive-review` with `--review-only` and the full file list. Run all 4 waves (0-3). Load `references/audit-playbook.md` as prompt context for wave agents.

### Step 3: Report

Merge component scores, when you have them, with LLM findings. Identify systemic patterns (3+ files). Write `full-repo-review-report.md` using `references/report-template.md`.

**Gate:** Report exists with severity sections, and component scores or the reason there are none.

---

## Error Handling

| Error | Solution |
|---|---|
| Reviewer times out or returns nothing | Report partial findings, note gap, retry on reduced scope |
| Disprove pass fails or returns unparseable output | Keep all findings, note the gap in the verdict |
| Validator script missing | Run review without validation, note gap in verdict |
| score-component.py fails | Proceed with LLM review only, note gap in report |
| Too many files for single session | Split by top-level directory from `git ls-files` |
