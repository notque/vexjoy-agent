# Ratings and Probability Reference

> **Scope**: turning a rating gap into a win probability, Elo and its variants, Glicko-2, points (offense and defense) models, shrinkage toward a league mean, situational effects, and tuning by walk-forward log loss.
> **Applies to**: any contest with a winner. "Competitor" means a team or an individual. "Event" means a game, match, or bout.

Pick the simplest model that beats the baselines in a walk-forward backtest (`backtesting-and-scoring.md`). Elo with a tuned K and venue edge is the default starting point.

## Pattern table

| Situation | Model | Output |
|---|---|---|
| Win or loss only, steady schedule | Elo | p(win) per event |
| Irregular schedules, long layoffs, new entrants | Glicko-2 | p(win) plus rating uncertainty (RD) |
| Scores recorded (points, goals, runs) | Points model | Expected margin, total, and p(win) |
| Three or more entrants, one winner | Multi-entrant Elo with softmax | p(win) per entrant, summing to 1 |
| Small samples (early season, few events per competitor) | Any model plus shrinkage | Ratings pulled toward the league mean |

---

## Rating gap to probability

Two standard curves map a gap `d = R_a - R_b + H` (H is the venue edge) to the chance that A wins.

| Curve | Formula | Scale parameter |
|---|---|---|
| Logistic (Elo) | `p = 1 / (1 + 10 ** (-d / s))` | `s`: gap that gives 10:1 odds. Elo convention `s = 400` |
| Normal | `p = Phi(d / sigma)` | `sigma`: standard deviation of the margin, in rating units |

Use the normal curve when ratings are in points of margin (a points model): `sigma` is the spread of actual margin around predicted margin, measured on past events. Use the logistic curve for Elo-style ratings. The two curves agree closely between 0.2 and 0.8.

```python
import math
from statistics import NormalDist

def p_logistic(gap: float, scale: float = 400.0) -> float:
    return 1.0 / (1.0 + 10.0 ** (-gap / scale))

def p_normal(margin: float, sigma: float) -> float:
    return NormalDist().cdf(margin / sigma)
```

## Elo

```python
def elo_update(r_a: float, r_b: float, result_a: float, k: float = 20.0,
               venue_edge: float = 0.0, scale: float = 400.0) -> tuple[float, float]:
    """result_a: 1 win, 0 loss, 0.5 tie. venue_edge in rating points for A."""
    expected_a = p_logistic(r_a - r_b + venue_edge, scale)
    delta = k * (result_a - expected_a)
    return r_a + delta, r_b - delta
```

| Parameter | Role | Starting range | Tune by |
|---|---|---|---|
| K | Update size | 10 to 40 | Walk-forward log loss grid |
| Scale `s` | Gap for 10:1 odds | 400 (fixed by convention; tune K instead) | Leave fixed unless comparing systems |
| Venue edge H | Home, crowd, or familiar-venue bump | 0 to 100 points | Walk-forward log loss, or the prior-season venue win rate converted to points |
| Season regression | Pull toward the mean between seasons | 1/4 to 1/2 of the way | Walk-forward log loss on season openers |
| New-entrant rating | Start value | League mean, or below it for unknown debutants | Compare debut-event log loss |

- **Ties** score 0.5 for both sides. When ties are common, report tie rate separately; the binary scorer excludes them.
- **Venue edge** goes inside the expected-score calculation only. Never add it to the stored rating: the rating describes the competitor, not where they played.
- **Zero-sum**: the winner gains what the loser drops. A check: league mean rating stays constant across updates (except for new entrants and season regression).
- **Margin-of-victory multiplier**: scale K for blowouts, damped so favourites do not inflate. A common form is `mult = ln(abs(margin) + 1) * 2.2 / (winner_gap * 0.001 + 2.2)`, where `winner_gap` is the winner's pre-event rating minus the loser's. Use it only where margins are recorded and meaningful.
- **Between-season regression**: `r_new = mean + (1 - f) * (r_old - mean)` with `f` the fraction pulled back. Roster turnover, retirements, and long breaks argue for a larger `f`.

## Multi-entrant events

For a triple threat, four-way, battle royale, or race with one winner, give each entrant a strength `10 ** (R_i / s)` and take the softmax. With two entrants this reduces to the logistic Elo curve.

```python
def win_probs(ratings: list[float], scale: float = 400.0) -> list[float]:
    strengths = [10.0 ** (r / scale) for r in ratings]
    total = sum(strengths)
    return [x / total for x in strengths]

def multi_update(ratings: list[float], winner: int, k: float = 20.0,
                 scale: float = 400.0) -> list[float]:
    """Winner-only result: the winner beat every other entrant once."""
    n = len(ratings)
    new = list(ratings)
    for j in range(n):
        if j == winner:
            continue
        e = p_logistic(ratings[winner] - ratings[j], scale)
        delta = (k / (n - 1)) * (1.0 - e)
        new[winner] += delta
        new[j] -= delta
    return new
```

- Divide K by `n - 1` so a win in a large field does not swing ratings more than a one-on-one win. Tune this choice like any other.
- Record only what the result tells you. In a winner-only result, losers did not beat each other. When full finishing order exists (eliminations, places), update every pair by order instead.
- Score these forecasts in event mode (`--event-col`): one row per entrant, outcome 1 for the winner.

## Glicko-2

Glicko-2 tracks a rating `r`, a rating deviation RD (uncertainty), and a volatility `sigma`. Defaults: `r = 1500`, `RD = 350`, `sigma = 0.06`, system constant `tau` between 0.3 and 1.2.

| Behaviour | Why it helps |
|---|---|
| RD grows each rating period a competitor sits out: `phi' = sqrt(phi**2 + sigma**2)` on the internal scale | Layoffs, injuries, and sporadic schedules widen uncertainty instead of freezing a stale rating |
| High-RD opponents move your rating less | A result against an unknown tells you less |
| Expected score uses `g(phi) = 1 / sqrt(1 + 3 * phi**2 / pi**2)` on the opponent's RD | Probabilities pull toward 0.5 when the opponent is uncertain |

- A rating period should hold several events per competitor. One event per period makes Glicko-2 behave like Elo with extra noise.
- Use Glicko-2 when appearance gaps vary widely between competitors. With a fixed weekly schedule, tuned Elo often scores the same.
- Compare it to Elo with the same walk-forward split and scorer; keep it only if log loss improves beyond the paired-difference noise.

## Points model (offense and defense)

Where events record scores, model each side's expected points:

```
pts_a = league_avg + off_a - def_b + H / 2
pts_b = league_avg + off_b - def_a - H / 2
margin = pts_a - pts_b      total = pts_a + pts_b
p(A wins) = Phi(margin / sigma)
```

- Fit `off` and `def` on past events only, with ridge or shrinkage so a team with three games does not get an extreme rating.
- Estimate `sigma` from past residuals of margin. Re-estimate it walk-forward; a full-data `sigma` is a whole-season constant and leaks.
- Contests without scores (pure win or loss outcomes) use Elo or a paired-comparison model instead.

## Shrinkage toward a prior

Small samples overstate differences. Pull each record toward the league mean `m` with prior strength `n0` (imaginary events):

```
shrunk = (n0 * m + wins) / (n0 + events)
```

With `m = 0.5` and `n0 = 2a` this is the beta-prior form `(a + w) / (2a + w + l)`.

| Way to pick `n0` | Formula or method | Note |
|---|---|---|
| Method of moments | `n0 = m * (1 - m) / var_true - 1`, where `var_true = var_observed - m * (1 - m) / n` | Needs many competitors with similar `n`; use prior seasons |
| Walk-forward log loss | Grid over `n0`, score next-event forecasts | Preferred; tune on earlier seasons only |

Apply the same idea to ratings: start new entrants at the mean and let K or RD do the shrinking.

## Situational effects

Add situational terms as rating-point adjustments inside the expected score, like the venue edge.

| Effect | Typical feature | Confounder to check |
|---|---|---|
| Rest gap | Days since last event, rest difference between sides | Schedule makers give rest around strong opponents or marquee events |
| Travel | Distance or time zones crossed | Travel correlates with venue edge; fit both together |
| Short turnaround | Second event in a short window | Depth of roster or card position |
| Event importance | Title on the line, playoff, headline slot | Selection: who gets these slots is not random |
| Return from layoff | Events since return | Injury severity is unobserved |

- Fit each effect on past data only and report it with an interval. A rest effect of 0.5 points with an interval spanning zero is noise.
- When outcomes are decided by people (judges, officials, or bookers in scripted contests), the model forecasts those decisions. Features like title status or storyline position can carry real signal; treat them like any other input and apply the leakage rules to when they became public.

## Tuning

Tune K, venue edge, scale, season regression, and `n0` by walk-forward log loss:

1. Split time: tuning seasons (oldest), then a holdout (newest).
2. For each grid point, run ratings forward through the tuning seasons, scoring each event before updating.
3. Pick the grid point with the lowest log loss. Prefer a flat region over a sharp minimum.
4. Run once on the holdout with the chosen values. Report the holdout score; the tuning score is optimistic.

| Signal | Fix |
|---|---|
| Best K at the grid edge | Widen the grid |
| Holdout log loss far above tuning log loss | Too many tuned parameters or leakage; cut parameters and rerun the Gate 5 checklist |
| Venue edge drifts by season | Fit it per season walk-forward, not once on all data |
| Model beats coin but not running base rate | The ratings add nothing beyond the base rate; check update order and leakage |
