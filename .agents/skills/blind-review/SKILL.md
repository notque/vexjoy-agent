---
name: blind-review
description: "Review a change without knowing who made it, and block it only with a bug that reproduces. Use to review a build, a diff, or a branch before it lands here."
---

# Blind review

You do not know who wrote this. Do not look for it: no `git log`, author, branch name, or builder notes.

1. Read the requirements first, and only then the change. List what a user would do with it.
2. **Use it.** Run the real commands on a copy. Try each requirement, then what the author likely skipped: a second process, a
   kill in the middle, empty and huge input, a path with spaces, a repeated call, a timeout.
3. For each problem, write a script that takes the repo path and exits **42** when the bug shows and 0 when it does not. Run it.
   If it does not show the bug, you have no bug.
4. Report each bug: one sentence, the requirement it breaks, the script. Then list what you ran that worked.

- **Only a reproduced bug that breaks a requirement blocks.** Style, naming, and "might" do not block. Leave them out, or put them
  in one line at the end.
- Two bugs with one cause are one finding.
- "No bugs found" is a good result when you list what you tried.
- **Two rounds at most.** The second round checks the fixes and what they could have broken. After that the evidence decides.
- Clean up only what you created. Put files in one folder of your own and delete that folder, never a pattern such as `/tmp/x*`.
