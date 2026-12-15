# Efficiency telemetry for skill and prompt edits

Use this guide when you judge a skill, prompt, or routing change. Pass rate says whether the change works. Tokens and turns say what it costs. Judge on both: a change that holds accuracy and costs more is a regression in cost, and it ships only with a stated reason.

## Metrics

`scripts/lib/efficiency.py` reads one transcript and returns these values. A value the format cannot supply is `null` with a reason code, never 0, so medians keep their true sample size.

| Metric | Meaning |
|---|---|
| `turn_count` | Model generations: one per assistant API response |
| `user_turn_count` | Human prompts that started work (`claude -p` counts as 1) |
| `tool_call_count` | Tool calls the model issued |
| `input_tokens` | Fresh, uncached input |
| `output_tokens` | Output, including reasoning output where the runtime counts it there |
| `cache_read_tokens`, `cache_write_tokens` | Prompt-cache reads and writes |
| `total_tokens` | `input + cache_read + cache_write + output` |
| `cache_read_ratio` | `cache_read / (input + cache_read + cache_write)` |
| `cost_usd` | Only when the runtime reports it (Claude `result` rows) |
| `changed_files`, `tokens_per_changed_file` | Given by the caller or counted from git |

## Runtime coverage

| Runtime | File | Turns | Tools | Tokens and cache | Cost |
|---|---|---|---|---|---|
| Claude Code | session JSONL, `claude -p` stream-json or json | yes | yes (stream); unknown for a bare `json` result | yes; deduplicated by `message.id` | stream and json results |
| Codex | rollout JSONL | distinct cumulative `token_count` totals | `function_call`, `custom_tool_call`, `local_shell_call` | last cumulative total; cached input split out of `input_tokens` | unknown |
| Antigravity | brain `transcript.jsonl` | usage rows | unknown (`format_has_no_tool_rows`) | yes | unknown |
| Other (Gemini CLI, unknown) | any | unknown (`unrecognized_transcript_format`) | unknown | unknown | unknown |

## Where the numbers land

- `scripts/trajectory-ab-test.py run` stores `efficiency` on each raw row (kept out of `blind-result.json`), and `score` adds an `efficiency` block: per-arm medians, relative deltas, and a verdict. The promotion gate is unchanged; the verdict is advisory.
- `skills/meta/toolkit/scripts/skill-creator/run_eval.py` writes `efficiency` into `timing.json`; `aggregate_benchmark.py` adds an `efficiency` block and an "Efficiency (advisory)" table to `benchmark.md`.
- `python3 scripts/efficiency-report.py extract <transcript> --record` appends one `telemetry_runs` row to learning.db (schema v19 columns: `turn_count`, `tool_call_count`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_read_ratio`, `changed_files`, `cost_usd`, `runtime`). Rows written before v19 read back with these columns `NULL`. Set `CLAUDE_LEARNING_DIR` to write to a test DB.
- A session summary is the same command on a session JSONL: `python3 scripts/efficiency-report.py extract ~/.claude/projects/<project>/<session>.jsonl`.

## Judging rule

Run `python3 scripts/efficiency-report.py compare --baseline base.json --candidate cand.json`. Each file is a JSON list or JSONL of rows with `passed` (a bool, or a 0-1 fraction for rubric grades) and either `metrics` or `transcript` (a path). The first matching verdict wins:

| Verdict | Condition | Action |
|---|---|---|
| `regressed` | pass rate fell | Reject the change |
| `improved` | pass rate rose | Ship; report the token and turn deltas next to the pass-rate gain |
| `cost_up_no_gain` | pass rate flat, tokens or turns up more than 10% | Cut the added text or steps, rerun; ship only with a stated reason |
| `cheaper` | pass rate flat, tokens or turns down more than 10% | Ship |
| `neutral` | pass rate flat, cost within 10% | Ship when the change has another purpose |
| `insufficient_data` | an arm has no graded rows | Grade the runs first |

`--threshold 0.05` tightens the cost band. `--strict` exits 1 on `regressed` and `cost_up_no_gain`, for use in a gate script.

Report both numbers. Example row for a PR body: `pass 6/8 -> 6/8, median tokens 41.2k -> 58.0k (+41%), turns 22 -> 31 (+41%): cost_up_no_gain`.

## Limits

- Medians from fewer than 3 runs per arm move with noise; say so in the report.
- Codex and Antigravity report no cost. Compare tokens there, not dollars.
- `tokens_per_changed_file` rewards edits that touch more files; use it to compare arms on the same task only.
