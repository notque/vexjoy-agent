# Toolkit evolution: schedule, cost, and roles

## Scheduling

The nightly job runs at 3:07, one hour after `auto-dream` (2:07), so it can read the dream report. Installing it is a persistence change: get the user's approval first.

```bash
python3 ~/.claude/scripts/crontab-manager.py add \
  --tag "toolkit-evolution" \
  --schedule "7 3 * * *" \
  --command "$HOME/vexjoy-agent/scripts/toolkit-evolution-cron.sh --execute >> $HOME/vexjoy-agent/cron-logs/toolkit-evolution/cron.log 2>&1"
```

Without `--execute`, the script runs DIAGNOSE and PROPOSE only.

## Cost

The wrapper caps a run at $5.00. A cycle costs about $1.50 to $3.50, or $2.00 to $4.25 with discovery. A cycle that stops after critique costs about $0.45.

## Critique roles (when `assessment` is not available)

Give three workers the same proposals. Each rates every proposal STRONG, MODERATE, or WEAK with one sentence of reason.

| Role | Judges |
|---|---|
| Pragmatist | feasibility, time to value, side effects |
| Purist | fit with toolkit design, upkeep, root cause or symptom |
| User advocate | how often users hit the problem, less friction, new things to learn |

## Discovery roles

| Role | Reads |
|---|---|
| User | `learning-db.py route-health`, then `route-stats --by errors`; requests that found no skill |
| Operator | the user's active repos, for manual steps that repeat |
| Strategist | the index, for missing decision, content, or process support |
| Community | public issue trackers and forums for Claude Code |
| Architect | category counts in `skills/INDEX.json`, for gaps |

Each returns two or three proposals with name, category, triggers, reason, and evidence. A proposal without a concrete data point is dropped.
