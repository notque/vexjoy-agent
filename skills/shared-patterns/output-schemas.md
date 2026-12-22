# Reviewer output schema

`scripts/validate-review-output.py` checks review reports. This is the verdict vocabulary for every reviewer and review skill.

```markdown
## VERDICT: [PASS | NEEDS_CHANGES | BLOCK]

## Summary

## Issues Found

### CRITICAL (0)

### HIGH (N)
1. **[Issue title]** - `file:line`
   - Issue: [description]
   - Recommendation: [fix]

### MEDIUM (N)

### LOW (N)

## What Was Done Well

## Next Steps
```

| Verdict | Means |
|---|---|
| `BLOCK` | a blocking or critical finding |
| `NEEDS_CHANGES` | a high or should-fix finding, nothing blocking |
| `PASS` | optional findings only, or none |
