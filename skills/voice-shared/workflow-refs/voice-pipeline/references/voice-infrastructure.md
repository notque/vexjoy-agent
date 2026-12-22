# Voice files and fixes

`skills/voice-{name}/` needs `SKILL.md`, `profile.json`, and `config.json`. `references/samples/` is optional; load 1-2 samples if it exists.

- `profile.json`: measured bands, from `scripts/voice-stylometry.py band --samples FILES`. It may also hold `preferred_transitions` and `banned_phrases`.
- `config.json`: `modes`, `direct_write`, and `thresholds`. If it is missing, use the template in `skills/content/writing/references/cv-skill-generation.md`.

| Violation | Fix |
|---|---|
| Banned phrase | Remove it, or say it directly |
| Em-dash | Comma, period, or restructure |
| Rhythm | Break or join sentences to vary length |
| Contraction rate off | Contract, or expand in formal passages |
| Transition mismatch | Use one from the preferred list |

Fix one violation at a time. Rewriting a whole section adds new violations.
