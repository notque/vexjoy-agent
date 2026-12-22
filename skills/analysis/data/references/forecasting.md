# Forecasting and Ratings

Not for betting or staking advice.

The method outline follows the MIT-licensed course [WalrusQuant/sports-modeling-course](https://github.com/WalrusQuant/sports-modeling-course); no data or code is copied. These rules fix two weak spots in it: its walk-forward used whole-season constants, which leaks future data, and its calibration bins had no intervals.

## Hard rules

- **Walk forward**: every input to a prediction at time t comes from data before t. Rows that share a time value never see each other's outcomes. Name any exception in the report.
- **Score probabilities, not picks**: use log loss and Brier. Accuracy rewards a model that says 51% for everything.
- **Beat the running baseline**: compare with a coin flip, the running base rate, and the uniform 1/k forecast when an event has more than two entrants. The in-sample base rate uses future outcomes, so report it only as a labelled ceiling.
- **Read calibration with intervals**: read a bin only with its Wilson 95% interval. Flag bins under 30 rows as thin.
- **A replay is not a forecast**: a season simulated with ratings fit on that same season measures fit. A forecast freezes ratings at t and simulates only later events.
- **Seed every simulation**: report the seed, the run count, and a check with a second seed.

Load [forecasting/backtesting-and-scoring.md](forecasting/backtesting-and-scoring.md) before you build or score a backtest: leakage checklist, baselines, model comparison, and `forecast-score.py`.
