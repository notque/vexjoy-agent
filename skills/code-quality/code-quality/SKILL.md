---
name: code-quality
description: "Code quality: multi-language quality gate, linting, formatting, dead code and comment cleanup."
user-invocable: true
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
  - Task
  - Skill
routing:
  not_for: "code review with findings (use review), security scanning (use security), PR review comments or feedback (use pr-workflow)"
  triggers:
    - "code cleanup"
    - "clean up code"
    - "find dead code"
    - "stale TODOs"
    - "unused imports"
    - "remove dead code"
    - "find unused"
    - "tidy code"
    - "lint code"
    - "run ruff"
    - "run biome"
    - "format code"
    - "lint errors"
    - "Python quality"
    - "ruff check"
    - "bandit scan"
    - "mypy check"
    - "python lint"
    - "python quality gate"
    - "check python"
    - "pre-commit check"
    - "quality gate"
    - "lint check"
    - "multi-language lint"
    - "code quality check"
    - "technical debt scan"
    - "fix temporal references"
    - "comment quality"
    - "stale comments"
    - "outdated comment"
  category: code-quality
  pairs_with:
    - review
    - testing
---

# Code quality

Read the project's instructions and tool config first, and run its own lint and test commands when it has them.
Check first, then fix only within the requested scope. Do not change rules or install tools to get a pass.

## Quality gate

```bash
python3 ~/.claude/skills/code-quality/scripts/run_quality_gate.py
```

Run it from the git root. It picks the tools for each language from `hooks/lib/language_registry.json`.

| Option | Effect |
|---|---|
| `--staged` | Check only staged files |
| `--fix` | Run the fix commands instead of the checks |
| `--lang python` | Check one language |
| `--tools lint,format` | Run only these tools |
| `--no-patterns` | Skip the pattern checks |
| `--json`, `-v` | JSON output, full tool output |

**The gate can pass without checking anything.** It exits 0 when:

- the tree has no changes against `HEAD` (`No files to check`). It never scans the whole project;
- the only changes are untracked files. Stage them first;
- you run it from a subdirectory;
- `--lang` or `--tools` matches nothing (`0/0 tools OK`);
- every tool is skipped because it is not installed.

Read the file and tool counts before you report a pass. The gate does not run tests; run those separately.

## Cleanup

- Get a target before scanning, and skip vendored and generated code.
- Before you remove code, confirm that nothing calls it, including dynamic and config-driven callers.
- Comments describe what the code does now, not its history. Rewrite "new", "now", "was changed to", and "no longer" comments, or delete them.
