# Hill-climb ledger

The loop's memory. Create it in Phase 2 and append at every iteration; never
edit a past entry.

Path: `.hillclimb/<slug>/ledger.md`, for example `import-p99-500ms`. Keep
`.hillclimb/` unstaged unless the user asks for the ledger in the repo.

## Template

```markdown
# Hill climb: <slug>

| Field | Value |
|---|---|
| METRIC | p99 import latency, ms, lower is better |
| MEASURE | `<command that prints one number>` |
| TARGET | <= 500 |
| FLOOR | `<command>` exits 0 |
| FIXTURE | <path>, sha256, seed, machine |
| Variance tolerance | 18 ms (2x baseline spread) |
| Iteration budget | 8 |
| Plateau K | 3 |

## Baseline

| Samples | Median | Spread |
|---|---|---|

## Profile

[Tool, and each hot spot with its share]

## Iterations

### Iteration N: ACCEPTED | REVERTED | INCONCLUSIVE

| Field | Value |
|---|---|
| Hypothesis | [the cost, its share, the expected recovery; written before the edit] |
| Change | [files; one change] |
| Median | [value, spread; same sample count and conditions as the baseline] |
| Delta vs best | [the accept decision reads this, not delta vs baseline] |
| Floor | [command and exit code] |
| Verdict | [the number that decided it] |

## Stop

[Target hit, budget, plateau, noisy harness, or guardrail conflict. Best value,
accepted changes in order, remaining hot spots, next hypothesis]
```

Record a reverted iteration in full; it stops the next person repeating it.

## Resume protocol

Resume from the ledger, never from conversation memory:

1. Read the header table; the spec is frozen there.
2. Read the last iteration and confirm with `git status --short` that the tree
   matches its verdict: accepted changes present, reverted ones absent.
3. Run MEASURE once and compare with the recorded best. A large gap means the
   tree or fixture drifted: take a new baseline.
4. Continue at the next iteration number.
