# Headless Cron Creator

Create a recurring headless Claude Code job: a wrapper script plus a crontab entry.

- Change the crontab only through `crontab-manager.py`. It writes a temp file and backs up to `~/.claude/crontab-backups/` first. Never pipe to `crontab -`: a pipe that fails midway wipes the whole crontab.
- Do not use the `CronCreate` tool for a lasting job. It ends with the session and expires after 7 days.
- Never use `--dangerously-skip-permissions` (`--permission-mode auto` is enough) or `--bare` (it breaks OAuth and keychain auth).

## 1. Parse

| Parameter | Default |
|---|---|
| name (kebab-case; also the crontab tag), prompt, schedule | required |
| workdir | current directory |
| budget, USD per run | `2.00` |
| allowed-tools | `Bash Read` |
| logdir | `{workdir}/cron-logs/{name}` |

Use off-minutes (7, 23, 47) instead of `:00` and `:30`, when every other job fires: "every 12 hours" is `7 */12 * * *`.

## 2. Generate

```bash
python3 ~/.claude/scripts/crontab-manager.py generate-wrapper \
  --name "{name}" --prompt "{prompt}" --schedule "{schedule}" \
  --workdir "{workdir}" --budget "{budget}" --allowed-tools "{allowed_tools}"
```

It writes `{workdir}/scripts/{name}-cron.sh` with the absolute path to `claude`, because cron has a minimal PATH. To change a wrapper, regenerate it with `--force`; do not edit it by hand.

Read the generated script. It must keep `flock`, `--max-budget-usd`, `--no-session-persistence`, `--allowedTools`, the per-run log through `tee`, and the exit code from `PIPESTATUS[0]`. Then run `bash -n` on it.

Without `--execute` the wrapper still starts Claude and spends budget. It only adds an instruction to the prompt not to act, so it is not a sandbox.

## 3. Install

1. Show the entry with `--dry-run`:

   ```bash
   python3 ~/.claude/scripts/crontab-manager.py add --tag "{name}" --schedule "{schedule}" \
     --command "{absolute_script_path} --execute >> {logdir}/cron.log 2>&1" --dry-run
   ```

2. Ask the user to confirm. Never install without explicit approval.
3. Run the same command without `--dry-run`, then `crontab-manager.py verify --tag "{name}"`.

Each entry carries a `# claude-cron: <tag>` marker, so the script touches only its own lines. For "tag already exists", remove that tag first or pick another name.

## 4. Report

Give the script path, schedule, log directory, budget, tag, and the management commands: `crontab-manager.py list`, `verify --tag {name}`, `remove --tag {name}`.
