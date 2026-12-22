# Voice system

Match AI writing to a specific person's style. No voice ships with this repo: bring writing samples.

| Step | How |
|---|---|
| Create a voice | `writing` skill, Voice Creation mode. Needs 50+ samples |
| Write in a voice | `writing` skill, Voice Writing mode |
| Check a draft | `writing` skill, Voice Validation mode |

Pick samples that are recent, natural, and varied. Exclude corporate copy, co-authored pieces, ghostwriting, and transcripts. More samples beat better rules. Test with blind reads.

| Script | Purpose |
|---|---|
| `scripts/voice-stylometry.py` | `band` builds profile bands from samples; `check` tests a draft against them |
| `scripts/scan-ai-patterns.py` | Finds AI writing patterns listed in `scripts/data/banned-patterns.json` |
| `scripts/scan-negative-framing.py` | Finds grievance framing |
| `scripts/voice-triad-eval.py` | Tests a voice skill on held-out pieces |

A voice lives in `skills/voice-{name}/`: `SKILL.md`, `profile.json`, `config.json`, and `references/samples/`.
