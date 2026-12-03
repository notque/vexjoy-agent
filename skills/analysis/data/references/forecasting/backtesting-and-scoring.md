# Backtesting and Scoring Reference

> **Scope**: walk-forward backtests, leakage checks, proper scoring rules (log loss, Brier), baselines, reading calibration, comparing two models, and running `forecast-score.py`.
> **Applies to**: any probability forecast with a known outcome: team games, individual matches, and events with three or more entrants.

A backtest answers one question: had you run this model at the time, how good would its probabilities have been? Every rule here protects that "at the time".

## Walk-forward rule

For each event at time t:

1. Build every input from data before t: ratings, league averages, venue edge, spread `sigma`, priors, and tuned parameters.
2. Write the forecast `p`.
3. Only then reveal the outcome and update the model.

Events that share a time value (same day, same week, same card) are forecast together. None of them sees another's outcome. Pick the time grain that matches when forecasts would really be made.

```python
ratings = initial_ratings()
rows = []
for t, events in group_by_time(sorted_events):      # oldest first
    for ev in events:                               # forecast the whole block first
        rows.append({"event": ev.id, "time": t, "p": forecast(ratings, ev),
                     "outcome": ev.result})
    for ev in events:                               # then update
        ratings = update(ratings, ev)
```

## Leakage checklist

Run every row before trusting a backtest. This is Gate 5 in `rigor-gates.md`.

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

## Proper scoring rules

A proper scoring rule is best in expectation when you report your true belief. Log loss and Brier are proper; accuracy is not.

| Rule | Binary formula | Event formula (k entrants) | Reading |
|---|---|---|---|
| Log loss | `-(y ln p + (1 - y) ln(1 - p))` | `-ln p_winner` | Lower is better. Coin flip = `ln 2` = 0.693. Punishes confident misses hard |
| Brier | `(p - y)**2` | `sum_i (p_i - y_i)**2`, range 0 to 2 | Lower is better. Coin flip = 0.25. Bounded, so one miss cannot dominate |
| Brier skill | `1 - Brier / Brier_baseline` | Same against uniform | Above 0 beats the baseline |

- Clip `p` to `[clip, 1 - clip]` for log loss only. A single `p = 0` on a loss gives infinite log loss; the scorer reports how many rows it clipped.
- Report both rules. They usually agree; when they disagree, look for a few very confident misses (log loss worse) or many mild misses (Brier worse).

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

Score both on the same events. Take the per-event difference in log loss, then its mean and 95% interval (mean plus or minus 1.96 standard errors). An interval that spans zero means no detectable difference. Check the difference within each season (`--group-col season`): a win in one season and a loss in the rest is not a better model.

Scale matters: a log loss gap of 0.005 often needs thousands of events to separate from noise. A single season of a few hundred events rarely settles a close comparison.

## Reading calibration

Calibration asks: of the events forecast near 70%, did about 70% happen?

| Pattern | Meaning | Fix |
|---|---|---|
| Observed below mean p in high bins, above it in low bins | Overconfident | Lower K, widen `sigma`, add shrinkage |
| Observed above mean p in high bins, below it in low bins | Underconfident | Raise K or narrow `sigma` |
| One bin off, CI covers the diagonal | Noise | No change |
| Bin marked thin (n < 30) | Too few rows to read | Use fewer bins, or pool seasons |

- Read each bin with its Wilson 95% interval. A bin is off only when its interval misses the mean p.
- Expected calibration error (ECE) is the row-weighted mean gap between observed rate and mean p. Use it to compare models on the same data, not as an absolute grade.
- In event mode, entrant rows inside one event are not independent (their probabilities sum to 1 and only one wins). Treat their bin intervals as approximate.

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
