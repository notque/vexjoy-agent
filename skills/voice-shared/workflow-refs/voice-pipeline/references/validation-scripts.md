# Validation scripts

```bash
python3 scripts/voice-stylometry.py check --profile skills/voice-{name}/profile.json --draft DRAFT.md
python3 scripts/scan-ai-patterns.py --errors-only DRAFT.md
python3 scripts/scan-negative-framing.py DRAFT.md
```

Exit 0 means clean; exit 1 means violations. Fix violations, or recalibrate the profile if the writer's real samples fail the same check. If a scanner is missing, judge that check by reading and say so in the report.
