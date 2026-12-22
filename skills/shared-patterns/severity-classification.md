# Severity when code is extracted

When a diff moves inline code into a named function, rate its missing guards again. Inline code has one caller, so "the caller checks it" can justify LOW. A named function can gain callers that do not check.

| Before | After | Rate |
|---|---|---|
| Missing check, LOW because the caller handles it | The same check on a reusable function | MEDIUM: fix in this PR |
| "`validateX` catches it upstream" | The function can be called without `validateX` | The guard belongs inside the function |
