---
name: joy-check
description: "Validate content framing on joy-grievance spectrum."
user-invocable: false
argument-hint: "[--fix] [--strict] [--mode writing|instruction] <file>"
command: /joy-check
allowed-tools:
  - Read
  - Write
  - Edit
  - Bash
  - Grep
  - Glob
routing:
  triggers:
    - joy check
    - check framing
    - tone check
    - negative framing
    - joy validation
    - too negative
    - reframe positively
    - positive framing check
    - instruction framing
  pairs_with:
    - writing
    - toolkit
  complexity: Simple
  category: content
---

# Joy Check

Checks *framing*, not topic or voice. Scores each paragraph or instruction from 0 to 100 and suggests reframes. It does not change content unless you pass `--fix`.

| Mode | For | Rubric |
|---|---|---|
| writing | Human-facing prose: posts, emails, articles | `references/writing-rubric.md` |
| instruction | LLM-facing files: agents, skills, pipelines, toolkit docs | `references/instruction-rubric.md` |

Flags: `--fix` rewrites flagged items in place and checks them again. `--strict` fails on any item below 60. `--mode` overrides detection.

## 1. Detect the mode

Use `--mode` if given. Otherwise `agents/*.md`, `skills/**/SKILL.md`, `skills/process/workflow/references/*.md`, `AGENTS.md`, `CLAUDE.md`, and `README.md` are instruction. Everything else is writing. Load the matching rubric.

## 2. Pre-filter

Writing mode:

```bash
python3 ~/.claude/scripts/scan-negative-framing.py [file]
```

Instruction mode:

```bash
grep -nE 'NEVER|do NOT|must NOT|FORBIDDEN' [file]
grep -nE "^-?\s*Don't|^-?\s*Avoid|^#+.*Anti-[Pp]attern|^#+.*Avoid" [file]
```

Report each hit with a reframe from the rubric. With `--fix`, apply the reframes and run it again. Go on when no hits remain, apart from the rubric's contextual exceptions.

## 3. Analyze

- Read the whole file. Skip frontmatter, code blocks, blockquotes, quoted dialogue, and file paths.
- Writing: score each paragraph. Look hardest for the rubric's subtle patterns; they are the reason for this step. If one seems too subtle to flag, flag it.
- Instruction: score each bullet, table cell, imperative, and heading. A negative attached to a positive instruction passes.
- Draft a reframe for each item scored CAUTION, GRIEVANCE, NEGATIVE-LEANING, or PROHIBITION-HEAVY. Keep the substance.

## 4. Report

The overall score is the average of the item scores. To pass, it must be 60 or more, with no GRIEVANCE paragraph (writing) and no primary negative pattern used as an instruction (instruction).

```
JOY CHECK: [file]
Mode: [writing|instruction]
Score: [0-100]
Status: PASS / FAIL

Items:
  P1 (L10-12): JOY [85] -- explorer framing, curiosity
  P3 (L18-22): CAUTION [40] -- "confused" leans defensive
    -> Reframe: Focus on what you learned from the confusion
  L33: NEGATIVE [20] -- "NEVER edit code directly"
    -> Rewrite: "Route all code modifications to domain agents"

Overall: [summary of framing arc]
```

With `--fix`, change only the framing, then repeat step 3 on the rewrites. Max 3 iterations.

## When a check resists

- If `scan-negative-framing.py` is missing or fails, go to Phase 2. The pre-filter is an optimization.
- If every paragraph scores GRIEVANCE, the premise is the problem. Report the scores, and suggest a rewrite from a different premise instead of paragraph fixes.
- If fix mode still fails after 3 iterations, output the best version and name the rubric dimensions that resist.
