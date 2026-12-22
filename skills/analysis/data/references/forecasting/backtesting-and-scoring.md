# Backtesting and Scoring

Forecast every event in a time block (day, week, or card) before you update ratings with any result from that block. Pick the block that matches when forecasts would really be made.

## Leakage checklist

Run every row before you trust a backtest.

| Leak | How it shows up | Fix |
|---|---|---|
| Whole-season constants | League average, venue edge, or `sigma` computed from the full dataset, then used for early events | Compute each constant from events before t, or fix it from prior seasons |
| Priors fit on the test period | Shrinkage strength `n0` or the season-regression fraction estimated on the seasons being scored | Estimate priors on earlier seasons only |
| Tuned on the scored data | K, scale, or venue edge chosen by the same log loss you report | Tune on older seasons; report a holdout run once |
| Update before forecast | Rating updated with the event's result, then used to forecast that event | Forecast the time block, then update |
| Same-time peeking | Early-in-the-day results feed later events in the same block | Treat the block as simultaneous, or use exact start times |
| Roster or card information | Lineups, injuries, final cards, or title changes published after the forecast time | Timestamp each input; keep only what was public at forecast time |
| Revised results | Overturned results, reclassified outcomes, or corrected scores used in their final form | Use the result as known at the time, or note the revision |
| Duplicate rows | Each game stored twice (once per side), scored twice in binary mode | Score one row per game in binary mode, or use event mode with one row per entrant |
| Market lines as inputs | Closing odds set after news the model should not have | Use lines from the forecast time, or none |

## Baselines

| Baseline | Forecast | Fair? |
|---|---|---|
| Coin flip | 0.5 | Yes |
| Running base rate | `(wins before + 1) / (rows before + 2)`, sorted by time | Yes: uses only the past |
| In-sample base rate | Share of 1s over all rows | No: uses future outcomes. A labelled ceiling for any constant forecast |
| Uniform (event mode) | `1/k` for each of k entrants | Yes |
| Venue-only | Prior seasons' venue win rate | Yes, if fit on earlier seasons |
| Last-season record, shrunk | Prior-season win rate with shrinkage | Yes |

A model must beat the running base rate and, once you have one, a plain tuned Elo. Beating only the coin flip proves nothing when one side wins 57% of the time.

## Comparing two models

Score both on the same events. Take the per-event difference in log loss, then its mean and 95% interval. An interval that spans zero means no detectable difference. Check each season too (`--group-col season`): a win in one season and a loss in the rest is not a better model. A log loss gap of 0.005 often needs thousands of events to separate from noise.

## Reading calibration

- A bin is off only when its Wilson interval misses the mean p.
- Observed below mean p in high bins and above it in low bins means overconfident: lower K, widen `sigma`, or add shrinkage. The reverse means underconfident.
- Expected calibration error compares models on the same data. It is not an absolute grade.
- In event mode, entrant rows in one event are not independent, so treat bin intervals as approximate.

## Running `forecast-score.py`

Input: CSV or JSONL. One row per forecast (binary mode) or one row per entrant (event mode). Exit 0 scored, 2 bad input.

```bash
# Binary: p = chance the first-listed side wins, outcome 1 if it did
python3 ~/.claude/skills/data/scripts/forecast-score.py forecasts.csv

# Add the running base-rate baseline and a per-season breakdown
python3 ~/.claude/skills/data/scripts/forecast-score.py forecasts.csv --time-col week --group-col season

# Custom column names, 5 bins, machine-readable output
python3 ~/.claude/skills/data/scripts/forecast-score.py games.csv --prob-col home_p --outcome-col home_won --bins 5 --json

# Event mode: one row per entrant, outcome 1 for the winner; rescale sums that drift from 1
python3 ~/.claude/skills/data/scripts/forecast-score.py card.jsonl --event-col match_id --normalize
```

| Behaviour | Detail |
|---|---|
| Excluded rows (binary) | Counted by reason: `missing_prob`, `bad_prob`, `prob_out_of_range`, `tie` (outcome 0.5), `bad_outcome`, `missing_outcome`, `missing_time` |
| Excluded events (event mode) | `bad_row` (any entrant with a missing or invalid p or outcome), `fewer_than_two_entrants`, `no_winner`, `multiple_winners`, `zero_probability_sum` (with `--normalize`). Rows with no event id count under `excluded_rows` as `missing_event` |
| Probability sums (event mode) | Events whose p sum is off 1 by more than 0.02 are counted and warned. Without `--normalize` they are scored as given; with it, every event is rescaled to sum to 1 |
| Time ordering | Numeric when every time value parses as a number, else string order (ISO dates sort correctly) |
| Groups in event mode | One group per event, from its first row; mixed values are warned |
| Degenerate data | Skill scores print `n/a` (JSON `null`) when the baseline Brier is 0 |

Paste the text output into the report with the row counts and exclusions. Every number in the conclusion traces to that output.
