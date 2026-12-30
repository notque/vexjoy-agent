---
name: empirical-research
description: "Settle a technical question with primary sources and a prototype that could prove you wrong. Use for \"does X support Y\", \"why does it do that\", or a design that rests on a belief about a tool."
---

# Empirical research

1. **Write the belief as one sentence that could be false**, and what you would see if it were.
2. **Run the smallest thing that could prove it wrong**, on the installed version. Aim at the case most likely to break it: the
   kill in the middle, the second process, the empty input. Break it on purpose once, to see that the run can fail.
3. **Find why in the primary source**: the code, `--help`, the changelog, the man page. Quote the sentence that explains the
   result, not only one that agrees with it.
4. **Answer in this order**: the answer, the result you saw with its version, why, where it stops being true, what to do now.

- Give what to do as a line the reader can paste, and run that line first against the case in the question.
- Say "ran" or "read" where a reader could take one for the other. Skip labels and tables that repeat the text.
- An exit code of 0 is not a result. Read what the run did: files changed, tests counted, lines printed.
- When the source and the run disagree, the run wins for this version. Report both.
