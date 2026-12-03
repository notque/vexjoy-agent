# Simulation Reference

> **Scope**: seeded Monte Carlo replays of a season, schedule, or event card; percentile bands; title, playoff, and record probabilities; seed stability; replay count; in-sample replay versus forecast.
> **Applies to**: team schedules and individual-competitor cards, including events with three or more entrants.

Simulation turns per-event probabilities into answers about totals: final records, standings, titles, and how often an upset run happens. It adds no skill. The output is only as good as the probabilities that feed it, so score those first (`backtesting-and-scoring.md`).

## Pattern table

| Question | Simulate | Report |
|---|---|---|
| Final record for each competitor | Remaining events | p10, p50, p90 of wins |
| Chance to make playoffs or win a title | Remaining events plus tiebreakers and bracket | Probability with Monte Carlo error |
| How surprising was a season | Whole season from preseason ratings | Where the real result falls in the replay distribution |
| Card outcomes | Each match on the card | Per-entrant win chance, chance of N favourites winning |

## Forecast versus in-sample replay

| Run | Ratings used | What it measures |
|---|---|---|
| Forecast at time t | Frozen at t (or updated only inside each replay from simulated results) | What to expect from here |
| In-sample replay | Fit on the whole season being replayed | How well the model fits; not a forecast |

An in-sample replay looks sharp because the ratings already saw the results. Label it "replay" in the report, and never quote its title odds as a forecast.

## Core loop

```python
import random
from collections import Counter

def simulate(schedule, ratings, prob, n_runs=10_000, seed=20261203, hot=False, k=20.0):
    """schedule: list of events, each a list of entrant ids (2 or more).
    prob(ratings, entrants) -> list of win chances summing to 1.
    hot=True updates ratings inside each run from simulated results."""
    rng = random.Random(seed)
    wins = {c: [] for c in ratings}
    for _ in range(n_runs):
        r = dict(ratings)
        tally = Counter()
        for entrants in schedule:
            p = prob(r, entrants)
            winner = rng.choices(entrants, weights=p, k=1)[0]
            tally[winner] += 1
            if hot:
                r = apply_update(r, entrants, winner, k)
        for c in ratings:
            wins[c].append(tally[c])
    return wins
```

- Use one `random.Random(seed)` instance. Never call the module-level `random` functions; other code can reseed them.
- `hot=True` lets a simulated upset raise the winner's rating for later events in that run. It widens the bands and is usually more honest for long horizons. State which mode you used.
- Ties: when ties are possible, draw them with their own probability and score them as 0.5 in standings.
- Tiebreakers: code the real rules. When they need data you do not simulate, break ties with the seeded `rng` and say so.

## Percentile bands

```python
def percentile(values, q):
    s = sorted(values)
    i = min(len(s) - 1, max(0, round(q * (len(s) - 1))))
    return s[i]

for c, w in wins.items():
    print(c, percentile(w, 0.10), percentile(w, 0.50), percentile(w, 0.90))
```

- Report p10 to p90 as the band. Do not call it a confidence interval for the competitor's true strength; it is the spread of simulated outcomes given the forecast.
- For an event probability `q` (title, playoff spot), the Monte Carlo standard error is `sqrt(q * (1 - q) / n_runs)`.

## Replay count and seed stability

| Runs | Worst-case standard error (q = 0.5) | Use |
|---|---|---|
| 1,000 | 0.016 | Quick look |
| 10,000 | 0.005 | Default report |
| 100,000 | 0.0016 | Close races, small probabilities |

Seed check: rerun with a second seed. The gap between two runs has about 1.4 times the single-run standard error, so expect each reported probability to move by less than about three standard errors. One or two misses among many probabilities is chance. Many misses, or one far outside, means too few runs or a bug that depends on order (for example, iterating an unordered set of competitors).

## Checks before reporting

| Check | Fix when it fails |
|---|---|
| Simulated mean wins per competitor match the sum of their event probabilities | Probability function or schedule mismatch |
| Total wins per run equal the number of events (minus ties) | Events dropped or double-counted |
| Every event's probabilities sum to 1 | Normalise in `prob`; score raw sums with `forecast-score.py --event-col` |
| Two seeds agree within about three standard errors | Raise `n_runs`; sort iteration order |
| Report names seed, `n_runs`, hot or frozen ratings, and ratings date | Add them |
