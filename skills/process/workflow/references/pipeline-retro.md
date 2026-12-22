---
description: "Trace pipeline test failures to generator root causes."
user-invocable: false
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
  - Agent
routing:
  triggers:
    - pipeline retro
    - trace failures
    - generator improvement
    - three-layer fix
    - fix generator
  pairs_with:
    - workflow
  complexity: Medium
  category: meta
---

# Pipeline Retro

Trace test-runner failures to the generator, fix the generator, and prove the fix.

| Layer | What | Action |
|---|---|---|
| 1 | The generated skill | Skip: the fix dies with that skill |
| 2 | Rules, templates, chain logic, step menu | Fix here |
| 3 | Regenerate and test again | Prove it |

Work in `/tmp/pipeline-retro-{domain}/`.

### Phase 1: INGEST

Read the test-runner report, the Pipeline Spec, and the failing run's artifacts. If nothing failed, report that and stop.

### Phase 2: TRACE

Check the five links in order. The first one that produced a wrong output is the root cause.

| Link | Classification | Generator file (under `skills/process/workflow/references/`) |
|---|---|---|
| Domain research | `research-miss` | `domain-research.md` |
| Chain composition | `chain-error` | `chain-composer/references/canonical-chains.md` |
| Skill template | `template-bug` | `pipeline-scaffolder/references/generated-skill-template.md` and its templates |
| Architecture rules | `missing-rule` | `pipeline-scaffolder/references/architecture-rules.md` |
| Step menu | `missing-step` | `pipeline-scaffolder/references/step-menu.md` |
| None | `test-target-issue` | The test target; leave the generator unchanged |

### Phase 3: PROPOSE

For each root cause, write a diff and the failure trace that justifies it to `proposed-fixes.md`. A new architecture rule must cite the failure that proved it necessary. Classify each fix:

| Complexity | Examples | Action |
|---|---|---|
| Trivial | Template typo, missing rule with clear evidence | Apply |
| Moderate | New chain variant, template mapping | Apply and flag for review |
| Complex | New step type, restructured chain logic | Ask first |

A step-menu change is always complex: it changes the type system of every pipeline.

### Phase 4: REGENERATE

Save the original generator files. Apply the fixes, then re-run composition (with `validate-chain`), scaffolding, and the test runner for the affected subdomains only. Compare before and after for each skill. Keep a fix that improves results with no regression. Otherwise restore the originals and list the failure as open.

### Phase 5: REPORT

Write `content.md` and a manifest with schema `learning-record` and these metrics: `failures_analyzed`, `root_causes` (count per classification), `fixes_applied`, `fixes_reverted`, `fixes_pending_review`, `regeneration_improved`, `regeneration_same`, `regeneration_worse`, `rules_added`.
