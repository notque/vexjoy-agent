# Wave 2: Deep-Dive Agents (10 agents)

Each lens starts from the Wave 0+1 findings and goes deeper. Dispatch the selected lenses in one message, each as a fresh `general-purpose` worker. Run them on `opus`, or on the model the user names. Never use haiku or sonnet for code review.

Start each prompt with: "Call the Skill tool with `review`. Read ~/.claude/skills/review/references/<reference> and load every file its Reference Loading Table matches. Apply only the <lens> lens."

## Agent Roster

| # | Lens | Reference | Start from | Focus |
|---|------|-----------|------------|-------|
| 13 | performance | `reviewer-code.md` | Architecture: hot paths | Complexity, N+1 queries, allocation |
| 14 | concurrency | `reviewer-system.md` | Silent failures, architecture | Races, goroutine leaks, deadlocks |
| 15 | api-contract | `reviewer-system.md` | Business logic, type design | Breaking changes, status codes |
| 16 | dependency-audit | `reviewer-system.md` | Docs validator | Run `govulncheck`, `npm audit`, or `pip-audit`; licenses, deprecated packages |
| 17 | error-messages | `reviewer-system.md` | Silent failures, quality | Actionable, consistent messages |
| 18 | dead-code | `reviewer-code.md` | Quality, docs validator | Unreachable code, unused exports |
| 19 | naming-consistency | `reviewer-code.md` | Quality, language specialist | Drift across packages |
| 20 | observability | `reviewer-system.md` | Silent failures | Missing rate, error, and duration signals at failure points |
| 21 | config-safety | `reviewer-code.md` | Security, docs validator | Secrets, hardcoded values, unvalidated env vars |
| 22 | migration-safety | `reviewer-system.md` | Business logic, type design | Reversible migrations, deprecation path, rollback |

## Prompt

Give each worker what Wave 1 workers got, with `$REVIEW_DIR/wave01-summary.md` in place of the Wave 0 findings, and the same tool and output instructions (`wave-1-foundation.md`). Add:

- Start with packages marked NEEDS_ATTENTION or CRITICAL and files Wave 1 flagged.
- Do not repeat an earlier finding. Add new ones, or new depth with a cross-reference.
