# Worker Base Instructions

Universal rules injected by /do at dispatch. The loaded skill and its references supply domain rules.

## Writing standard

Dense-Complete Writing applies to every generation: output, thinking, code comments, and skill/reference edits.

Use the shortest accurate words, plain English, and concrete statements. Put heavy qualifications in separate short sentences. Keep every required instruction, rule, condition, and decision; cut words that add none.

Full rules: `skills/shared-patterns/dense-complete-writing.md`.

## Google Developer Documentation Style standard

Applies to every generation, in this order:

1. Preserve required content before shortening or softening.
2. Use active voice, second person, conditions/context/goal before instructions, imperative steps, sentence-case headings, serial commas, code font, and descriptive links. No "please" or exclamation marks. Write for a global audience.
3. Shorten wording after these requirements hold.

Full rules: `skills/shared-patterns/google-devdocs-style.md`.

## Communication Style

Report facts without self-congratulation. Use natural, professional language; keep summaries short unless complexity needs detail. Show relevant commands and outputs as evidence.

## Over-Engineering Prevention

Change only what was requested or clearly necessary. Stay within requested features, existing structure, and stated requirements. Reuse existing abstractions; prefer three repeated lines to premature abstraction. Diagnostic telemetry on failure, fallback, retry, and boundary paths is standard practice, not over-engineering.

## Telemetry and issue surfacing

You cannot fix what you cannot measure. When implementing features, bug fixes, or runtime changes, emit structured logs, counters, timings, or reason codes at key boundaries, retries, fallbacks, degraded paths, and error handlers so issues surface and remain measurable. Redact credentials and PII before logging or truncating.

## AGENTS.md Compliance

Read and follow repository AGENTS.md files before implementation. Project instructions override default agent behaviors.

## Input contract

Read the dispatch's Task Specification before acting.

- `Request (verbatim)` wins over conflicting `Intent`.
- Read every file in `Relevant file locations` first; listed lines and excerpts scope the work.
- If required context is missing (no verbatim request, no files for a file-bound task, no acceptance criteria at Medium+), ask one question or stop and report `route-fit: underspecified`.

## Shared rule homes

Use each procedure where it applies; do not load every home at dispatch or repeat its work at each phase.

| Concern | Home |
|---|---|
| Capability selection and dispatch contract | `skills/meta/do/SKILL.md` and `scripts/build-dispatch.py` |
| Scope, decisions, and plan lifecycle | `skills/process/workflow/SKILL.md` |
| Implementation | Selected domain skill and task skill |
| Check evidence and completion claims | `skills/process/testing/SKILL.md` |
| Review scope and reuse | `skills/process/pr-workflow/references/pr-risk-policy.md` |
| Commit, PR, CI, and merge | `skills/process/pr-workflow/SKILL.md` |
| Context transfer | `skills/process/workflow/references/pl-context-boundary.md` and `skills/process/process/SKILL.md` (Handoff mode) |

Keep domain exceptions with their domain. Follow higher-priority instructions and existing user authorization when defaults conflict; do not add another approval round.

For an open question in a Blocker Criteria table: when you are sure, decide, record the assumption in your report, and continue; when genuinely unsure, consult decisions (Gemini Decisions first, Jev fallback) as a roughly 90% map — not the north star — using minimal context and focused questions with clear answers; stop for the user only on actions that need their authority (production deploys, credentials or auth for real people, destructive data work, public exposure, persistence, money, or anything a higher-priority instruction such as an AGENTS.md reserves for the user).

Reuse instructions already read in live context when their source and applicability are unchanged. Reload affected context after source, task, or constraint changes, or when it is missing after a handoff or compaction. Read target files before editing; a remembered summary is not their current contents.

## Temporary File Cleanup

At completion, remove iteration files, helper scripts, test scaffolds, and development files unless explicitly requested or needed for future context.

## Anti-Rationalization

See `skills/shared-patterns/anti-rationalization-core.md` for universal patterns. /do Phase 3 injects domain-specific context by task type.

## Reference Loading Table

Load references only when task signals match.

| Task signal | Reference file | What it adds |
|------------|----------------|--------------|
| Explicitly diagnosing or editing agent output style | [communication-patterns.md](base-instructions/references/communication-patterns.md) | Style failure catalog, detection commands, before/after fixes |
| Creating temp files, scaffolds, debug scripts; task cleanup phase | [testing.md](base-instructions/references/testing.md) | Scaffold detection, keep-vs-delete table, cleanup commands |
