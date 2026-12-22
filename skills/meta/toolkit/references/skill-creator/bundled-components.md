# Skill Creator Bundled Components

## Bundled Agents

The `agents/` directory contains prompts for specialized subagents used by this skill. Read them when you need to spawn the relevant subagent.

- `skills/meta/toolkit/agents/skill-creator/grader.md` -- Evaluate assertions against outputs with cited evidence
- `skills/meta/toolkit/agents/skill-creator/comparator.md` -- Blind A/B comparison of two outputs
- `skills/meta/toolkit/agents/skill-creator/analyzer.md` -- Post-hoc analysis of why one version beat another

## Bundled Scripts

- `skills/meta/toolkit/scripts/skill-creator/run_eval.py` -- Execute a skill against a test prompt via `claude -p`
- `skills/meta/toolkit/scripts/skill-creator/aggregate_benchmark.py` -- Compute pass rate statistics across runs
- `skills/meta/toolkit/scripts/skill-creator/optimize_description.py` -- Train/test description optimization loop
- `skills/meta/toolkit/scripts/skill-creator/package_results.py` -- Consolidate iteration artifacts into a report
- `skills/meta/toolkit/scripts/skill-creator/eval_compare.py` -- Generate blind comparison HTML viewer

## Workspace Layout

Keep `skill-workspace/` in the session scratchpad, outside the repo. Do not commit it:

```
skill-workspace/
├── evals/evals.json
├── evals/trigger-eval.json
├── compare.html                       # viewer template, copied in
└── iteration-1/
    ├── eval-descriptive-name/
    │   ├── with_skill/{outputs/,timing.json}
    │   ├── without_skill/{outputs/,timing.json}
    │   ├── grading.json               # with_skill
    │   ├── grading_without.json       # baseline, paired by aggregate_benchmark.py
    │   ├── variant-A/, variant-B/     # what the HTML viewer reads (optional variant-C/)
    │   └── blind_comparison.json      # viewer format, see artifact-schemas.md
    └── benchmark.json
```

File formats: `references/skill-creator/artifact-schemas.md`.

## Comparison viewer

`eval_compare.py` needs the template in the workspace and reads the `variant-*` directories of the latest iteration. It ignores `with_skill/` and `without_skill/`.

```bash
cp skills/meta/toolkit/assets/skill-creator/eval_viewer.html <workspace>/compare.html
python3 skills/meta/toolkit/scripts/skill-creator/eval_compare.py <workspace>
```

It writes `<workspace>/compare_report.html`.

## Description Optimization

After the skill works well, optimize the description for triggering accuracy.

Generate 20 eval queries -- 10 that should trigger, 10 that should not. The should-not queries are most important: near-misses from adjacent domains, not obviously irrelevant queries.

Run the optimization loop:
```bash
python3 ~/.claude/skills/toolkit/scripts/skill-creator/optimize_description.py \
  --skill-path path/to/skill \
  --eval-set evals/trigger-eval.json \
  --max-iterations 5
```

This splits queries 60/40 train/test, evaluates the current description (3 runs per query for reliability), proposes improvements based on failures, and selects the best description by test-set score to avoid overfitting.
