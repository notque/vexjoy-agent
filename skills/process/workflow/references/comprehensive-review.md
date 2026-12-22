---
description: "Four-wave code review pipeline for large or high-risk changes."
effort: high
user-invocable: false
command: /comprehensive-review
allowed-tools:
  - Agent
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
  - TaskCreate
  - TaskUpdate
  - TaskList
  - EnterWorktree
routing:
  triggers:
    - comprehensive review
    - full code review
    - review everything
    - review and fix
    - thorough review
    - multi-agent review
    - complete code review
    - 20-agent review
    - 25-agent review
    - per-package review
    - 3-wave review
    - 4-wave review
    - adversarial review
    - "full code review"
    - "review all packages"
  pairs_with:
    - review
  complexity: Complex
  category: review
---

# Comprehensive Code Review

Four waves, then fix. Wave 0 reads every package in full. Wave 1 is 12 cross-cutting lenses. Wave 2 is 10 deep dives that use the earlier findings. Wave 3 is 4 adversarial lenses that challenge the result. For a small change or a report from 3 agents, use the `review` skill's parallel mode.

Every reviewer is a fresh `general-purpose` worker. Dispatch all workers of a wave in one message. Wave rosters and prompts are in `${CLAUDE_SKILL_DIR}/references/comprehensive-review/references/`; the names below resolve there.

| Flag | Effect |
|---|---|
| `--review-only` | Stop after the report |
| `--skip-wave0` | No per-package review |
| `--wave1-only` | Wave 1 only |
| `--focus [files]` | Review the named files, not the diff |
| `--severity [critical\|high\|medium\|all]` | Report and fix at or above this level |
| `--org-conventions` | Give the organization's conventions to the language-specialist lens |

## Flow

### Phase 0.5: STATIC ANALYSIS

Run the repo's linters and type checks with auto-fix before any reviewer starts (`golangci-lint run --fix`, `ruff check --fix`, `tsc --noEmit`). With `--review-only`, run them without auto-fix. Give what remains to every Wave 1 worker as "Static analysis findings (pre-verified, not from LLM)".

### Phase 1: SCOPE

1. List the changed files: unstaged, staged, the PR (`gh pr view --json files`), or the last commit. If there are none, ask which files to review.
2. Run `python3 ~/.claude/scripts/classify-repo.py --type-only`. For a protected organization, apply `--org-conventions`.
3. Compute the tier. Set `FILES` to the count of changed files and `PKGS` to the count of their directories:

   ```bash
   python3 scripts/right-size-review.py --files "$FILES" --packages "$PKGS"
   ```

   It returns `{tier, tier_signal, waves, agent_estimate, native_agent_estimate, wave3_on_critical}`.

4. Create the findings directory. Findings must survive context compaction, so save each wave before the next one starts, and read earlier waves back from disk:

   ```bash
   REVIEW_DIR="/tmp/claude-review/$(date +%Y%m%d-%H%M%S)"
   mkdir -p "$REVIEW_DIR"
   ```

| Tier | Scope | Waves run | Agents, prose path | Agents, native path |
|------|-------|-----------|--------------------|---------------------|
| 1 | 1-5 files, 1 pkg | none here: use the `review` skill parallel mode | 3 | 4 (Wave 1; the script has no smaller run) |
| 2 | 6-20 files, 1-2 pkg | Wave 1 only | 12 | 4 |
| 3 | 21-50 files, 3-5 pkg | Wave 1 + Wave 2 subset; Wave 3 only if a CRITICAL is found | 12 + 5 = 17 (+4 on CRITICAL) | 4 + 3 = 7 (+4 on CRITICAL) |
| 4, or no tier | 50+ files, 5+ pkg | Wave 1 + Wave 2 + Wave 3 (full) | 12 + 10 + 4 = 26 | 4 + 5 + 4 = 13 |

The larger of the file tier and the package tier wins. The counts leave out Wave 0 (prose path only), the per-finding verify pass (native path only), and fix workers.

- **Escalate one tier on any CRITICAL finding:** Tier 2 adds Wave 2; Tier 3 runs all of Wave 2 and adds Wave 3.
- **No tier means every wave.** Run all four waves when `--severity` or `--focus` is set, when `tier_signal` is false, or when no tier was computed. Never treat a missing tier as Tier 1 or 2.

### Phase 1b: WAVE 0 DISPATCH

Skip with `--skip-wave0` or `--wave1-only`, or if there is no package structure (say so). Follow `wave-0-per-package.md`: one worker per package, at most 10 per batch. Over 30 packages, report the count first; for a PR, keep only packages with changed files.

### Phase 1c: WAVE 0 AGGREGATE

Save the per-package summary and cross-package patterns to `$REVIEW_DIR/wave0-findings.md`.

### Phase 1.5: LIBRARY CONTRACT VERIFICATION (Go repos)

Reviewers reason from protocol knowledge and do not read library source. List the changed code's assumptions about imported libraries: retries, error types, reconnect and lifecycle behavior. Send them to one worker that calls the `programming` skill and reads each library under `$(go env GOMODCACHE)` at the pinned version. It marks each assumption VERIFIED or UNVERIFIED with file:line evidence. Save `$REVIEW_DIR/library-contracts.md` and give it to every Wave 1 worker.

### Phase 2a: WAVE 1 DISPATCH

Follow `wave-1-foundation.md`. Give each worker the Wave 0 findings, static analysis findings, and library contracts. Put this in every Wave 1 and Wave 2 prompt:

> The only valid dispositions are FIX NOW, FIX IN FOLLOW-UP (with a tracking artifact), or NOT AN ISSUE (with evidence). "Acceptable", "valid but deferred", and "conservative" are not valid.

If a wave finds nothing, still run the next one and ask for independent analysis. If a worker times out, continue with the rest and name the gap.

### Phase 2b: WAVE 0+1 AGGREGATE

Save all outputs to `$REVIEW_DIR/wave1-findings.md` and the combined summary to `$REVIEW_DIR/wave01-summary.md`.

### Phase 3a: WAVE 2 DISPATCH

Follow `wave-2-deep-dive.md`. Tier 3 runs the 5 lenses with the most signal for this diff, or all 10 after a CRITICAL. Tier 4 and no tier run all 10.

### Phase 3b: WAVE 0+1+2 AGGREGATE

For findings at the same file:line, keep the highest severity, merge the fixes, and note who found it. Save `$REVIEW_DIR/wave2-findings.md` and `$REVIEW_DIR/wave012-summary.md`.

| Severity | Meaning |
|---|---|
| CRITICAL | Security hole, data loss, breaking change |
| HIGH | Real bug, silent failure, race |
| MEDIUM | Quality, missing test, naming drift |
| LOW | Style, small simplification, docs |

### Phase 3c: WAVE 3 DISPATCH

Runs at Tier 4 and with no tier. At Tier 3 it runs only if a CRITICAL finding exists. Follow `wave-3-adversarial.md`.

### Phase 3d: FULL AGGREGATE

1. Apply the Wave 3 verdicts and label each finding UNANIMOUS, MAJORITY, or CONTESTED (`wave-3-adversarial.md`).
2. Save `$REVIEW_DIR/wave3-findings.md` and `$REVIEW_DIR/final-report.md` (`output-templates.md`).
3. Record the yield. Write the deduplicated post-Wave 3 totals and pass them to the sizer. `routing-decision-recorder` stores the printed line; without it, `review-roi` has no data. Never `grep -c` the report: that counts lines, not findings.

   ```bash
   printf '%s %s %s\n' "$CRITICAL_TOTAL" "$HIGH_TOTAL" "$MEDIUM_TOTAL" > "$REVIEW_DIR/findings-count.txt"
   read -r C H M < "$REVIEW_DIR/findings-count.txt"
   python3 scripts/right-size-review.py --files "$FILES" --packages "$PKGS" --findings "${C}C/${H}H/${M}M"
   ```

   Append `tokens=` and `wall_clock_s=` when you know them.

4. Show the matrix and the contested findings before any fix. With `--review-only`, stop here. Otherwise ask whether to fix, skip, or decide each contested finding.

### Phase 4: FIX

Fix every finding in scope, CRITICAL first and LOW included. "Pre-existing", "needs a follow-up PR", and "test-only code" are not reasons to skip.

1. Check `git branch --show-current`. Never edit on `main`, `master`, or `trunk`: create `review-fixes/<stamp>` or use a worktree.
2. Fix, then build and test after each batch. Do simplifications, then docs, last.
3. If a fix breaks tests, revert it and try another. If that also fails, mark the finding BLOCKED. BLOCKED stays under 10% of findings.
4. When fixes conflict, security beats style and correctness beats simplification.
5. Fix a CONTESTED finding only as the user decided. For a MAJORITY finding, note the challenge in the report.
6. Commit only if the user asked for commits. Stage files by name, and use the repo's commit style.

### Phase 5: REPORT

Write `comprehensive-review-report.md` from `output-templates.md`, and give the user the `$REVIEW_DIR` path.

## Native Workflow variant

`comprehensive-review-workflow.js` runs the same waves as a native Workflow script with typed findings and a verifier per finding. Prefer it at tier 3 and above when the Workflow tool exists. This markdown flow is the fallback for every harness.

| Arg | Effect |
|-----|--------|
| none | Every wave: 13 reviewers, then one verifier per finding. Edits nothing. |
| `tier: N` | Shrinks the review. Pass it only from `right-size-review.py` with `tier_signal: true`, or when the caller names a tier. Tiers 1-2 run Wave 1; tier 3 runs Waves 1-2. A CRITICAL still adds Wave 3. A value that is not a number fails the run. |
| `implement: true` + `branch: "<work-branch>"` | Runs the fix loop. Pass both only after the user asks for fixes. It refuses `main`, `master`, and `trunk`, and never commits or pushes. Without both, the result has `fix_blocked`. |
| `reviewOnly: true` | Stops after verify even with `implement`. |
| `modelOverride: "<model>"` | Runs every agent on that model. |
