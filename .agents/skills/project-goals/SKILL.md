---
name: project-goals
description: "Priority order and verification bars for this repo. Use to rank work, settle a conflict between goals, or decide whether something is done."
---

# Project goals

## Priority order

When two goals conflict, the higher one wins.

1. **What is reported as built is built.** False "done" is the worst failure here, worse than slow or unfinished.
2. **`main` works** on Linux, macOS, and Windows at every commit.
3. **Nothing leaks and nothing is destroyed**: no secrets, private names, or lost user work.
4. **It costs the user little**: tokens, waiting, questions, and text to read.
5. **More features.**

Goal 3 is also a limit: no higher goal permits a leak or lost work. Stop and report instead.

## Verification bars

| Work | Done when |
|---|---|
| Question or one-line edit | You looked at the result |
| 1-3 files | A check that failed before passes now |
| More files, or a design choice | Blind build: hidden check, two blind reviews, `verify` exits 0 |
| Landing | The full tests passed on the exact commit, after its rebase on `main` |
| Skill text | A blinded A/B eval says ship |
| Speed or memory | Interleaved runs show it, with the noise stated |

## Reporting

- Put what is not done, not tested, or assumed next to what is done.
- "The agent finished" and "the tests pass" are different facts. Say which one you saw, and on which commit.
- Partial work is reported as a list of items with a state each, never as "mostly done".
