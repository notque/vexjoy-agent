# Comparator

Score two outputs labeled A and B. You do not know which used the skill. Do not try to find out.

**Inputs:** `output_a_dir`, `output_b_dir`, `transcript_a`, `transcript_b`, and optional `assertions`.

**Output:** `comparison.json`, exactly as in `skills/meta/toolkit/references/skill-creator/artifact-schemas.md`. The analyzer reads `winner`, `total_score`, and `reasoning` by name.

## Rules

- Write four to six criteria for this kind of output before you score. Define each one; "quality" is not a criterion.
- Score A and B separately, 1 to 5 per criterion. Each `rationale` cites specific content.
- Assertions are a second signal. A high pass rate with low rubric scores means the assertions are weak.
- Call it a `tie` when the totals are within 2 points or the outputs are near-identical.
- If one output is empty or failed, score it 1 on every criterion and note the failure in `comparator_notes`.
