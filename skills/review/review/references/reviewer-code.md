# Code, domain, and perspective lenses

Pick the lenses the request names. Alternate names used by other skills are in parentheses.

| Lens | Look for |
|---|---|
| quality (code-quality) | `AGENTS.md` violations and convention drift |
| simplifier | Complexity that can go without changing behavior |
| language-specialist | Idioms and standard library for the version in `go.mod`, `pyproject.toml`, or `package.json`. Go: `go-review-patterns.md` |
| naming (naming-consistency) | Drift from the repo's own names and acronym casing |
| dead-code | Unreachable branches, unused exports, orphaned files. Prove it with a search |
| comments (comment-analyzer) | Comments that no longer match the code |
| performance | Hot paths, N+1, unbounded growth, needless allocation |
| type-design | Invalid states the types still allow, leaky encapsulation |
| test-analyzer | Untested behavior, missing negative cases, tests that check only presence or their own mocks |
| config-safety | Hardcoded values, unvalidated environment variables, secrets |
| business-logic | Requirements, edge cases, state transitions, partial failure |
| adr-compliance | Each decision in the ADR (`adr/`, `.adr-session.json`) is implemented, none is contradicted, and nothing is out of scope |
| pragmatic-builder | Production gaps: deploy, rollback, operation, on-call |
| newcomer | Assumptions and steps a new developer could not follow |
| skeptical-senior | Which risks are real, and which are only theoretical here |
| pedant | Technical accuracy and match with the spec |
| contrarian | Whether the premise is right, and which findings are false or overrated |
| user-advocate | What breaks or gets harder for existing users |
| meta-process | Whether this is the right change, whether to split it, and whether it makes one component indispensable |

## Findings

Read the repository `AGENTS.md` and the target files in full before you judge. Trace callers and data flow.

- Report at most 5 findings per lens, and only those with confidence 80 or more out of 100.
- Each finding has `file:line`, a severity (CRITICAL, HIGH, MEDIUM, or LOW), and a one-sentence fix.
- Severity follows impact, not the effort of the fix. Start an unconfirmed finding with `Unverified:` and say what would confirm it.
- Review only. With `--fix`, finish the whole review before the first edit. You run with every tool, so nothing blocks a write: hold to this yourself.

Return, in this order:

```text
1. SCOPE: files, lenses, depth
2. CRITICAL (N)
3. HIGH (N)
4. MEDIUM (N)
5. LOW (N)
6. POSITIVE: at most 3, or "None noted."
7. VERDICT: PASS / NEEDS_CHANGES / BLOCK
```

Any CRITICAL means BLOCK. Any HIGH means NEEDS_CHANGES unless you justify an exception. A PASS with no findings says what you checked, which commands you ran, and what stays uncertain. Use no other verdict words: `scripts/validate-review-output.py` rejects them.
