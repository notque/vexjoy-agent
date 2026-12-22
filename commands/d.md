---
description: "Intent check, then /do: checks that the restated request matches what you asked, then runs /do's graph loop."
argument-hint: "[request]"
allowed-tools: ["Read", "Bash", "Grep", "Glob", "Skill", "Agent"]
---

# /d - Intent check, then /do

Check that the request is understood, then run it with `/do`.

## Instructions

Load the `d` skill (on Claude Code, call the `Skill` tool with `d`; on Antigravity, read `~/.gemini/config/skills/d/SKILL.md` or `skills/meta/d/SKILL.md`). Do its intent check first, show the result, and then follow `/do`.

```
Base directory: $CLAUDE_PROJECT_DIR, workspace root, or the current working directory
Skill file: skills/meta/d/SKILL.md
```

ARGUMENTS: $ARGUMENTS
