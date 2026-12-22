# PR Mining

Extract review comments from merged PRs into JSON, then turn repeated comments
into coding rules.

## Setup

`miner.py` needs PyGithub and a token with `repo` scope in `GITHUB_TOKEN` or
`~/.github-token`. Check both without showing the token:

```bash
python3 ~/.claude/skills/pr-workflow/scripts/validate.py
python3 ~/.claude/skills/pr-workflow/scripts/miner.py --check-auth
```

Never print a token or part of one, and never put one on a command line. If it is
missing or rejected, ask the user to set it.

Before using `--reviewer`, confirm the username with
`gh pr list --repo ORG/REPO --state merged --search 'reviewed-by:USER' --limit 5`.
A wrong name spends the API quota and returns 0 interactions.

## Mine

```bash
python3 ~/.claude/skills/pr-workflow/scripts/miner.py ORG/REPO-A,ORG/REPO-B OUT.json --limit 50 --summary
```

| Flag | Effect |
|---|---|
| `--limit N` | PRs per repo (default 50) |
| `--since YYYY-MM-DD` | Only PRs updated since that date. There is no end-date flag |
| `--reviewer USER` | One reviewer's comments |
| `--all-comments` | Keep every comment. By default only comments with words such as "should", "must", or "avoid" are kept |
| `--summary` | Print statistics after mining |

- Start with `--limit 10` on one repo, then widen.
- Mine repos one at a time. Parallel jobs share the 5,000 requests per hour, fail
  halfway, and hide which job used the quota. Check it with
  `gh api rate_limit --jq .resources.core`.
- Always add `--all-comments` for senior reviewers. They ask questions and make
  suggestions, so the default filter returns 0 to 2 interactions.
- Run long jobs in the background. Write output outside the repo, named
  `{reviewer}_{repos}_{date}.json` or `{repos}_all_{date}.json`.

## Output

- `metadata`: `repos`, `mined_at`, `pr_count`, `comment_count`,
  `interaction_count`, `api_calls`.
- `interactions[]`: `source`, `pr_number`, `pr_title`, `pr_url`, `author`,
  `reviewer`, `file`, `line`, `comment_text`, `diff_hunk`, `code_before`,
  `code_after`, `resolution`, `comment_url`, `created_at`, `pr_merged_at`.
- `resolution` is a guess: `likely_changed` when the PR merged, else `unresolved`.
  It does not prove the code changed. Deleted accounts appear as `ghost`.

If `interaction_count` is 0, stop. Check the username, try `--all-comments`, widen
`--since`, and confirm the repo gets review comments and not just approvals. Below
20, widen the scope before drawing rules.

## Write rules

Group comments by topic, count how often each point recurs, and grade it:

| Confidence | Evidence | Use |
|---|---|---|
| HIGH | 5 or more occurrences | Standard practice |
| MEDIUM | 2 to 4 | Include, with its context |
| LOW | 1 | List under "Additional observations" |

Put the largest topics first and HIGH before LOW within each. Give each rule a
good and a bad example from the mined code and cite the PR number. Check that the
current code still follows a rule before you present it.

Report the PRs and interactions counted, both file paths, and the top HIGH rules.
