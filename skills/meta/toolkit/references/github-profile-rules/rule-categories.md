# Rule categories and confidence

`scripts/rules-compiler.py` accepts these categories: `naming`, `style`, `architecture`, `testing`, `error-handling`, `documentation`, `dependencies`, `git-workflow`.

| Confidence | Evidence |
|---|---|
| high | 3 or more repos, or 2 repos plus a review signal |
| medium | 2 repos |
| low | 1 repo. Keep it, tagged unverified: it may be a project rule, not a personal one |

With fewer than three repos in total, lower every score one level and say so.

Markdown output:

```markdown
## Error handling

- Wrap errors with context: `return fmt.Errorf("fetchUser %d: %w", id, err)`
  _Observed in: user/service-a (7), user/cli-tool (4), user/api-gateway (3)_
```

JSON output:

```json
{
  "rule": "Wrap errors with context using %w",
  "category": "error-handling",
  "confidence": "high",
  "language": "go",
  "evidence": [{"repo": "user/service-a", "file": "internal/user/repo.go", "line": 42, "snippet": "..."}],
  "counter_examples": 0
}
```
