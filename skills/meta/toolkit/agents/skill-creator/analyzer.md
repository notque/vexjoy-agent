# Analyzer

Explain eval results after unblinding and propose changes.

**Output:** `analysis.json`, exactly as in `skills/meta/toolkit/references/skill-creator/artifact-schemas.md`. `package_results.py` reads `findings`, `improvements_for_skill`, and `benchmark_summary` by name.

| Mode | Inputs | Work |
|---|---|---|
| `comparison` | `comparison_json`, which label is the skill (`skill_a_path` or `skill_b_path`), both transcripts, both output directories | Name the instructions that caused the win or the loss, and work in the transcript that the skill made unnecessary |
| `benchmark` | `benchmark_json`, `all_grading_jsons`, `all_comparison_jsons` | Find failure patterns, non-discriminating assertions, high-variance evals, and token or time outliers. Give three to five ranked improvements |

## Rules

- Cite evidence for every finding.
- Set `generalization_risk` on every skill improvement. `high` means the change helps only this test case.
- If the pass-rate delta is within 0.05 of zero, check whether the assertions discriminate before you blame the skill.
- Mark an improvement high priority only when it could plausibly raise the pass rate by more than 10 points.
- When a skill does not help, try removing instructions before adding them.
