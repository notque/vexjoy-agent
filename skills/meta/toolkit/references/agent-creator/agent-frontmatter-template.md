# Overlay agent frontmatter

For private overlay agents only. They live in `private-agents/`.

```yaml
---
name: my-agent-name            # lowercase and hyphens; matches its references directory
description: "Intent and object: two or three terms users say. Not for X (use Y)."
color: blue                    # optional
# model: opus                  # omit to inherit; opus, fable, or inherit
tools: Read, Glob, Grep        # optional; the only list Claude Code enforces
allowed-tools:                 # documents intent; restricts nothing
  - Read
  - Glob
  - Grep
routing:
  triggers:                    # three to six phrases users would say
    - specific phrase
  pairs_with:                  # optional; each must exist on disk
    - review
  complexity: Medium           # label only: Medium, Medium-Complex, Complex, Comprehensive
  category: engineering
---
```

- **Description:** at most 300 bytes and no `<example>` block (`scripts/validate-skill-frontmatter.py`). Claude Code loads every agent description into each session.
- **Model:** `haiku` needs a `tools:` list without Edit, Write, MultiEdit, NotebookEdit, Bash, Agent, or Task. `scripts/validate_component_models.py` rejects `sonnet`.
- **Hooks in frontmatter:** see `references/toolkit-governance/hook-standardization.md` for the shape. A wrong shape can stop the whole agent file from loading.

After you write it, follow the index and validate steps in `references/agent-creator.md`.
