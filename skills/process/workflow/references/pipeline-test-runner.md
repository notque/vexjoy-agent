---
description: "Test generated pipeline skills against real targets."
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
    - test generated pipelines
    - run pipeline tests
    - validate scaffolded skills
    - pipeline test runner
  pairs_with:
    - pipeline-scaffolder
    - pipeline-retro
    - chain-composer
  complexity: Medium
  category: meta
---

# Pipeline Test Runner

Run each generated skill on a real input and check its artifacts. `validate-chain` proves only that step types fit; this proves that the skill runs. It checks structure, not whether the content is right.

Never run against a live system.

### Phase 1: DISCOVER TARGETS

For each subdomain, take the first that exists:

1. A fixture in `tests/fixtures/{domain}/` or `tests/fixtures/{subdomain}/`.
2. A repo file of the right kind.
3. A synthetic input under 50 lines, saved in `/tmp/pipeline-test-{run-id}/targets/{subdomain}/`.

Record the target type and path.

### Phase 2: EXECUTE

Run the skills in parallel batches of 5, one `general-purpose` worker per skill, with a 5-minute timeout. Ask before you raise the timeout. Each worker writes `manifest.json` and `content.md` to `/tmp/pipeline-test-{run-id}/runs/{subdomain}/`.

If every run in the first batch fails, stop: the fault is systemic.

### Phase 3: VALIDATE OUTPUTS

```bash
python3 ~/.claude/scripts/artifact-utils.py validate-manifest /tmp/pipeline-test-{run-id}/runs/{subdomain}/manifest.json
grep -c '{{' /tmp/pipeline-test-{run-id}/runs/{subdomain}/content.md
```

Also run the domain's validation script if the spec names one. Classify each run:

| Class | Condition |
|---|---|
| TIMEOUT | Exceeded the limit |
| FAIL | Crash, manifest missing or invalid, content empty, `{{` markers left, or status `failed` or `blocked` |
| PARTIAL | Status `partial`, or domain validation warnings |
| PASS | None of the above |

### Phase 4: REPORT

Overall verdict: PASS if every run passed; FAIL if more than half are FAIL or TIMEOUT; otherwise PARTIAL.

Write `content.md` and a manifest with schema `verdict`. Its metrics hold the count per class and a `per_subdomain` list with `subdomain`, `skill_name`, `classification`, `target_type`, `execution_time_seconds`, `failure_reason`, and `chain_step_hint`. `failure_reason` is one of `manifest_invalid`, `content_empty`, `status_failed`, `timeout`, `domain_validation_failed`, `template_markers`.

`pipeline-retro.md` reads this report. Do not fix a generated skill here.
