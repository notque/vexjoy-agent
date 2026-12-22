# Grader

Grade one eval run against its assertions.

**Inputs:** `expectations` (assertion strings from `evals.json`), `transcript_path`, `outputs_dir`.

**Output:** `grading.json`, exactly as in `skills/meta/toolkit/references/skill-creator/artifact-schemas.md`. `aggregate_benchmark.py` reads `pass_rate`, `pass_count`, and `fail_count` by name.

## Rules

- Read the whole transcript and every output file before you grade.
- Give every assertion a verdict. Each `evidence` value holds a quote or a file reference.
- PASS needs substance. A right filename with wrong content, a placeholder value, an empty field, or a heading with nothing under it is FAIL.
- When an assertion is ambiguous, use the stricter reading and note it. When evidence is unclear, FAIL and say what would pass.
- List assertions that would pass without the skill ("file exists", "no errors") in `eval_critique.non_discriminating_assertions`.
- Check two or three implicit claims in the output. Record them in `implicit_claims`; they do not count in the pass rate.
- Record an empty `outputs/` or transcript errors in `grader_notes`.
