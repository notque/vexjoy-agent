# System upgrade

Rules for the orchestrator that adapts skills, hooks, and scripts to a Claude Code release, a goal change, or failing routes. The six phases live in `~/.claude/skills/workflow/references/system-upgrade.md`; run them in order.

- **Signals.** Each one names what changed, which component types it affects, and how urgent it is. With no actionable signal, stop and ask which feature or goal the user means.
- **Scope.** Run `python3 scripts/upgrade-diff.py` first: it limits the audit to components changed since the last recorded upgrade. Otherwise audit the 10 most recently modified skills and all hooks. Audit everything only when the user says "comprehensive". Report "scanned N of M".
- **Audit means opened.** A file name is not evidence. Read the frontmatter and body of each affected component.
- **Plan.** Rank changes as Critical, Important, or Minor in one table with component, change, and effort. Proceed with changes the user already authorized; ask about the rest.
- **Reuse.** Extend an existing component before you add one.
- **Workers.** Hook changes go to a `general-purpose` worker whose prompt starts "Read ~/.claude/skills/toolkit/references/hook-development.md and follow it". Dispatch three or more independent changes in one message.
- **Out of scope without a direct request:** `feature-state.py`, `plan-manager.py`, and other core scripts.
- **Sync** `~/.claude` only from the merged revision, and only from the coordinator. Then record it with `python3 scripts/upgrade-diff.py --record`. Tell the user to restart Claude Code to load changed skills and hooks.
