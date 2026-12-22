# Cartographer scripts

Three scripts measure the conventions of a **Go** repository. They read only `.go` files, so other languages give an empty profile. Installed path: `~/.claude/skills/assessment/scripts/`.

| Script | Use |
|---|---|
| `cartographer_omni.py <repo> [--json] [--output FILE]` | Default: tactical and architectural patterns plus ten style scores |
| `cartographer_ultimate.py <repo> [--json] [--output FILE]` | Keyed structs, slice preallocation, receivers, and mutexes only |
| `cartographer.py <repo> --output FILE [--name NAME]` | Quick basic profile |

Always pass `--output` to `cartographer.py`. Without it, the script writes `cartography_data/` into the skill directory.

## Reading the omni report

| Key | Content |
|---|---|
| `metadata` | `repo`, `files`, `lines`. Zero files means nothing was measured |
| `style_vector` | Scores 0-100: consistency, modernization, safety, idiomaticity, documentation, testing_maturity, architecture, performance, observability, production_readiness |
| `stats` | Raw counts per pattern |
| `derived_rules` | `category`, `rule`, `evidence`, `confidence`, and sometimes `type` (`violation` or `shadow_rule`) |

`confidence` is HIGH, MEDIUM, or EMERGING. The cutoff differs per rule (most HIGH rules need over 85% consistency, some over 70%), so read `evidence`, not the label alone. The patterns are regex counts: open a few matching files before you state a rule as the project's convention.
