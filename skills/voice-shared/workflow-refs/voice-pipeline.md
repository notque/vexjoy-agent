---
description: "Quality gates for voice content: hook, rhythm, framing, anti-AI, and closing checks."
user-invocable: false
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
  - Task
  - Skill
routing:
  pairs_with:
    - writing
    - joy-check
  complexity: Medium
  category: content
---

# Voice pipeline gates

This is the older 13-phase pipeline, kept for voice skills that use its gates. For blog posts and articles, use the `writing` skill's Voice Writing mode, which replaced it. Where the two conflict, that mode wins: its tests found that the paragraph cap in phase 5b hurts long posts.

Files under `voice-pipeline/references/` hold the details.

| Phase | Do | Gate |
|---|---|---|
| 1 LOAD | Load the voice's `SKILL.md`, `profile.json`, `config.json`, and 1-2 samples (`voice-infrastructure.md`). If no voice is named, ask | All three files parse; otherwise stop |
| 2 GROUND | Set emotion, audience, mode, and structure (`grounding-guide.md`) | All set |
| 2.5 STATS-CHECKPOINT | Only when `research/{topic}/` exists. See below | Script exits 0 |
| 3 GENERATE | Write with the voice's rules (`generation-checklist.md`) and both shared patterns: `../shared-patterns/anti-rhetorical-pivot.md`, `../shared-patterns/wabi-sabi-authenticity.md` | Checklist met |
| 3b HOOK-GATE | Score the opening. See below | 8 or more |
| 4 VALIDATE | Run the scripts (`validation-scripts.md`). Never replace them with self-assessment | Checks pass, or 3 iterations used |
| 5 REFINE | Fix errors, then easy warnings, one at a time. Do not rewrite whole sections | Back to 4, max 3 iterations |
| 5b VARIETY-GATE | Measure rhythm. See below | Targets met |
| 6 JOY-CHECK | Score each paragraph (`joy-check-rubric.md`) | No GRIEVANCE paragraph, max 3 iterations |
| 7 ANTI-AI | Scan the 14 categories. See below | Score 5 or less, max 2 iterations |
| 7b CLOSE-GATE | Score the closing. See below | 7 or more |
| 8 OUTPUT | Show the draft with its report (`output-format.md`). Wait for approval before writing the file, unless `direct_write` is on | Report shown |
| 9 CLEANUP | Delete your temp drafts | None left |

If a piece still fails after its last iteration, output the best version with the open failures listed.

## Stats checkpoint

```bash
python3 scripts/research-stats-checkpoint.py research/{topic}/
```

Defaults: `--min-primary 3`, `--max-agent-share 0.75`. The table also lists conflicting values between artifacts; resolve them with the user. If the script fails, add primary sources or researchers. Raise a threshold only with the user's approval, and record why in the report.

## Hook gate

The opening needs a concrete number, a specific timeframe, or an unexpected detail that raises a question. Below 8, move the most surprising specific finding into the opening. Max 3 rewrites.

| Score | Opening |
|---|---|
| 9 | "A cron job runs at 2:07 AM on my server." |
| 7 | "I keep having the same conversation." (personal but vague) |
| 5 | "I noticed something about how Claude handles context." (could be any post) |

## Variety gate

- Sentences of 1-7 words: 15-45%. Of 8-20 words: 35-50%. Of 21+ words: 15-25%.
- Standard deviation of sentence length: 8.0 or more. Without this gate, articles settled into an even short-medium alternation.
- Short-form pieces: 3 sentences or fewer per paragraph.
- At least one single-sentence paragraph per 500 words.

## Anti-AI scan

Run `python3 scripts/scan-ai-patterns.py`, then read for all 14 categories:

- **Tier 1:** AI cliches, news AI tells, copula avoidance, novelty inflation.
- **Tier 2:** meta-commentary, dangling -ing clauses, puffery, generic closers, synonym cycling, false concession, emotional flatline ("This is the part I find most interesting"), reasoning chain artifacts.
- **Tier 3:** structural monotony, curly quotes.

Score 6-15: fix each violation. 16-30: fix by paragraph. Above 30: consider a rewrite. Rescan after each round, because a fix often swaps one AI phrase for another.

## Close gate

Use one of these: a practical trailing observation ("Save the work. Read the work."), a self-deprecating admission, a specific next step that names the mechanism, or a plain stop on the last technical point.

The fifth type, honest uncertainty, is overused: 8 of 10 articles in one batch ended on "But we'll see" or a variant. Rewrite closings that use "But we'll see", "Your mileage may vary", "I don't know", or "None of us do". A closing also must not summarize, call back to the opening, say "In conclusion", or end on a grand statement.
