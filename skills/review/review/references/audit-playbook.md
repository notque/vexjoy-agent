# Audit playbook

For full-repo review. Workers start in fresh context, so paste the rows each one covers, plus the component scores, into its prompt.

A finding needs `file:line` and the evidence below. Without it, drop the finding.

| Category | Evidence that is easy to skip | Severity |
|---|---|---|
| Correctness | The input or boundary value that triggers it; both access points of a race; what an ignored error hides | Data loss or silent wrong answer: CRITICAL. Limited logic error, or a critical outage nobody would see: HIGH. No telemetry on an error, retry, fallback, or bug-fix path: MEDIUM |
| Security | The input source and the operation it reaches. This is a surface pass; deep work belongs to the `security` skill | Exploitable: CRITICAL. Missing defense in depth: HIGH. Hardening: MEDIUM |
| Performance | The path it sits on and the data size | Measured production impact: HIGH. Theory without load evidence: MEDIUM |
| Test coverage | A search that shows no test calls it; for a weak test, the mock and the assertion | Core logic untested: HIGH. Helper: MEDIUM. Missing edge case: LOW |
| Tech debt | All locations of a duplicate; `git log` date of an old TODO | Deprecated API with a removal date: HIGH. Risky duplication: MEDIUM |
| Dependencies | The advisory ID; the last release date; the lockfile state | Known CVE that reaches our use: CRITICAL. Abandoned: HIGH. Unpinned: MEDIUM |
| Developer experience | What happened when you followed the instruction. Includes a missing `AGENTS.md` and a `CLAUDE.md` not yet merged into it | Setup that fails: HIGH. Naming drift: MEDIUM |
| Documentation | The claim and the code that contradicts it | Misleading: HIGH. Missing on public API: MEDIUM |

## Component scores

`score-component.py` grades by `total / max_total`: A 90-100, B 75-89, C 60-74, D 40-59, F 0-39. Look at low scores first and confirm the condition it flagged with a cited line. A score alone never sets a severity.

## Who covers what

| Category | Parallel mode reviewer | Comprehensive-review lenses |
|---|---|---|
| Security, Dependencies | Security | security, dependency-audit |
| Correctness | Business Logic | business-logic, silent-failures, observability |
| Test coverage | Business Logic | test-analyzer |
| Documentation | Business Logic | comment-analyzer, docs-validator |
| Tech debt, Performance | Architecture | quality, type-design, language-specialist, performance |
| Developer experience | Architecture | newcomer, docs-validator |

Wave 2 lenses recheck the same categories in depth. Wave 3 lenses challenge weak evidence, false consensus, and low-value recommendations in all of them.
