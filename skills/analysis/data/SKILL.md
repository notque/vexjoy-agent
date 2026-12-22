---
name: data
description: "Data analysis tied to a decision, and forecasting: ratings, win probabilities, walk-forward backtests, and forecast scoring."
user-invocable: true
argument-hint: "<dataset>"
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
  - Task
  - Agent
routing:
  triggers:
    - "analyze data"
    - "data analysis"
    - "CSV"
    - "dataset"
    - "metrics"
    - "trend"
    - "cohort"
    - "A/B test"
    - "statistical"
    - "distribution"
    - "correlation"
    - "KPI"
    - "funnel"
    - "experiment results"
    - "data insights"
    - "statistical analysis"
    - "CSV analysis"
    - "explore dataset"
    # forecasting and ratings
    - "Elo"
    - "Glicko"
    - "rating system"
    - "power rankings"
    - "win probability"
    - "log loss"
    - "Brier score"
    - "calibration"
    - "backtest"
    - "Monte Carlo simulation"
    - "season simulation"
  not_for: "code review (use review); pipelines, database schemas, queries, or ORM code; monitoring and alerting metrics; general Python features or debugging (use programming)"
  pairs_with:
    - workflow
    - assessment
    - programming
  complexity: medium
  category: analysis
---

# Data Skill

| Signal | Mode |
|--------|------|
| Analyze data, CSV, metrics, A/B test, trend, KPI, funnel, distribution | A. Data Analysis |
| Elo, Glicko, power rankings, win probability, log loss, Brier, calibration, backtest, season simulation | B. Forecasting and Ratings |

A result over zero rows is "no data", not "no findings".

## A. Data Analysis

Start from the decision, not the data. Each phase saves one file; later phases read it.

| Phase | Do | Save |
|---|---|---|
| 1. Frame | Name the decision, the options, the default if nobody runs the analysis, and the evidence that would change that default. With no decision, ask what would change; if the request is exploratory, make no causal claims | `analysis-frame.md` |
| 2. Define | Before loading data, fix each metric's formula, population, time window, and segments | `metric-definitions.md` |
| 3. Extract | Profile the data and record its limits. Do not interpret yet | `data-quality-report.md` |
| 4. Analyze | Compute the Phase 2 definitions and apply the rules below | `analysis-results.md` |
| 5. Conclude | Lead with the answer to the decision, then evidence, limits, and what more data would settle it | `analysis-report.md` |

Rules:

- If the data makes a definition unworkable, go back to Phase 2, change it, and record the change. At most two revisions.
- Report intervals, not bare point estimates. Use Wilson intervals for proportions.
- Compare groups only over the same time window and population. Name confounders and check survivorship.
- With 6 or more comparisons, use a threshold of 0.05/N and report every segment tested.
- State the base rate with the effect: "2.1% to 2.3%", not "+10%".
- Merge or drop segments under 30 rows, or keep them and say so.
- A wide interval on the main metric is the finding: the data does not support a confident decision.

## B. Forecasting and Ratings

Load `references/forecasting.md` first. An event may have two or more entrants.

1. **Frame**: name the decision, what the forecast replaces today, and the smallest improvement over the baseline that would change the decision.
2. **Define**: before looking at results, fix the target, how ties count, and when each forecast would really be made. The target is binary (`p` = the first-listed side wins) or event (`p` per entrant, one winner). Split by time: tuning seasons first, holdout last.
3. **Build**: forecast each time block, then update. Tune K, venue edge, and priors on the tuning seasons only. Write one row per forecast (or per entrant) with time, `p`, and outcome. Pass the leakage checklist in `references/forecasting/backtesting-and-scoring.md`.
4. **Score**: run the scorer against the baselines.

   ```bash
   python3 ~/.claude/skills/data/scripts/forecast-score.py forecasts.csv --time-col week --group-col season
   python3 ~/.claude/skills/data/scripts/forecast-score.py card.csv --event-col match_id --json
   ```

   Gate: the model beats the fair baseline on the holdout, or the report says it does not.
5. **Report**: holdout log loss and Brier against baselines, then calibration bins with intervals, then per-group results. State the sample size, any leakage exception, which results are in-sample replays, and the simulation seed and run count.
