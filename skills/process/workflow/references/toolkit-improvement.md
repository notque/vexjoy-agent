---
description: "Multi-angle toolkit evaluation, ADR creation, and fix pipeline."
effort: high
context: fork
allowed-tools:
  - Agent
  - Read
  - Write
  - Bash
  - Glob
  - Grep
  - Edit
routing:
  triggers:
    # Direct intent
    - improve the toolkit
    - evaluate the repo
    - find ways to improve
    - make the toolkit better
    - upgrade the toolkit
    - improve yourself
    - improve this system
    # Audit / health
    - repo health check
    - toolkit audit
    - audit the system
    - toolkit system health
    - health check
    - run a health check
    - check system health
    - audit everything
    # Evaluation
    - comprehensive improvement
    - full evaluation
    - toolkit evaluation
    - repo evaluation
    - evaluate everything
    - evaluate the system
    - deep evaluation
    - thorough evaluation
    - evaluate all components
    # Find problems
    - find issues
    - find problems
    - find bugs
    - what needs fixing
    - what's broken
    - what can be better
    - how can we improve
    - show me what's wrong
    - diagnose the toolkit
    - scan for issues
    # Meta / self
    - self-improvement
    - meta improvement
    - improvement pipeline
    - continuous improvement
    - self-evaluate
    - introspect
    - self-audit
    - self-review
    # Team / wave
    - send agents to evaluate
    - multi-agent evaluation
    - 30 agent review
    - wave evaluation
    - parallel evaluation
    - swarm evaluation
    - agent swarm
    - team evaluation
    - dispatch evaluation agents
  pairs_with:
    - comprehensive-review
    - toolkit
  complexity: Complex
  category: meta
---

# Toolkit Continuous Improvement Pipeline

Evaluate the toolkit from every angle, challenge the findings, and turn the confirmed ones into ADRs and fixes. The cost is high on purpose. See `docs/PHILOSOPHY.md`, "Keep knowledge that changes decisions": every phase must justify its upkeep.

## Defaults

- **Evaluate-only is the default.** Phases 1-5 run, then stop. Run Phases 6-10 only when the user asks for implementation and approves at the Phase 5 and Phase 6 gates.
- **Run all three waves.** Shrink only for a quick or Wave-1-only request, or when `/do` passes an explicit tier below 4 (`skills/meta/do/references/workflow-dispatch.md`).
- **Never edit on the default branch.**

Native variant (`toolkit-improvement.js`) args:

| Arg | Effect |
|-----|--------|
| none | Waves 1-3 (25 evaluators), then Phases 2-5: 29 agents. Edits nothing. |
| `tier: 1` or `tier: 2` / `tier: 3` | Wave 1 (14 agents) / Waves 1 and 2 (24 agents). A value that is not a number fails the run. |
| `depth: "deep"` | Forces all three waves. |
| `implement: true` + `branch: "<work-branch>"` | Runs Phases 6-10. Pass both only after approval. It refuses `main`, `master`, and `trunk`. |
| `evaluateOnly: true` | Stops after REPORT even with `implement`. |
| `maxAgents: N` | Caps agents (default 40). The result lists what the cap dropped. |
| `modelOverride: "<model>"` | Runs every agent on that model. |

## Flags

- `--evaluate-only`: Phases 1-5, even if the request mentions implementation.
- `--resume`: continue from the first phase whose artifact is missing, in the latest `/tmp/toolkit-improvement/*/`.
- `--wave N`: run only wave N.
- `--implement-adr ADR-NNN`: go to Phase 7 for an approved ADR.

## Artifact Directory

`IMPROVE_DIR=/tmp/toolkit-improvement/$(date +%Y%m%d-%H%M%S)`. Every phase saves its output there before the next one starts, and reads its input from there.

## Flow

### Phase 1: EVALUATE

Dispatch each wave in one message, one `general-purpose` worker per dimension. The dimension arrays in `toolkit-improvement.js` (`FOUNDATION_DIMENSIONS`, `DEEPDIVE_DIMENSIONS`, `ADVERSARIAL_DIMENSIONS`) say what each one checks.

- **Wave 1 (10):** security, architecture, performance, testing, documentation, naming, dependencies, error handling, observability, type design.
- **Wave 2 (10):** dead code, ADR compliance, concurrency, migration safety, Python quality, hook reliability, script quality, pipeline coherence, skill coverage gaps, routing correctness. Workers get the Wave 1 findings and add only new ones.
- **Wave 3 (5):** contrarian, skeptical senior, user advocate, newcomer, meta-process auditor. They challenge Waves 1 and 2.

Each finding has an ID (`W1-SEC-001`), severity, file:line from a file the worker read, a description, a concrete fix, and confidence. Save `wave1-raw.md`, `wave2-raw.md`, and `wave3-raw.md`. If a worker times out, continue and name the gap.

### Phase 2: RESEARCH

One read-only worker compares current practice in agent toolkits (routing, hooks, evaluation, context management) with this repo. Save `research-raw.md`. If web search is unavailable, write that in the file and continue.

### Phase 3: SYNTHESIZE

One worker merges duplicates and keeps an agreement count, ranks by severity and then agreement, and groups findings into clusters. Each cluster is one ADR candidate. Save `evaluation_report.md`.

### Phase 4: CRITIQUE

One fresh worker challenges every finding: is the evidence concrete, is the severity right, is the fix real, is it intended behavior? It gives each finding one disposition: CONFIRM, DOWNGRADE, DISMISS (with evidence), or ELEVATE. A finding with no file reference is DISMISS. Save `critique_report.md`.

### Phase 5: REPORT

Save and show `comparison_report.md`:

| # | Finding | Original severity | Disposition | Final severity | Notes |
|---|---|---|---|---|---|

Mark a finding `[CONTESTED]` where the critique changed its rank. Add counts per disposition and the list of dismissed findings, so the user can overrule one.

**Stop.** Ask "Ready to create ADRs for the confirmed clusters?" and continue only on explicit approval.

### Phase 6: ADR

Write one ADR per cluster, in parallel, from `adr-template.md`. Each writer reads the source files first and puts both the finding and its critique in Context. Assign the numbers before you dispatch, so two writers do not take the same one. **Stop** until the user approves at least one ADR.

### Phase 7: IMPLEMENT

Create a work branch. ADRs that share a file run in sequence; the rest run in parallel. Each fresh worker reads the ADR in full, stays inside its Affected Files, tests after each change, and saves `impl-adr-NNN.md`.

| Files | Skill |
|---|---|
| Go, Python | `programming` |
| `hooks/` | `toolkit` (`hook-development.md`) |
| Skills, references, routing, docs | `toolkit` (`toolkit-governance.md`) |
| Security hardening | The skill for the file type, plus `security` |

### Phase 8: VALIDATE

```bash
python3 scripts/validate-skill-frontmatter.py
python3 scripts/validate-references.py --check-do-framing
python3 scripts/validate-references.py --check-placeholders
python3 scripts/validate-references.py --check-size
python3 scripts/validate-references.py --check-skill-calls
python3 -m pytest -q scripts/tests hooks/tests
```

If triggers or descriptions changed, try phrases that should match and phrases that should not. If a test fails, check whether it also fails on the base branch. Save `validation-results.md`.

### Phase 9: REMEDIATE

For each regression, dispatch three workers: one asks whether the change was needed, one diagnoses the failed check, and one checks that users can still find the skill. Apply the fix with the best evidence and repeat Phase 8. After 3 cycles, stop and ask the user.

### Phase 10: REPORT

Put each reusable lesson in the file a later session will read, through a reviewed edit. Save `session-summary.md`: ADRs created, approved, and implemented; validation results; branch; and artifact directory.
