# GitHub profile rules

Domain rules for extracting a developer's conventions from public GitHub data. The phases live in `~/.claude/skills/workflow/references/github-profile-rules.md`.

- Fetch only through `scripts/github-api-fetcher.py` (`repos`, `sample-files`, `pr-reviews`). Never clone.
- Read public data only, unless the user supplies a token for more. Check `X-RateLimit-Remaining` and back off below 10. The limit is 60 requests an hour without a token and 5,000 with one.
- Start with the most-starred, most active repos.
- Review comments the person wrote outweigh the code they wrote: a review shows what they enforce on others.
- Every rule cites a repo and a file, or a review. Drop a rule that has no code example.
- Drop advice that fits everyone ("use meaningful names"). Keep choices another developer would make differently.
- When repos conflict, report both patterns and ask which is current.

Load `references/github-profile-rules/rule-categories.md` for categories, confidence, and output format.
