---
description: "5-phase skill creation pipeline with quality gates."
user-invocable: false
allowed-tools:
  - Read
  - Bash
  - Glob
  - Grep
  - Agent
  - Edit
  - Write
routing:
  force_route: true
  triggers:
    - create skill pipeline
    - new skill formal
    - skill with gates
    - "create skill formally"
    - "new skill with gates"
    - "skill creation pipeline"
    - "formal skill creation"
  pairs_with:
    - toolkit
  complexity: Medium
  category: meta
---

# Skill Creation Pipeline

The formal path for a new skill: `toolkit`'s Skill Creator mode with gates around it.

### Phase 1: DISCOVER

Finish this before you write any file.

1. Search `skills/INDEX.json` and `skills/*/*/references/` for the domain's keywords.
2. **Umbrella check.** If a skill already covers the domain, add a reference file to it and a row to its Reference Loading Table. Do not create a skill. Go to Phase 4 with that skill.
3. **Overlap gate.** If an existing skill covers 70% or more, recommend extending it and wait for the user's decision.
4. If `.adr-session.json` exists, read the related parts: `python3 ~/.claude/scripts/adr-query.py list`, then `adr-query.py context --adr <path> --role skill-creator`.
5. Reuse the name prefix of related skills. The directory name must equal the frontmatter `name`.

### Phase 2: DESIGN

Write a short brief to the scratch directory: purpose, triggers, phases with gates, reference files, scripts, and what this skill knows that a current model does not. If the last item is empty, stop: the skill is not needed.

Use the smallest form that works. One linear task needs 1-3 phases. Add fan-out only for independent work. If two sizes fit, ask.

### Phase 3: SCAFFOLD

Write `skills/{category}/{name}/SKILL.md` from `skills/meta/toolkit/references/skill-creator/skill-template.md`. State each constraint in the phase it applies to. Move depth into `references/`.

### Phase 4: VALIDATE

1. Run `python3 scripts/validate-skill-frontmatter.py skills/{category}/{name}/SKILL.md`.
2. Run `toolkit`'s Agent Evaluation mode on the file. The score must be 75 or more; self-assessment does not count. Below 75, return to Phase 3 with the weak sections named, at most 3 times. Then show the user the breakdown.
3. Run `joy-check` in instruction mode. It is advisory.

### Phase 5: INTEGRATE

`skills/INDEX.json` is generated and untracked: never edit it by hand.

```bash
python3 scripts/generate-skill-index.py
python3 -c "import json; print(json.load(open('skills/INDEX.json'))['skills']['skill-name'])"
```

If the entry is missing, the frontmatter is malformed or the file is outside `skills/{category}/{name}/`. For a user-invocable skill with new trigger phrases, run `toolkit`'s Routing Tables mode and report any change to routing.
