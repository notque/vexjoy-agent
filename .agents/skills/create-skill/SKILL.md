---
name: create-skill
description: "Write or change a skill in this repo and keep it only if a blinded A/B eval shows it helps. Use when you add, edit, shorten, or audit a skill."
---

# Create a skill

A skill costs context in every task that loads it. It stays only if answers are better with it.

1. **Start from a real failure**: a task where the agent went wrong without the text. No failure, no skill.
2. **Pick the place.** A rule a program can check becomes a check, not a skill. A fact for one job goes in that skill's
   `references/`. A judgment call goes in the skill. Extend a skill that already owns the topic.
3. **Write the cases first**: `~/.local/share/vexjoy/skill-evals/NAME.json`, 3 or more, from real failures. Each has a `check` (Python that reads the
   answer file and exits 0 when it is right), a `judge` line that says what better means, or both. A case both sides always pass
   measures nothing: replace it.
4. **Write the least text that could fix the failure.** Under 60 lines. Give the reason with a rule. Leave out what a good model
   does anyway.
5. **Test it blind**:

```bash
python3 scripts/skill-eval.py start --skill NAME --model claude-opus-5-6   # hides which text is new
python3 scripts/skill-eval.py run --skill NAME                             # answers, checks, two judges a case, SHIP or DROP
```

6. **DROP means drop.** Revert the edit, or change the text and test again. Do not change the cases to get a SHIP.
7. **Cut.** `start --ablate "HEADING"` tests the skill without one section. If nothing gets worse, delete the section.

The gate ties a result to the exact text, so finish the wording first. The weekly audit lists skills that are long, untested, or stale.
