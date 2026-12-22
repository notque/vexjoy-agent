---
description: "Automatic pipeline generation for unrouted tasks via /do."
user-invocable: false
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Agent
  - Edit
context: fork
routing:
  triggers:
    - auto-pipeline
    - ephemeral pipeline
    - no route found
    - unrouted task
  pairs_with:
    - chain-composer
    - pipeline-scaffolder
    - domain-research
    - pipeline-test-runner
  complexity: Complex
  category: meta
---

# Auto-Pipeline

The fallback for `/do` when no route matches a non-trivial request. It adapts a canonical chain, runs it with phase gates, and can turn a repeated pattern into a permanent pipeline.

### Phase 0: DEDUP CHECK

```bash
python3 ~/.claude/scripts/task-type-classifier.py --request "{user_request}" --check-catalog ~/.claude/skills/workflow/references/auto-pipeline/references/pipeline-catalog.json --json
```

If it returns `existing_pipeline` (70% coverage or more), stop and route there, even when the request looks slightly different. Only an explicit user override ("create a new pipeline, the existing one does not cover Y") passes this gate.

The catalog leaves out auto-pipeline itself. Regenerate it with `scripts/generate-pipeline-catalog.py` after adding or removing a pipeline: a stale catalog weakens this gate.

Otherwise keep `task_type`, `chain`, `steps`, and `keywords_matched`. With no match, use `analysis`.

### Phase 1: CHAIN SELECTION

Take the chain for the task type from `chain-composer/references/canonical-chains.md` and adapt it. The target is 8-12 steps, because each step adds a gate. Candidates: EXTRACT for unstructured input, COMPILE for multi-source research, GROUND for an audience, LINT for checkable syntax, CONFORM for a spec, ASSESS before execution, REFINE after validation, CHARACTERIZE and COMPARE around a state change, MONITOR after it. Then apply the operator profile:

| Profile | Gates |
|---|---|
| personal | No APPROVE or PROMPT; GUARD checks the branch only |
| work | CONFORM after GENERATE; full GUARD |
| ci | No interaction steps; add NOTIFY |
| production | SIMULATE, SNAPSHOT, and APPROVE are mandatory |

**Gate:** `python3 ~/.claude/scripts/artifact-utils.py validate-chain <file>` passes. If the adapted chain fails, use the unmodified canonical chain.

### Phase 2: CONTEXT CHECK

- In the toolkit repo (`skills/process/workflow/references/auto-pipeline.md` exists in the working directory, or the directory is `~/.claude`): go to Phase 3 on the first run.
- Elsewhere: count earlier runs with `grep -c "ephemeral {task_type}" .claude/ephemeral-runs.log`. Three or more in the same domain go to Phase 3; fewer go to Phase 4.

### Phase 3: CRYSTALLIZE

1. Collect earlier chain descriptions from the run log.
2. Dispatch 3 parallel research workers: what worked in earlier runs, similar pipelines, and domain references and scripts.
3. Compose the chain, then run `validate-chain`.
4. Write `skills/process/workflow/references/{name}.md` (frontmatter and phases), add it to `pipeline-index.json`, and regenerate the catalog and `skills/INDEX.json` (`scripts/generate-skill-index.py`).
5. Run `python3 scripts/validate-pipeline-index.py`.
6. Append a line naming the new pipeline to `.claude/ephemeral-runs.log`, so the counter does not crystallize the domain again.
7. Run the original request through the new pipeline.

If any step fails, run the request through Phase 4 and report the failure.

### Phase 4: EPHEMERAL EXECUTE

Show the banner:

```
===================================================================
 ROUTING: [EPHEMERAL PIPELINE] {task_description}
===================================================================
 Task type: {task_type}
 Chain ({N} steps): {step1} -> {step2} -> ... -> {stepN}
 Profile: {profile}
===================================================================
```

Run the steps in order. Save each output to `/tmp/ephemeral-pipeline/{step_name}.md` and check its gate before the next step.

- RESEARCH: 3-4 parallel workers, never sequential searches (architecture rule 12).
- REVIEW: 3 or more parallel reviewers with different lenses.
- REFINE: at most 3 iterations, then continue and report what is unresolved.

On completion, log the run so Phase 2 can count it:

```bash
mkdir -p .claude && printf '%s ephemeral %s for %s: %s\n' "$(date -u +%F)" "{task_type}" "{domain}" "{chain_description}" >> .claude/ephemeral-runs.log
```
