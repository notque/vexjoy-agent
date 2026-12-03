# Forecasting and Ratings Reference

> **Scope**: rating systems (Elo, Glicko-2, points models), turning a rating gap into a win probability, shrinkage, walk-forward backtests, proper scoring (log loss, Brier), calibration, and seeded Monte Carlo season or card simulation. Sport-agnostic: team-vs-team games and individual competitors, including events with three or more entrants.
> **Not here**: general metric analysis and A/B tests (Mode A); betting or staking advice; data pipelines that feed ratings (`data.md`).

Credit: the method outline follows the MIT-licensed course [WalrusQuant/sports-modeling-course](https://github.com/WalrusQuant/sports-modeling-course). No data or code is copied. This reference fixes two of its weak spots: its walk-forward used whole-season constants (lookahead leakage), and its calibration bins had no confidence intervals.

## Hard rules

- **Walk forward**: every input to a prediction at time t comes from data before t. Rows that share a time value never see each other's outcomes. Name any exception in the report. This is Gate 5 in `rigor-gates.md`.
- **Score probabilities, not picks**: use log loss and Brier. Accuracy ignores confidence and rewards a model that says 51% for everything.
- **Beat the running baseline**: compare against coin flip, running base rate, and for multi-entrant events the uniform 1/k forecast. The in-sample base rate uses future outcomes; report it only as a labelled ceiling.
- **Calibration needs intervals**: read a bin only with its Wilson 95% interval. Flag bins under 30 rows as thin.
- **Replay is not forecast**: a season simulated with ratings fit on that same season measures fit. A forecast freezes ratings at t and simulates only events after t.
- **Seed every simulation**: report the seed, replay count, and a second-seed check.

## Reference loading table

| Signal | Load | Why |
|---|---|---|
| Elo, Glicko-2, rating gap to probability, venue advantage, margin of victory, multi-entrant ratings, points model, shrinkage, situational effects, tuning K or scale | [forecasting/ratings-and-probability.md](forecasting/ratings-and-probability.md) | Build the rating model |
| Walk-forward backtest, leakage checklist, log loss, Brier, baselines, calibration, comparing two models, `forecast-score.py` commands | [forecasting/backtesting-and-scoring.md](forecasting/backtesting-and-scoring.md) | Score it honestly |
| Monte Carlo season or card simulation, percentile bands, seed stability, replay count | [forecasting/simulation.md](forecasting/simulation.md) | Turn probabilities into standings and title odds |
