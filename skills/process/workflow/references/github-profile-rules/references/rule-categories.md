# Rule categories

`scripts/rules-compiler.py` accepts only these `category` values:

| Value | Heading | Sources |
|---|---|---|
| `naming` | Naming Conventions | Files, repo trees |
| `style` | Code Style | Files, formatter configs |
| `architecture` | Architecture & Design | Repo trees, imports |
| `testing` | Testing | Test files, CI |
| `error-handling` | Error Handling | Files, reviews |
| `documentation` | Documentation | READMEs, comments |
| `dependencies` | Dependencies & Tooling | Manifests, CI |
| `git-workflow` | Git & Workflow | Commits, PRs |

## Confidence Scoring

| Level | Condition |
|---|---|
| high | 3+ repos, or 2+ repos and a review signal |
| medium | 2 repos |
| low | 1 repo |

A review comment weighs twice as much as authored code.

## Rule Output Format

```markdown
## [Category]: [Rule Name]

**Confidence**: [high/medium/low] (seen in N repos, M review comments)

[Actionable rule]

**Evidence**:
- Repo: {repo_name} -- {example}
- Review: {pr_url} -- "{excerpt}"
```

JSON fields: `category`, `name`, `rule`, `confidence`, `score`, `repos_observed`, `review_signals`, `examples`, `language_scope`, `contradicts`.
