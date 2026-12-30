---
name: empirical-research
description: "Settle a technical question with primary sources and a prototype that could prove you wrong. Use for \"does X support Y\", \"why does it do that\", or a design that rests on a belief about a tool."
---

# Empirical research

1. **Write the belief as one sentence that could be false**, and what you would see if it were.
2. **Go to the primary source**: the installed version's code, its `--help`, its changelog, the kernel or API document. A blog
   post or a model's memory only tells you where to look. Note the version.
3. **Build the smallest prototype that could prove the belief wrong.** Aim at the case most likely to break it: the kill in the
   middle, the second process, the empty input, the older version. A demo of the good case proves little.
4. **Check that the prototype can fail.** Break the thing on purpose once and see it fail. A test that cannot fail shows nothing.
5. **Report** the answer first, then a table:

| Claim | Source or run | Version | Would be false if |
|---|---|---|---|

- Mark each claim **ran**, **read**, or **assumed**. Never let "read" pass for "ran".
- An exit code of 0 is not a result. Read what the run did: files changed, tests counted, lines printed.
- When the source and the run disagree, the run wins for this version. Report both.
- Stop when another run would not change the decision. State what is still open.
