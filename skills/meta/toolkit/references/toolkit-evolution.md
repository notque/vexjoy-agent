# Toolkit evolution

Find weaknesses from evidence, build at most three fixes, test them against a baseline, and ship the winners by PR.

| Load | For |
|---|---|
| `references/toolkit-evolution/diagnose-scripts.md` | commands for Phases 0 and 1 |
| `references/toolkit-evolution/evolution-history.md` | shipped, shelved, and rejected proposals |
| `references/toolkit-evolution/evolve-preferred-patterns.md` | cron setup, budget, critique roles |

## Phase 0: DISCOVER (monthly)

Run it only with `--discover`, or when the last `evolution-reports/discovery-*.md` is 30 or more days old. Brief five readers with the same data and look for missing capabilities. Mine the last 30 merged PRs for repeated fixes. Save `evolution-reports/discovery-{YYYY-MM-DD}.md`.

## Phase 1: DIAGNOSE

Run the diagnose commands. Tag each finding with its source: `[DISCOVER]`, `[PR-HISTORY]`, `[USAGE]`, `[GOVERNANCE]`, `[SPRAWL]`. Read `route-health` before any rate: a rate built on neutral outcomes describes the scorer.

Drop a dream insight when it names a missing file, or claims recent activity that `git log` does not show in the last 7 days. Check every item against the history: do not re-propose a rejected idea unless its reopen condition is met.

Gate: at least three opportunities with evidence. Widen the window before you accept fewer. Never fill the list with guesses.

## Phase 2: PROPOSE

Name the file and the change ("add check Q to phase 3 of skill V"). Check `skills/INDEX.json` for duplicates. Rank by impact (3, 2, 1) divided by effort (1 = one file, 2 = two to five files, 3 = new skill). Take the top five.

## Phase 3: CRITIQUE

Run the `assessment` skill's Multi-Persona Critique mode. Average STRONG=3, MODERATE=2, WEAK=1. At 2.5 or more a proposal goes on; below 1.5 it is shelved. If none is STRONG, record the titles and top score in the history, then stop.

## Phase 4: BUILD

Build one to three STRONG proposals, each on `feat/evolve-{slug}`. Do not add MODERATE ones to fill the count. If two touch the same files, build one.

## Phase 5: VALIDATE

Test each on three to five realistic prompts, with and without the change. A win needs improvement on 60% of cases, no dimension down by more than 1 point of 5, and no new failure. If the cases do not separate the arms, write better ones or shelve the proposal.

## Phase 6: EVOLVE

1. Open a PR for each winner with the critique score and test table. Follow `pr-workflow` for review, the merge gate, and branch cleanup.
2. Append the cycle to `references/toolkit-evolution/evolution-history.md`: proposals, built, winners, losses, and why each loser failed.
3. Write `evolution-reports/evolution-report-{YYYY-MM-DD}.md` (gitignored).
