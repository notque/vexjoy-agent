# Output templates

## Findings Summary Matrix

One row per lens that ran, with a subtotal per wave:

```
| Agent                   | Wave | CRITICAL | HIGH | MEDIUM | LOW |
|-------------------------|------|----------|------|--------|-----|
| Per-Package: [pkg]      | 0    | N        | N    | N      | N   |
| [Wave 1 lens]           | 1    | N        | N    | N      | N   |
| [Wave 2 lens]           | 2    | N        | N    | N      | N   |
| **Wave 3 Summary**      | 3    | N agreed | N challenged | N downgraded | N dismissed |
| **TOTAL (post-Wave 3)** |      | **N**    | **N**| **N**  | **N**|
```

Follow it with the count of UNANIMOUS, MAJORITY, and CONTESTED findings.

## Final Report

`comprehensive-review-report.md`, in this order:

1. Date, files, packages, agents per wave, and findings total, fixed, and blocked.
2. **Verdict:** `CLEAN` (no findings), `ALL_FIXED`, or `BLOCKED_ITEMS`, with 2-3 sentences on what the findings have in common.
3. Per-package health and cross-package patterns.
4. The summary matrix and agreement counts.
5. Findings by severity. CRITICAL and HIGH show before and after code.
6. Contested findings: both arguments and the resolution.
7. Blocked items: what was tried, why it failed, and a manual approach.
8. Which waves changed the outcome: findings only later waves found, and findings Wave 3 dropped.

## Findings Directory Layout

| File | Written by | Read by |
|------|-----------|---------|
| `$REVIEW_DIR/wave0-findings.md` | Phase 1c | Phase 2a, 2b |
| `$REVIEW_DIR/library-contracts.md` | Phase 1.5 | Phase 2a |
| `$REVIEW_DIR/wave1-findings.md` | Phase 2b | Phase 3b |
| `$REVIEW_DIR/wave01-summary.md` | Phase 2b | Phase 3a |
| `$REVIEW_DIR/wave2-findings.md` | Phase 3b | Phase 3d |
| `$REVIEW_DIR/wave012-summary.md` | Phase 3b | Phase 3c |
| `$REVIEW_DIR/wave3-findings.md` | Phase 3d | Phase 4 |
| `$REVIEW_DIR/final-report.md` | Phase 3d | Phase 4, 5 |

A later phase can rebuild a missing summary from the raw wave files.
