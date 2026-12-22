# Wave 3: Adversarial Agents (4 agents)

These lenses challenge the earlier findings. They do not look for new issues. Dispatch all 4 in one message, each as a fresh `general-purpose` worker that calls the `review` skill. Run them on `opus`, or on the model the user names. Never use haiku or sonnet for code review.

## Agent Roster

| # | Lens | Challenge |
|---|------|-----------|
| 23 | contrarian | Every HIGH and CRITICAL. Did lenses repeat each other's bias and not verify? Does the fix create a new problem? |
| 24 | skeptical-senior | Which risks never happen at this scale? Where is the cure worse than the disease? |
| 25 | user-advocate | Does the change, or a proposed fix, break existing users or skip a migration path? |
| 26 | meta-process | Is the approach right? Should the PR be split? Is the review arguing about style and missing structure? Will the fixes cause more churn than they are worth? |

## Prompt

Give each worker the changed files, the reason for the change, and `$REVIEW_DIR/wave012-summary.md`. Tell it to read the code and the AGENTS.md files, then return for each finding:

- **Original finding:** wave, lens, severity, summary
- **Verdict:** AGREE, CHALLENGE, DOWNGRADE (with the right severity), or DISMISS
- **Evidence:** a code reference or a specific argument; vague disagreement does not count

## Applying verdicts

| Verdict | Effect |
|---|---|
| AGREE | Confirms the finding |
| CHALLENGE | Flags it for a person to review |
| DOWNGRADE | Lower the severity if 2+ Wave 3 agents agree |
| DISMISS | Drop it only if 2+ Wave 3 agents dismiss it and no earlier lens rated it CRITICAL |

## Wave Agreement Labels

| Label | Criteria | Action |
|-------|----------|--------|
| **UNANIMOUS** | No Wave 3 agent challenges it | Fix |
| **MAJORITY** | 1-2 agents challenge it | Fix, and note the challenge |
| **CONTESTED** | 3+ agents challenge or dismiss it | Ask the user; show both arguments |

If over 90% of verdicts are AGREE, write in the report: "Wave 3 did not provide meaningful challenge; findings may benefit from human review."
