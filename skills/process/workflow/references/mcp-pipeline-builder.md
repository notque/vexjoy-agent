---
description: "Convert any repository into a registered MCP server."
user-invocable: false
argument-hint: "<repo-url-or-path>"
command: /mcp-pipeline
routing:
  triggers:
    - mcp pipeline
    - repo to mcp
    - create mcp from repo
    - generate mcp
    - mcp builder
    - mcp from repo
  pairs_with:
    - programming
  complexity: Complex
  category: meta
allowed-tools:
  - Read
  - Write
  - Bash
  - Glob
  - Grep
  - Edit
---

# MCP Pipeline Builder

Turn a repository (URL or local path) into a registered MCP server. This pipeline does not set `context: fork`, because the Phase 2 review needs the user in the same conversation.

Artifacts go in `mcp-design/{repo-slug}/`: `analysis.md`, `design.md`, `{server-name}/`, `evaluation-report.md`.

Flags: `--python` (default TypeScript), `--allow-destructive` (default read-only), `--dry-run`, `--project`.

### Phase 1: ANALYZE

Read the repo and write `analysis.md` with these seven sections: `Service Purpose`, `Stack`, `Auth`, `Entities`, `Operations`, `Tool Count Signal`, `Notes`. Classify each operation as read or write. Note a running HTTP server as an HTTP transport candidate. If the repo has no operations to expose, say so and stop.

### Phase 2: DESIGN

Write `design.md`: language, transport (stdio unless Phase 1 flagged a service), tools, resources, and each excluded operation with the reason.

- Exclude write, update, and delete operations unless `--allow-destructive` is set. If nothing is left, ask.
- Aim for 5-15 tools. Merge tools that are always called in sequence.
- Name each tool `{service}_{verb}_{noun}`.
- Give each tool a description, typed parameters, response format, and annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`).
- Use a resource for stable data with a URI.

**Gate: human review.** Show `design.md` and the tool list, and ask "Proceed with generation? (y/edit/abort)". Continue only on explicit approval, however obvious the design looks.

### Phase 3: GENERATE

Generate `{server-name}/`. For TypeScript, start from `mcp-pipeline-builder/scripts/assemble-scaffold.py` (see `mcp-pipeline-builder/references/ts-scaffold-template.md`). It has no Python templates: for `--python`, write a FastMCP server with `src/main.py` and `src/client.py`. Check the current SDK docs before you write code against it.

Tools call the target's API or CLI; they do not import its code. A read tool sets `readOnlyHint: true`. A tool returns errors as text and does not throw. Under stdio, log to stderr only. **Gate:** every designed tool is implemented, with no stubs.

### Phase 4: VALIDATE

Build with `npm install && npm run build`, or `python -m py_compile src/main.py`. Allow at most 3 fix attempts. After the third, stop with the full error: the design has a structural fault.

### Phase 5: EVALUATE

Write 10 read-only questions with stable, checkable answers, about 2 per main entity:

```json
{"question": "...", "expected_answer_contains": "...", "tool_hints": ["tool_name"], "category": "get_single|list_filtered|search|metadata", "entity_type": "..."}
```

Start the server as a stdio subprocess and ask each one over MCP. Score 1, 0.5, or 0. Record score, tool calls, and time in `evaluation-report.md`. **Gate:** 7/10 or better. Below that, regenerate once, guided by the failed questions, and repeat Phases 4 and 5. If it still fails, stop and report.

### Phase 6: REGISTER

```bash
python3 ${CLAUDE_SKILL_DIR}/references/mcp-pipeline-builder/scripts/register_mcp.py \
  --name {server-slug} --command node --args {absolute path to dist/index.js} \
  [--env KEY=VALUE] [--dry-run] [--project]
```

For Python, use `--command python3` and the path to `src/main.py`. Repeat `--args` and `--env` for more values. The default target is `~/.claude.json`; `--project` writes `.claude/settings.json`. The script keeps existing entries, and exits with a warning when the name is taken. Do not put a real secret on the command line: tell the user which variable to set.

Tell the user to restart Claude Code and test with `/mcp`.
