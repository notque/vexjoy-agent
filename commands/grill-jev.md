---
description: "Grill a plan, spec, design, or code artifact with focused, clear-answer decision questions: the decisions skill's grill mode (Gemini Decisions first, Jev second). Alias kept from the folded grill-jev skill."
allowed-tools: ["Read", "Write", "Bash", "Grep", "Glob", "Skill"]
---

# /grill-jev - decisions grill mode

Usage: `/grill-jev <artifact path or text> [--mode plan|code] [--context "..."]`

This command runs the decisions grill.

## Instructions

1. Load the `decisions` skill, then read `skills/meta/decisions/references/grill.md` (battery guide: `references/grill-question-battery.md`; visual goals: `references/grill-visual-plans.md`).
2. Read the artifact, isolate the risky slice if the artifact is large, write a focused battery of clear-answer questions (~5–12 per slice) to a temp file, and run it:

```bash
SDIR="${HOME}/.claude/scripts"; [ -d "$SDIR" ] || SDIR="${HOME}/.gemini/scripts"; [ -d "$SDIR" ] || SDIR="${HOME}/.hermes/scripts"; [ -d "$SDIR" ] || SDIR="${HOME}/.factory/scripts"; [ -d "$SDIR" ] || SDIR="${HOME}/.codex/scripts"; [ -d "$SDIR" ] || SDIR="${HOME}/.reasonix/scripts"
python3 "$SDIR/grill-decisions.py" --file <artifact> --mode plan --questions-file <battery.json>
```

3. Report the findings as a roughly 90% map signal (not ground truth or a ship verdict), the provider that answered (`DECISIONS_PROVIDER`, `_meta.provider`), and any Gemini-to-Jev fallback.
