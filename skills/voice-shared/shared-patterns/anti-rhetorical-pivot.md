# Anti-rhetorical pivot

"It's not X. It's Y" reads as AI writing. State the positive claim directly.

## Banned variants

| Form | Examples |
|---|---|
| Direct negation, any person | It's not X. It's Y. / This isn't X. This is Y. / They're not X. They're Y. |
| Past tense | It wasn't X. It was Y. |
| About | It's not about X. It's about Y. / Technology isn't about X. It's about Y. |
| Intensifier | It's not just / merely / simply X. It's Y. |
| Same move, other shape | Not X, but rather Y. / Less about X and more about Y. / Stop Xing and start Ying. / X doesn't matter. Y does. |

A technical contrast in a specification ("Not `foo`: use `bar`") is allowed.

## Rewrite

1. Extract Y. It is the actual point.
2. Assert Y without the negation.
3. If it feels flat, add a concrete detail, not a rhetorical structure.

| Banned | Rewrite |
|---|---|
| They're not mistakes. They're learning experiences. | Each mistake teaches something specific. |
| This isn't about winning. It's about competing. | I compete for the sake of competing. |
| It wasn't luck. It was preparation. | Years of work led here. |
| It's not just a match. It's a story. | The story unfolds through the match. |
| She's not a villain. She's misunderstood. | People misread her. |
| Stop chasing perfection and start embracing progress. | Progress beats perfection. |

## Text for a voice skill

```markdown
## Rhetorical Pattern Prohibition

NEVER use the "It's not X. It's Y" rhetorical structure or any variant:
- "This isn't about X. It's about Y."
- "Less X and more Y."
- "Not X, but rather Y."

State what things ARE directly.
```

`scripts/scan-ai-patterns.py` and `scripts/voice-stylometry.py` detect common forms. Pattern list: `scripts/data/banned-patterns.json`.
