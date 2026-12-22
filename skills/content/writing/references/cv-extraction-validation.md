# Triple-validation gate

Use this in Voice Creation phases 3 to 5 to decide which patterns enter the profile.

## Rubric

1. **Cross-domain recurrence.** The pattern appears in at least two distinct sources or domains, such as blog posts and chat replies.
2. **Generative power.** It predicts how the person would respond to a new situation they have not written about.
3. **Distinguishing exclusivity.** It separates this person from peers in the same field, and would feel wrong on a similar writer.

| Checks passed | Verdict |
|---|---|
| 3 | KEEP |
| 2 | FOOTNOTE: record where it holds and where it is weak |
| 0-1 | DROP |

## Record each candidate

```
### Pattern: <short name>
- Recurrence: <2+ sources or domains, with quotes>
- Generative test: <a NEW situation + the predicted response>
- Exclusivity: <1-2 peers + what they do differently>
- Verdict: KEEP / FOOTNOTE / DROP
- Location: <SKILL.md section or profile.json field>
```

## Calibration

| Pattern | Verdict | Why |
|---|---|---|
| Opens replies with a calibration question ("am I missing something obvious here?") | KEEP | Seen in posts, comments, and chat; predicts new openers; peers open with confident takes |
| Household analogies | FOOTNOTE | Strong in long-form, nearly absent in chat. Do not force it in short replies |
| Uses contractions | DROP | Fits any casual writer. The rate still belongs in `profile.json` |
| Sometimes uses em-dashes | DROP | Too sporadic to predict anything, and pushes the voice toward a known AI tell |

## In the pipeline

- Phase 3 shows the verdict and evidence with each pattern.
- Phase 4 derives rules only from KEEP and FOOTNOTE patterns.
- Phase 5 cites the verdict for each pattern in the generated SKILL.md.
