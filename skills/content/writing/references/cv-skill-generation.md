# Voice skill generation

For Voice Creation phase 5. Create `SKILL.md` and `config.json` in `skills/voice-{name}/`, next to the `profile.json` from phase 2.

## SKILL.md sections

At least 2000 lines, mostly samples. An earlier voice with 500+ lines of rules and 100 of samples failed authorship matching; reversing the ratio passed 5 of 5.

| Section | Target lines |
|---|---|
| Authentic samples | 400+ |
| Rules and prohibitions | ~200 |
| Voice metrics (from `profile.json`, with targets and tolerances) | ~100 |
| Generation protocol (checklists for before, during, and after) | ~100 |
| Thinking patterns | ~80 |
| Phrase fingerprints | ~50 |
| Contrastive examples | ~50 |
| Natural typos | ~20 |

A list of quirks to always apply produces caricature. Prefer corrections drawn from judge notes on real misses (`cv-triad-eval.md`). A rule earns its place with a held-out win.

## Frontmatter

```yaml
---
name: voice-{name}
user-invocable: false
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
  - Task
  - Skill
description: |
  Apply {Name}'s voice profile for content generation: [2-3 key traits].
command: /voice-{name}
---
```

## Samples

- By length: 10+ very short (1 sentence), 15+ short (2-3), 10+ medium (4-6), 5+ long. Label each group with its share of the corpus.
- By pattern, 5+ each: admitting mistakes, acknowledging limits, respectful disagreement, casual technical expertise, unhedged opinions, casual closers. Add wit if the writer uses it.

## Two layers

- **Layer A, always on:** core traits, rhythm, punctuation, contraction rate, function words.
- **Layer B, per mode:** tone, formality, and structure for technical, casual, opinion, or review pieces. Layer A does not change.

## Techniques that held up over 10 iterations of one voice

- Dampen traits with "subtly", "slightly", or "generally". Without that, the model applies them at full strength.
- Bold the negative constraints.
- Wrap directives in `<context type="static-instructions">` and prohibitions in `<context type="safety-guardrails">`.
- Give 3+ examples for each prohibition, above all for "It's not X. It's Y".
- Pair every DO with a concrete DON'T.

## config.json

No script in this repo reads this file. It records the settings for the voice's validation.

```json
{
  "name": "{Name}",
  "version": "1.0.0",
  "description": "{Brief voice description}",
  "modes": ["technical", "casual", "opinion"],
  "validation": {
    "strict_banned_patterns": true,
    "em_dash_forbidden": true,
    "metric_tolerance": 0.20,
    "required_checks": ["banned_phrases", "punctuation", "rhythm"],
    "optional_checks": ["metrics", "sentence_starters", "opening_pattern"]
  },
  "thresholds": {
    "pass_score": 60,
    "error_max": 0,
    "warning_max": 3
  },
  "voice_specific_patterns": []
}
```
