# Skill template

## Frontmatter

```yaml
---
name: skill-slug-name          # must match the directory name
description: "What it does and when to use it."
user-invocable: false          # true only when users type the name
allowed-tools: [Read, Write, Bash, Grep, Glob]
# model: opus                  # omit to inherit; scripts/validate_component_models.py rejects sonnet
# context: fork                # runs in a fresh context; add `agent: general-purpose`
routing:                       # required mapping
  triggers:                    # required, non-empty
    - phrase a user would say
  not_for: "near-miss task (use other-skill)"
  pairs_with:                  # must sit under routing:
    - related-skill
  category: process            # required; reuse a value from skills/INDEX.json
  # force_route: true          # see references/skill-creator.md
---
```

`python3 scripts/validate-skill-frontmatter.py <SKILL.md>` rejects:

- `pairs_with`, `triggers`, or `category` outside `routing:`
- `force_routing` (the field is `force_route`)
- a `name` that differs from the directory
- empty `triggers` or a missing `category`

The harness loads every description into each session, so keep it to one or two lines. Name the task and its boundary. `optimize_description.py` caps a description at 1,024 characters. Quote any value that holds a colon.

Keep angle brackets and secrets out of frontmatter. Do not put "claude" or "anthropic" in a skill name.

## Layout

```
skills/<category>/<skill>/
├── SKILL.md        # exact case; phases, gates, and the reference loading table
├── SPEC.md         # optional contract for complex, security, or router-facing skills
├── scripts/        # deterministic work
├── agents/         # worker prompts that only this skill uses
├── references/     # loaded on demand
└── assets/         # templates and static files
```

Add no `README.md` or `SOURCES.md`. `SPEC.md` holds purpose, non-goals, invariants, dependencies, and success criteria. Maintainers read it; SKILL.md must not tell the model to load it.

## Reference loading table

A reference that no table names is never loaded.

```markdown
| Signal | Load These Files | Why |
|---|---|---|
| phrase that matches the task | `references/file-name.md` | what the file adds |
```

## Check the triggers

Test three prompts that should trigger, two that should not, and two near misses from neighboring skills.
