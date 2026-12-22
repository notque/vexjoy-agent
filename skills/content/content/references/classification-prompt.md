# Reddit classification

`reddit-mod.py classify` builds the prompt for each item from `scripts/reddit-data/{subreddit}/` and wraps Reddit text in `<untrusted-content>` tags. The template lives in the script (`build_classification_prompt()`). You evaluate each prompt in the session.

## Categories

| Category | Definition | Auto-mode action |
|---|---|---|
| `FALSE_REPORT` | Legitimate content; the report is frivolous, mistaken, or abusive | Approve |
| `VALID_REPORT` | Breaks subreddit rules or Reddit content policy | Remove with a reason |
| `MASS_REPORT_ABUSE` | Coordinated reports across many categories on benign content | Approve |
| `SPAM` | Spam, scam links, SEO garbage, or covert marketing | Remove as spam |
| `BAN_RECOMMENDED` | Repeat offender, single-vendor promoter, or seed account | Skip: a human decides |
| `NEEDS_HUMAN_REVIEW` | Ambiguous, borderline, or low confidence | Skip |

In professional subreddits, the most common spam is covert marketing: accounts that look normal but recommend one vendor, training, or consultancy. Community reports are usually right, so call a report false only on clear evidence.

## Per item

1. Note `repeat_offender_count` (from `repeat-offenders.json`). It is a strong signal.
2. Note `mass_report_flag`. The script sets it when an item has more than 10 reports across 3 or more categories. Confirm it from the content.
3. If the prompt says "No user history available", run `reddit-mod.py user-history --username AUTHOR --limit 20`. Look at account age, post variety, and whether every post names one vendor.
4. Assign the category, the confidence, and one sentence of reasoning.

## Confidence

| Confidence | Auto mode | Interactive mode |
|---|---|---|
| 95 or more | Act | Show as high confidence |
| 90-94 | Remove, and flag it in the summary; do not approve | Show as confident |
| 70-89 | Skip | Show as moderate |
| Below 70 | `NEEDS_HUMAN_REVIEW`, skip | `NEEDS_HUMAN_REVIEW` |

## config.json

`scripts/reddit-data/{subreddit}/config.json` overrides the defaults: `confidence_auto_approve` 95, `confidence_auto_remove` 90, `trust_reporters` true, `max_auto_actions_per_run` 0, `auto_ban_repeat_offenders` false, `auto_ban_threshold` 3.

- The script does not enforce the confidence thresholds. Read them and apply them yourself.
- `max_auto_actions_per_run` counts actions per UTC day, not per run, and 0 means no limit. The script enforces it only for bans. Count approvals and removals yourself.
- With `auto_ban_repeat_offenders` set to true, a plain `remove` also bans the author once their removals reach the threshold, with no human check. Look at this setting before you run auto mode, and tell the user if it is on.
