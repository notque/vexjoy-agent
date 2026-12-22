# Voice iteration

## Validation failures (phase 6)

Fix the top three failures, one at a time, then regenerate and rerun the checks. First decide what each failure is:

- **A real problem**, such as an AI phrase or wrong structure: fix the SKILL.md rules or add samples.
- **A false positive**: the samples share the trait. Widen the band in `profile.json`. Real writing by the author scored about 66 of 100 on an earlier validator, so perfect scores are not the goal. If the author's real writing fails a check, the check is wrong.

After 3 iterations, bring the open failures to the user.

## Authorship matching (phase 7)

1. Take 3-5 real samples that are not in the SKILL.md.
2. Generate 3-5 pieces on similar topics.
3. Mix both sets without labels, and show them to 5 readers who know the voice.
4. Ask: "Were these written by the same person?" The target is 4 of 5 saying yes.

| Failure | Fix |
|---|---|
| Ideas match but style does not | Add 20-50 samples, especially short responses |
| Too polished | Raise the fragment rate target, loosen punctuation rules |
| Phrases feel generic | Make the fingerprints more prominent, with more examples of each |
| Wrong rhythm | Compare sentence length with the `profile.json` targets |
| Right voice, wrong length | Change the default mode or tighten length limits |

## Samples beat rules

One voice went through 10 versions. V7 to V9 had correct rules and few examples, and failed matching 0 of 5. V10 added 100+ samples, organized by pattern, and passed 5 of 5. If you keep tweaking rules without gain, add samples.

## Final check

Run-ons, fragments, and typos appear at about the rate of the samples, and none are manufactured. If the output feels too rough, compare it with the samples before you change anything.
