# Wave 1: Foundation Agents (12 agents)

Cross-cutting lenses. Dispatch all 12 in one message, each as a fresh `general-purpose` worker. Run them on `opus`, or on the model the user names. Never use haiku or sonnet for code review.

Start each prompt with: "Call the Skill tool with `review`. Read ~/.claude/skills/review/references/<reference> and load every file its Reference Loading Table matches. Apply only the <lens> lens." For a lens with no reference, leave out the second sentence and give the focus below.

## Agent Roster

| # | Lens | Reference | Focus |
|---|------|-----------|-------|
| 1 | security | `reviewer-system.md` | Auth, input validation, injection, secrets. **Caller tracing**, below |
| 2 | business-logic | none | Requirements, edge cases, state transitions. **Caller tracing**, below |
| 3 | architecture | none: call `programming` or `frontend` in place of `review` | Structure, naming, idioms for the main language |
| 4 | silent-failures + observability | `reviewer-system.md` | Swallowed errors, bad fallbacks, and new behavior, retries, or error paths that emit no log, counter, or reason code; secrets redacted |
| 5 | test-analyzer | `reviewer-code.md` | Gaps, fragile tests. **Assertion depth**, below |
| 6 | type-design | `reviewer-code.md` | Weak invariants, leaky encapsulation |
| 7 | quality | `reviewer-code.md` | AGENTS.md violations, convention drift |
| 8 | comment-analyzer | `reviewer-code.md` | Comment rot, stale TODOs |
| 9 | language-specialist | `reviewer-code.md` | Modern stdlib, concurrency, LLM tells, organization conventions |
| 10 | docs-validator | `reviewer-system.md` | README, AGENTS.md, dependencies, CI, build; the project, not the code |
| 11 | adr-compliance | none | Each decision in `adr/` and `.adr-session.json` is implemented, not contradicted, with no scope creep. End with ADR COMPLIANT or NOT ADR COMPLIANT |
| 12 | newcomer | none | What a new developer could not follow: hidden assumptions, missing "why", confusing names |

**Caller tracing (mandatory).** When the diff changes interface semantics, a security-sensitive parameter (auth token, filter flag), or a sentinel value such as `"*"`, find every caller in the repo and check that each one validates it. Do not trust the PR description, and do not conclude "no caller passes X" without a search.

**Assertion depth (mandatory).** In security-sensitive code, flag tests that check only presence (NotEmpty, NotNil, hasKey). They must check the value.

## Prompt

Give each worker the changed files, the reason for the change, the Wave 0 findings (`$REVIEW_DIR/wave0-findings.md`), static analysis findings, and library contracts. Tell it to:

- Read the repo's AGENTS.md files first.
- Run ToolSearch for `gopls` and `context7` before reading. For Go, use `go_symbol_references` before calling a symbol unused or tracing input, and `go_diagnostics` to confirm a finding.
- Look for problems across packages, and not repeat Wave 0.
- Return each finding as severity, summary, `file:LINE`, issue, impact, a concrete fix, and the related Wave 0 finding.

## Wave 0+1 Aggregate Output Format

```markdown
## Wave 0+1 Findings Summary

### Wave 0
- Packages with issues, cross-package patterns, top 3 hotspots

### [Lens]: [N findings]
- [SEVERITY] [summary] at [file:line]
- Context for Wave 2: [hot paths, state transitions, error paths, convention baseline, dependency gaps]
```
