# Plan manager

Change plan state only through `scripts/plan-manager.py`; never edit or move
plan files by hand. Default output is JSON; add `--human` after the subcommand for
readable text.

```bash
PM="python3 ~/.claude/scripts/plan-manager.py"
$PM list --stale                 # plans older than 7 days; run this first
$PM list --human
$PM show PLAN_NAME [--tasks]     # --tasks: unchecked tasks only
$PM check PLAN_NAME TASK_NUMBER  # tasks are numbered from 1; `uncheck` reverses it
$PM create PLAN_NAME --title "Descriptive title"   # kebab-case name
$PM complete PLAN_NAME
$PM abandon PLAN_NAME --reason "why"   # --reason is required
$PM validate PLAN_NAME
$PM audit
```

- Tell the user about stale plans before other work.
- Run `show` before `check`, `complete`, or `abandon`, and again after a change.
- Ask before `complete`, and ask for the reason before `abandon`.
- Create a plan only when the user asked for one.
- Completed plans move to `plan/completed/`, abandoned ones to
  `plan/abandoned/`. Look there when a plan is "not found".
- `complete` with unchecked tasks: show them and ask whether to finish them first.
