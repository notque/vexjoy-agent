---
description: "Extract coding conventions from a GitHub user's public profile."
user-invocable: false
argument-hint: "<github-username>"
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
  - WebFetch
routing:
  triggers:
    - github rules
    - profile analysis
    - coding style extraction
    - github conventions
  pairs_with:
    - domain-research
  complexity: Medium
  category: meta
---

# GitHub Profile Rules

Extract coding rules from a user's public GitHub activity. Use the API through `scripts/github-api-fetcher.py` only: never clone. Work in `/tmp/github-rules-{username}`.

The limit is 60 requests an hour without a token and 5000 with `GITHUB_TOKEN` set. Do not use `--token`: other processes can see it.

### Phase 0: ADR

Write `adr/github-profile-rules-{username}.md`: purpose, sampling plan, limits, and how the rules are checked.

### Phase 1: FETCH

```bash
python3 ~/.claude/scripts/github-api-fetcher.py repos --username {username} --max-repos 10 --output-dir /tmp/github-rules-{username}
```

Write `profile-summary.md`: top repos, languages, naming patterns. If there are no public repos, report that and stop.

### Phase 2: RESEARCH

Dispatch 4 parallel workers: naming, code structure, commit messages, documentation. Each one samples files and writes `research-{aspect}.md`:

```bash
python3 ~/.claude/scripts/github-api-fetcher.py sample-files --username {username} --repo {repo} --max-files 10 --output-dir /tmp/github-rules-{username}
```

**Gate:** at least 10 files sampled.

### Phase 3: SAMPLE

```bash
python3 ~/.claude/scripts/github-api-fetcher.py pr-reviews --username {username} --max-reviews 20 --output-dir /tmp/github-rules-{username}
```

A review comment counts double, because it states a preference. Write `review-analysis.md`, or record that there are no public reviews.

### Phase 4: COMPILE

Merge duplicates into the most specific rule and write the result to `patterns.json` as a list of rule objects. Fields, categories, and confidence levels: `github-profile-rules/references/rule-categories.md`.

```bash
python3 ~/.claude/scripts/rules-compiler.py compile --input-dir /tmp/github-rules-{username} --output /tmp/github-rules-{username}/compiled-rules.json
```

The compiler takes rules only from `patterns.json`; without it the output has 0 rules. It scores and deduplicates them, and reads `repos.json`, `files-*.json`, and `pr-reviews.json` for coverage counts. **Gate:** at least 5 rules. With fewer, mark all rules preliminary.

### Phase 5: GENERATE

Write each rule as an AGENTS.md entry and a JSON entry, in the formats in `rule-categories.md`. Each rule cites a repo or review where it was seen. Drop a rule with no evidence.

### Phase 6: VALIDATE

```bash
python3 ~/.claude/scripts/rules-compiler.py validate --input-dir /tmp/github-rules-{username} --output /tmp/github-rules-{username}/validated-rules.json
```

Resolve contradictions by scope, such as a language. Drop rules too broad to act on.

### Phase 7: OUTPUT

Write `rules/{username}/rules-output.md` and `rules/{username}/rules.json` with the same rules, ordered by confidence. Report the counts by confidence and the data coverage.
