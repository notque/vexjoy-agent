# Wave 0: Per-Package Deep Review

One fresh `general-purpose` worker per package, at most 10 per message. Run review workers on `opus`, or on the model the user names. Never use haiku or sonnet for code review.

## Package Discovery

```bash
# Go
find . -name "*.go" -not -path "*/vendor/*" -not -path "*/.git/*" | xargs dirname | sort -u
# Python
find . -name "__init__.py" -not -path "*/venv/*" -not -path "*/.venv/*" -not -path "*/.git/*" | xargs dirname | sort -u
# TypeScript
find . \( -name "index.ts" -o -name "index.tsx" \) -not -path "*/node_modules/*" | xargs dirname | sort -u
```

## Agent Selection by Language

| Language | Skill the worker calls |
|----------|-------|
| Go, Python | `programming` |
| TypeScript | `frontend` |
| Mixed | The skill for most files in the package |

The worker loads every file that the skill's Reference Loading Table matches.

## Prompt

Tell each worker:

- Read the repo's AGENTS.md files, then every file in the package.
- Before reading, run ToolSearch for `gopls` (Go: `go_file_context`, `go_diagnostics`, `go_symbol_references`) and `context7` (library APIs), and use them if present.
- Report only what needs the whole package to see: internal API misuse between files, inconsistent error handling, duplicate or missing functions, weak cohesion, thin tests for the complexity. Waves 1 and 2 cover the rest.
- Return the package purpose, files read, health (`HEALTHY`, `MINOR_ISSUES`, `NEEDS_ATTENTION`, `CRITICAL`), and findings: severity, summary, `file:LINE`, issue, impact, fix, and why one file would not show it.

## Wave 0 Aggregate Output Format

```markdown
## Wave 0 Per-Package Findings Summary

Packages reviewed: [N] | Healthy: [N] | Minor: [N] | Needs attention: [N] | Critical: [N]

### [package/path]: [health]
- Purpose: [one sentence]
- Findings: [SEVERITY] [summary] at [file:line]

### Cross-Package Patterns
- [pattern]: [packages]

### Hotspots
1. [package]: [N findings, N critical]
```
