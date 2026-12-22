# Agent creator

The repo ships no agents. A request for a new agent produces a skill reference that a `general-purpose` worker loads. Write an agent `.md` file only when the user asks for a private overlay agent.

## Reference for a worker

1. **Find the skill.** `grep -ril "<keyword>" skills/*/*/SKILL.md skills/*/*/references/`. Extend an existing reference when one covers the domain. If no skill fits, create one (`references/skill-creator.md`).
2. **Write it** in this layout:

   ```
   skills/<category>/<skill>/
   ├── SKILL.md            # one Reference Loading Table row per reference
   └── references/
       ├── <slug>.md       # the contract a worker loads
       └── <slug>/*.md     # depth, loaded on demand
   ```

   State what the worker covers and what it hands off, the rules with their reasons, the phases with checkable gates, and a loading table when `<slug>/` exists. Put any read-only rule in the body, because nothing else enforces it. Skip persona lines.
3. **Register.** Add `| <signals> | references/<slug>.md | <why> |` to the skill's loading table. Use three to six phrases a user would say. Run `python3 scripts/generate-skill-index.py` if the skill's frontmatter changed.
4. **Validate.**

   ```bash
   python3 scripts/validate-references.py --check-placeholders
   python3 scripts/validate-references.py --check-size
   python3 scripts/validate-references.py --check-skill-calls
   python3 scripts/validate_positive_instruction_docs.py
   ```

   Then test the signals: three prompts that should load it, two that should not, two near misses.

Dispatch it with a prompt that starts: "Read ~/.claude/skills/<skill>/references/<slug>.md and follow it; load every file its Reference Loading Table matches."

## Private overlay agent (user request only)

1. Check overlap in `private-agents/` and `agents/INDEX.local.json`.
2. Write `private-agents/<name>.md` from `references/agent-creator/agent-frontmatter-template.md`, with depth in `private-agents/<name>/references/`. Keep the main file under 600 lines.
3. Index it: `python3 scripts/generate-agent-index.py --include-private --output agents/INDEX.local.json`. The router cannot find an agent that is not indexed.
4. Validate it:

   ```bash
   python3 scripts/validate-references.py --agent <name> --agents-dir private-agents
   python3 scripts/validate_positive_instruction_docs.py
   ```

5. Confirm that no file landed in the tracked `agents/` directory.
