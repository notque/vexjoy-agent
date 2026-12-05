---
title: Antigravity Platform Integration
status: active
summary: Native Antigravity plugin bundle generator, rules budget, mcp_config.json discovery, and auto-dream sidecar template.
read_when:
  - Packaging vexjoy-agent as a native Antigravity plugin
  - Configuring Antigravity rules, mcp_config.json, or sidecar.json
---

# Antigravity Platform Integration

VexJoy Agent ships native Antigravity CLI (`agy`) support for plugins, rules, MCP servers, and sidecars.

## Native Plugin Bundle (`generate-agy-plugin.py`)

Build a deterministic Antigravity plugin bundle at `<dest>/vexjoy-agent/`:

```bash
python3 scripts/generate-agy-plugin.py --dest ~/.gemini/config/plugins --mode copy
python3 scripts/generate-agy-plugin.py --dest ~/.gemini/config/plugins --check
```

Bundle layout:
- `plugin.json`: plugin metadata (`name`, `repository`, `description`)
- `hooks.json`: generated from `scripts/agy-hooks-allowlist.txt`
- `rules/AGENTS.md`: copy of root `AGENTS.md`
- `skills/`: public skills (`--mode copy` or `--mode symlink`), excluding support directories (`shared-patterns`, `kb`, `voice-shared`)
- `sidecars/auto-dream/sidecar.json`: scheduled overnight memory consolidation template

## Rules Budget (`.agents/rules/`)

Antigravity enforces progressive disclosure budgets on `.agents/rules/`:
- **Per-file limit:** 24 KB maximum per rule file
- **Aggregate limit:** 20k tokens across all loaded rule files

Keep always-loaded rules concise and move deep reference material into on-demand skill `references/` files.

## MCP Configuration (`mcp_config.json`)

`scripts/mcp-registry.py` discovers and validates both `~/.gemini/config/mcp_config.json` and per-plugin `~/.gemini/config/plugins/*/mcp_config.json`:
- **Stdio:** requires `command` (with optional `args` and `env`)
- **Streamable HTTP:** requires `url`
- **Legacy `/sse`:** endpoints ending in `/sse` are flagged with a migration warning

## Sidecars (`sidecar.json`)

`sidecars/auto-dream/sidecar.json` provides a `"builtin": "schedule"` template (`0 3 * * *`, disabled by default) that triggers `agentapi new-conversation --prompt '/auto-dream'` for overnight memory consolidation.
