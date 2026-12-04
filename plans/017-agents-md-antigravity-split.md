# Plan 017: AGENTS.md carries no Antigravity-only rules; agy loads them from its own reference

> **Executor instructions**: follow this plan step by step. Run every
> verification command and confirm the expected result before the next step.
> If a STOP condition occurs, stop and report. Do not improvise. Do not run
> any step marked OWNER-GATED. A reviewer dispatched you and maintains
> `plans/README.md`; do not edit it.
>
> **Drift check (run first)**: `git diff --stat 4dd6e55c..HEAD -- AGENTS.md CLAUDE.md skills/meta/do/references/antigravity-execution.md`
> If an in-scope file changed, compare the "Current state" excerpts with the
> live code. A mismatch is a STOP condition.

## Status

- **Priority**: P2
- **Effort**: S
- **Risk**: LOW (text move; Antigravity must still be told to read its rules)
- **Depends on**: none
- **Category**: perf
- **Kind**: fix
- **Planned at**: commit `4dd6e55c`, 2026-12-04

## Why this matters

`CLAUDE.md` (159 B) imports `AGENTS.md` (13,466 B), so every Claude Code
session and every subagent loads all of `AGENTS.md`. About 5 KB of it applies
only to Antigravity CLI (`agy`) / Google AI. The owner, verbatim: "I do agree
about shrinking AGENTS.md moving the agy sections to only what it loads." The
owner also stated `CLAUDE.md` "is supposed to be replaced entirely, and
completly with AGENTS.md": keep `CLAUDE.md` as the import stub.

## Current state

- `AGENTS.md:62-125`: `### Antigravity CLI (\`agy\`) and Google AI (Argon) invariants`
  with sub-sections `#### Turn-1 routing invariant` (lines 71-85),
  `#### Anti-rationalization gates` (87-99, a table), and
  `#### Execution primitives` (101-125), followed by `---` at line 126.
- `AGENTS.md:35-60` (`## Runtime dispatch`, `### Main thread vs. worker
  dispatch (all runtimes)`): applies to every runtime. Keep.
- The anti-rationalization table mixes agy-only rows with two general rows
  that bind every runtime:
  `"Code looks correct, skip tests" | **BLOCKED.** Run the test suite and inspect exit codes.`
  `"Trivial change, no verification needed" | **BLOCKED.** Provide concrete execution proof.`
  and rows about dispatching Medium/Complex work and never collapsing a
  multi-subagent plan, which also restate rules that bind Claude Code.
- `skills/meta/do/references/antigravity-execution.md` (240 lines): the
  existing agy reference; §8 "Gemini Turn-1 Routing Invariants & Hook
  Enforcement" (line 215) and §3-§5 overlap the moved text.
- Antigravity and Codex read `AGENTS.md` natively (`AGENTS.md:3-5`). There is
  no `GEMINI.md`. So `AGENTS.md` must keep a short pointer telling agy what to
  read.
- Docs style: Dense-Complete plus Google developer docs style
  (`skills/shared-patterns/dense-complete-writing.md`,
  `skills/shared-patterns/google-devdocs-style.md`). Sentence-case headings.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Find references | `grep -rn "Turn-1 routing invariant\|turn-1-routing-invariant\|Anti-rationalization gates\|anti-rationalization-gates\|Execution primitives\|execution-primitives" --include=*.md --include=*.py --include=*.json . \| grep -v "^./venv"` | list to update |
| Doc checks | `python3 scripts/validate-doc-links.py && python3 scripts/validate-doc-counts.py && python3 scripts/validate-doc-commands.py && python3 scripts/validate-references.py --check-size && python3 scripts/validate-references.py --check-do-framing && python3 scripts/validate-references.py --check-placeholders && python3 scripts/validate-references.py --check-skill-calls && python3 scripts/validate-do-references.py && python3 scripts/docs-catalog.py --check` | all exit 0 |
| Positive-instruction check | `python3 scripts/validate_positive_instruction_docs.py --fleet` | exit 0 |
| Tests | `python3 -m pytest -q -n 4 -m "not performance"` | all pass |
| Lint | `ruff check . --config pyproject.toml && ruff format --check . --config pyproject.toml` | exit 0 |

## Scope

**In scope:** `AGENTS.md`, `skills/meta/do/references/antigravity-execution.md`,
and any doc, test, or script that the "Find references" grep shows depends on
the moved headings or text.

**Out of scope:** `CLAUDE.md` (stays the 159 B stub), `/home/feedgen/CLAUDE.md`,
`~/.claude/CLAUDE.md`, every other `AGENTS.md` section, and any skill content
beyond the agy reference.

## Git workflow

- Work on the branch you are given. One commit. Message: one lowercase
  past-tense line (e.g. `moved the antigravity-only rules out of agents.md
  into the agy reference so claude sessions stop loading them`), blank line,
  `Verified-By: tests`, then
  `Claude-Session: https://claude.ai/code/session_01Abga1tQ8oGgKQRRdGubGMc`.
- Do not push, open a PR, or merge.

## Steps

### Step 1: move the agy text

Move `AGENTS.md:62-125` into `antigravity-execution.md`, merging with §8 and
the overlapping sections so each rule appears once there. Lose no rule: every
bullet, numbered rule, and table row from the moved block must exist in the
reference after the move (reworded only to dedupe).

**Verify**: for each moved rule, `grep -n` finds it in the reference; list the mapping in your report.

### Step 2: keep the general rules in AGENTS.md

Under `## Runtime dispatch`, after the all-runtimes section, keep a short
`### Verification and dispatch gates` list with the rules that bind every
runtime: run the tests and inspect exit codes rather than assuming code is
correct; give concrete execution proof even for trivial changes; dispatch
workers for Medium/Complex work; never collapse a planned multi-subagent plan
into one worker. Keep it to about 6 lines.

**Verify**: `grep -n "Verification and dispatch gates" AGENTS.md` → one match.

### Step 3: add the agy pointer

Replace the moved block with one short section, for example:

```markdown
### Antigravity CLI (`agy`) and Google AI

On Antigravity or Google AI, read
`skills/meta/do/references/antigravity-execution.md` before your first
response. It holds the Turn-1 routing banner rules, the anti-rationalization
gates, skill injection, and the execution primitives.
```

Also update the sentence at `AGENTS.md:37-39` if it now duplicates the pointer.

**Verify**: `wc -c AGENTS.md` → at least 4,000 bytes below 13,466.

### Step 4: fix dependents and run checks

Update every hit from "Find references" (anchors, tests that assert the text
lives in `AGENTS.md`). Then run doc checks, tests, and lint.

**Verify**: all commands in the table exit 0; `git status --short` lists only in-scope files; commit.

## Done criteria

- [ ] `AGENTS.md` at least 4,000 bytes smaller; `CLAUDE.md` unchanged
- [ ] Every moved rule present in `antigravity-execution.md` (mapping in report)
- [ ] `AGENTS.md` has the agy pointer and the general gates list
- [ ] Doc checks, full tests, lint exit 0

## STOP conditions

- A moved rule has no clear home in the reference.
- A test or validator requires the agy text to stay in `AGENTS.md` and changing it would weaken a check.
- The change needs edits to `CLAUDE.md` or any home-level `CLAUDE.md`.

## Maintenance notes

- New Antigravity-only rules go in `antigravity-execution.md`, not `AGENTS.md`.
