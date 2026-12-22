# Repository architecture

The repo ships no specialist agents: the dispatch worker is the built-in `general-purpose` agent and the skill carries the domain.
Private overlay agents (`agents/INDEX.local.json`) still install and validate when named.

| Component | Location |
|-----------|----------|
| Skill | `skills/<group>/<skill>/SKILL.md` |
| Pipeline: a skill with numbered phases and gates | `skills/process/workflow/references/*.md` |
| Hook | `hooks/*.py` |
| Script | `scripts/*.py`, `scripts/*.sh` |

## Key Frontmatter Fields

```yaml
---
name: skill-name         # must match the directory name
description: Brief purpose description
user-invocable: false    # hide from the slash menu
context: fork            # run in an isolated sub-agent context
model: opus              # optional; omit to inherit. opus | fable | inherit; haiku only with a read-only `tools:` list; never sonnet
allowed-tools:           # YAML list format
  - Read
  - Bash
routing:                 # read by scripts/generate-skill-index.py
  triggers: [keyword1, keyword2]
  pairs_with: [skill1, skill2]  # skills or pipelines only
  not_for: "what a neighbour skill handles (use that-skill)"
  complexity: Simple | Medium | Complex
  category: domain | devops | meta
---
```

## Skill reference files

- Domain knowledge goes in the skill that covers the domain, under `references/`. Do not create a repo agent.
- `SKILL.md` must hold a table that maps task keywords to reference files. `build-dispatch.py` tells every worker to use it.
- A retired agent's body lives at `<skill>/references/<slug>.md` and its references at `<skill>/references/<slug>/`.
- A reference file has at most 500 lines. State what to do, then what it replaces ("Use" / "Instead of").
- Write only what a current model does not know: our scripts, flags, contracts, limits, measured failures.

### Validation

`scripts/validate-references.py` takes one flag per check:

| Flag | Checks |
|---|---|
| `--check-skill-paths` | Every reference path a skill names exists |
| `--check-size` | 500-line limit, against the dated debt register; empty `references/` directories |
| `--check-skill-calls` | Skill-tool call contract |
| `--check-placeholders` | Leftover placeholders |
| `--check-do-framing` | Unpaired anti-patterns |
| `--report-skill-orphans` | Reference files no skill names |

`--all` and `--agent` cover private overlay agents only. Run `python3 -m pytest scripts/tests/test_reference_loading.py` after you
change a loading table, and `scripts/generate-skill-index.py` after you change frontmatter.
