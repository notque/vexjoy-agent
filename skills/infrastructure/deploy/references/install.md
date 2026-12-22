# Toolkit install check

Use after cloning the repo, after an update, or when something seems broken (hooks not firing, missing commands). The `/install` command covers planning, applying, and undoing an install with the `vexinstall` engine.

## 1. Diagnose

Run both. In a checkout that is not installed yet, run them from `scripts/`.

```bash
python3 ~/.claude/scripts/install-doctor.py check
python3 ~/.claude/scripts/toolkit-health.py --json
```

Show the doctor output as it is; it is already formatted for reading. `toolkit-health.py` covers runtime state the doctor does not: hook crashes, hook denials, stale memory files, state files, and the ADR backlog. It exits 1 when `has_warnings` is true. List its `flags` as warnings, not as a failed setup. A hook denial is a hook doing its job, so report the count as information.

## 2. Fix

Each fix changes the user's setup, so show it and let them choose.

| Result | Fix |
|--------|-----|
| `~/.claude` or components missing, hooks not configured, skill drift, broken links | `./install.sh --dry-run`, then `./install.sh` from the toolkit checkout |
| Python packages missing | `pip install -r requirements.txt` from the checkout |
| Python too old | Install Python 3.10 or later, or set `VEXJOY_PYTHON` |

`--sync`, `--force`, `--no-force`, and `--per-item` are deprecated; do not suggest them. Run the doctor again after each fix. Gate: all checks pass.

## 3. Report

- Installed counts from `python3 ~/.claude/scripts/install-doctor.py inventory`. Never quote counts from memory or docs.
- MCP servers from `python3 ~/.claude/scripts/mcp-registry.py list`, with the install command for each missing one.
- For a new user: `/do <request>` routes any task, `/install` repeats this check, and `docs/QUICKSTART.md` has the overview.
