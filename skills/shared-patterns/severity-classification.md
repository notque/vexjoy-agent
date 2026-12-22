# Severity levels

| Level | A finding is this when | Response |
|---|---|---|
| CRITICAL | Security hole, data loss, leaked private data or secret, or the system does not start | Fix now; blocks merge |
| HIGH | Broken feature, wrong result, race, crash on a real input, or a critical failure that telemetry would not show | Fix before you call the work done |
| MEDIUM | Unhandled edge case, untested error path, docs that contradict behavior, or a new failure, retry, or fallback path with no log, counter, or reason code | Fix before merge, or track it |
| LOW | Style, naming, wording | Optional |

If you are unsure between two levels, use the higher one and say what would settle it.

## When code is extracted

When a diff moves inline code into a named function, rate its missing guards again. Inline code has one caller, so "the caller checks it" can justify LOW. A named function can gain callers that do not check.

| Before | After | Rate |
|---|---|---|
| Missing check, LOW because the caller handles it | The same check on a reusable function | MEDIUM: fix in this PR |
| "`validateX` catches it upstream" | The function can be called without `validateX` | The guard belongs inside the function |
