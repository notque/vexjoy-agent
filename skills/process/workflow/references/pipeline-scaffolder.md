---
description: "Scaffold pipeline components from a Pipeline Spec JSON."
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
    - scaffold pipeline
    - create pipeline components
    - generate pipeline from spec
  pairs_with:
    - chain-composer
    - pipeline-test-runner
  complexity: Medium
  category: meta
---

# Pipeline Scaffolder

Build every component in a Pipeline Spec JSON from `chain-composer`. Accept no other input: with no spec, run `chain-composer.md` first. Return an invalid spec to it; do not repair one here.

References, under `pipeline-scaffolder/references/`:

- `pipeline-spec-format.md`: the input contract
- `generated-skill-template.md`: skill assembly
- `architecture-rules.md`: rules for every component
- `step-menu.md`: valid steps and types

### Phase 1: LOAD

Validate the spec against `pipeline-spec-format.md`:

- Exactly one of `reuse_agent` and `new_agent` is set. `reuse_agent` is `general-purpose`, or a private overlay agent in `agents/INDEX.local.json`.
- `operator_profile` is valid, `domain` is kebab-case, and `subdomains` is not empty.
- Each chain starts with ADR, ends with a `pipeline-summary` step, and has compatible types.
- `skill_name` matches `^[a-z][a-z0-9]*(-[a-z][a-z0-9]*)+$`, and `pairs_with_agent` equals the worker type.
- Each `params.script` is in `scripts_needed`. Each `params.rules` and `params.template` is in `references_needed` or `shared_references`.
- `domain_reference`, if set, exists under `skills/`.

Then verify the ADR:

```bash
python3 ~/.claude/scripts/adr-query.py verify --adr {spec.adr_path} --hash {spec.adr_hash}
```

A mismatch means that the ADR changed after composition: stop and compose again. Report the planned component counts.

### Phase 2: BIND OR WRITE THE DOMAIN REFERENCE

If `domain_reference` is set, bind it. Otherwise write the one listed in `shared_references`, within the size limit (`python3 scripts/validate-references.py --check-size`). Write only what a current model does not know: local contracts, thresholds, and failures.

If the user asked for a private overlay agent, write `private-agents/{new_agent.name}.md`, list every subdomain skill in its `pairs_with`, and index it with `python3 scripts/generate-agent-index.py --include-private`. It never ships in the repo.

### Phase 3: SCAFFOLD SKILLS

Dispatch parallel workers, at most 10: one per subdomain for chains of 5 or more steps, or 2-3 subdomains per worker for shorter chains. Each worker gets the spec, the template, and the architecture rules.

For each subdomain:

1. Assemble the skill:

   ```bash
   python3 skills/process/workflow/references/pipeline-scaffolder/scripts/assemble-skill.py \
     --name {skill_name} --domain {domain} --subdomain {name} --task-type {task_type} \
     --pairs-with {skill that holds the domain reference} --profile {operator_profile}
   ```

2. Turn each chain step into a phase with the template for its family. Phase 0 is ADR. Research phases run in parallel (rule 12). Include a step with a `profile_gate` only if the operator profile meets it.
3. Save it at `skills/{category}/{skill_name}/SKILL.md`. Reuse an existing name prefix if related skills have one.
4. Add a Reference Loading Table row for the domain reference; the template has no placeholder for it.
5. Write the files in `references_needed` and `scripts_needed`. Scripts use `argparse`, print JSON, exit 0 or 1, and make no LLM calls.

**Gate:** no `{{` markers remain, every phase has a gate, every named file exists, and every script parses.

### Phase 4: INTEGRATE

1. Put `routing_triggers` in each skill's frontmatter and run `python3 scripts/generate-skill-index.py`.
2. Run `python3 scripts/validate-skill-frontmatter.py <path>` on each skill.
3. Write `commands/{domain}-pipeline.md` if users need a command.
4. Check that every skill is in `skills/INDEX.json`, every script is used by a chain, and no component is unreferenced.

### Phase 5: REPORT

Write `content.md` (inventory, per-subdomain chain and triggers, the bind-or-write decision, example requests) and a `pipeline-summary` manifest that lists the components and the checks passed.
