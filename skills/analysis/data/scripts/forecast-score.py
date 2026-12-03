#!/usr/bin/env python3
"""Score probability forecasts: log loss, Brier, baselines, and calibration.

Works for any sport or contest. Two input shapes:

- Binary mode (default): one row per forecast. `p` is the chance the outcome
  is 1 (for example, the home team or the first-listed competitor wins).
- Event mode (`--event-col`): one row per entrant in an event (a game, a
  match, a multi-person bout). `p` is that entrant's chance to win; `outcome`
  is 1 for the winner and 0 for everyone else.

Input is CSV (read as utf-8-sig) or JSONL, picked by file extension (`.jsonl`,
`.ndjson`, `.json`) or by a first character of `{`.

Binary baselines: coin flip (0.5), in-sample base rate (uses every outcome, so
it is a ceiling for a constant forecast, not a fair forecast), and running
base rate (needs `--time-col`). The running rate predicts
(wins before + 1) / (rows before + 2), so it starts at 0.5. Rows that share a
time value never see each other's outcomes. Time values sort as numbers when
every value parses as one, else as strings (ISO dates sort correctly).

Event baselines: uniform 1/k per event of k entrants. Multiclass Brier sums
(p - outcome)^2 over the entrants in an event (range 0 to 2).

Clipping to [clip, 1 - clip] applies to log loss only, for forecasts and
baselines alike. Brier and calibration use the raw probability.

Usage:
    python3 forecast-score.py forecasts.csv
    python3 forecast-score.py forecasts.csv --time-col week --group-col season
    python3 forecast-score.py card.jsonl --event-col match_id --normalize --json

Exit codes: 0 scored, 2 bad input (message on stderr).
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

Z95 = 1.96
THIN_BIN = 30
SUM_TOLERANCE = 0.02
MISSING_GROUP = "(missing)"


class InputError(Exception):
    """Bad input: the CLI prints the message and exits 2."""


# --- loading -----------------------------------------------------------------


def _is_jsonl(path: Path, text: str) -> bool:
    if path.suffix.lower() in {".jsonl", ".ndjson", ".json"}:
        return True
    if path.suffix.lower() == ".csv":
        return False
    return text.lstrip().startswith("{")


def load_rows(path: Path) -> tuple[list[dict[str, Any]], set[str]]:
    """Return the rows and the set of column names seen."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise InputError(f"input file not found: {path}") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise InputError(f"cannot read {path}: {exc}") from exc

    rows: list[dict[str, Any]] = []
    columns: set[str] = set()
    if _is_jsonl(path, text):
        for lineno, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                raise InputError(f"{path}:{lineno}: malformed JSON line: {exc.msg}") from exc
            if not isinstance(obj, dict):
                raise InputError(f"{path}:{lineno}: each JSONL line must be an object")
            rows.append(obj)
            columns.update(obj)
    else:
        reader = csv.DictReader(text.splitlines())
        columns.update(reader.fieldnames or [])
        rows.extend(dict(r) for r in reader)
    return rows, columns


# --- parsing -----------------------------------------------------------------


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def parse_prob(value: Any) -> tuple[float | None, str | None]:
    """Return (p, None) or (None, exclusion reason)."""
    if _blank(value):
        return None, "missing_prob"
    if isinstance(value, bool):
        return None, "bad_prob"
    try:
        p = float(value)
    except (TypeError, ValueError):
        return None, "bad_prob"
    if not math.isfinite(p):
        return None, "bad_prob"
    if p < 0.0 or p > 1.0:
        return None, "prob_out_of_range"
    return p, None


def parse_outcome(value: Any) -> tuple[int | None, str | None]:
    """Return (0 or 1, None) or (None, exclusion reason). 0.5 is a tie."""
    if _blank(value):
        return None, "missing_outcome"
    if isinstance(value, bool):
        return int(value), None
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "false"}:
            return int(lowered == "true"), None
    try:
        y = float(value)
    except (TypeError, ValueError):
        return None, "bad_outcome"
    if y == 0.5:
        return None, "tie"
    if y in (0.0, 1.0):
        return int(y), None
    return None, "bad_outcome"


def _label(value: Any) -> str:
    return MISSING_GROUP if _blank(value) else str(value).strip()


# --- math --------------------------------------------------------------------


def clip(p: float, eps: float) -> float:
    return min(max(p, eps), 1.0 - eps)


def binary_log_loss(p: float, y: int, eps: float) -> float:
    q = clip(p, eps)
    return -math.log(q) if y == 1 else -math.log(1.0 - q)


def wilson(hits: int, n: int) -> tuple[float, float]:
    """Wilson score 95% interval for hits out of n (n > 0)."""
    rate = hits / n
    denom = 1.0 + Z95**2 / n
    center = (rate + Z95**2 / (2 * n)) / denom
    half = Z95 * math.sqrt(rate * (1 - rate) / n + Z95**2 / (4 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def bin_index(p: float, bins: int) -> int:
    """Equal-width bin for p. An edge value goes to the upper bin; 1.0 to the last."""
    idx = min(int(p * bins), bins - 1)
    if idx + 1 < bins and p >= (idx + 1) / bins:
        idx += 1
    elif idx > 0 and p < idx / bins:
        idx -= 1
    return idx


def calibration(pairs: list[tuple[float, int]], bins: int) -> dict[str, Any]:
    counts = [0] * bins
    p_sums = [0.0] * bins
    hits = [0] * bins
    for p, y in pairs:
        i = bin_index(p, bins)
        counts[i] += 1
        p_sums[i] += p
        hits[i] += y
    total = len(pairs)
    rows: list[dict[str, Any]] = []
    ece = 0.0
    for i in range(bins):
        n = counts[i]
        row: dict[str, Any] = {
            "lower": i / bins,
            "upper": (i + 1) / bins,
            "n": n,
            "mean_p": None,
            "observed": None,
            "ci_low": None,
            "ci_high": None,
            "thin": n < THIN_BIN,
        }
        if n:
            mean_p = p_sums[i] / n
            observed = hits[i] / n
            low, high = wilson(hits[i], n)
            row.update(mean_p=mean_p, observed=observed, ci_low=low, ci_high=high)
            ece += n / total * abs(observed - mean_p)
        rows.append(row)
    return {"bins": rows, "ece": ece}


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def _skill(score: float, reference: float) -> float | None:
    return None if reference <= 0.0 else 1.0 - score / reference


# --- binary mode -------------------------------------------------------------


@dataclass
class Forecast:
    p: float
    y: int
    group: str
    time: Any


def _time_sorter(values: list[Any]) -> Any:
    try:
        floats = [float(v) for v in values]
    except (TypeError, ValueError):
        return lambda v: str(v)
    if all(math.isfinite(f) for f in floats):
        return lambda v: float(v)
    return lambda v: str(v)


def running_base_rate(forecasts: list[Forecast], eps: float) -> dict[str, float]:
    sorter = _time_sorter([f.time for f in forecasts])
    ordered = sorted(forecasts, key=lambda f: sorter(f.time))
    wins = seen = 0
    losses: list[float] = []
    briers: list[float] = []
    i = 0
    while i < len(ordered):
        j = i
        key = sorter(ordered[i].time)
        while j < len(ordered) and sorter(ordered[j].time) == key:
            j += 1
        rate = (wins + 1) / (seen + 2)
        block = ordered[i:j]
        for f in block:
            losses.append(binary_log_loss(rate, f.y, eps))
            briers.append((rate - f.y) ** 2)
        wins += sum(f.y for f in block)
        seen += len(block)
        i = j
    return {"log_loss": _mean(losses), "brier": _mean(briers)}


def _binary_summary(forecasts: list[Forecast], eps: float) -> dict[str, Any]:
    n = len(forecasts)
    base = sum(f.y for f in forecasts) / n
    brier = _mean([(f.p - f.y) ** 2 for f in forecasts])
    return {
        "n": n,
        "log_loss": _mean([binary_log_loss(f.p, f.y, eps) for f in forecasts]),
        "brier": brier,
        "base_rate": base,
        "brier_skill_vs_base_rate": _skill(brier, base * (1 - base)),
    }


def score_binary(rows: list[dict[str, Any]], args: argparse.Namespace) -> dict[str, Any]:
    excluded: Counter[str] = Counter()
    forecasts: list[Forecast] = []
    for row in rows:
        p, why = parse_prob(row.get(args.prob_col))
        y, why_y = parse_outcome(row.get(args.outcome_col))
        reason = why or why_y
        if reason is None and args.time_col and _blank(row.get(args.time_col)):
            reason = "missing_time"
        if reason is not None or p is None or y is None:
            excluded[reason or "bad_row"] += 1
            continue
        group = _label(row.get(args.group_col)) if args.group_col else ""
        forecasts.append(Forecast(p, y, group, row.get(args.time_col) if args.time_col else None))
    if not forecasts:
        raise InputError(f"no scorable rows (excluded: {dict(excluded)})")

    eps = args.clip
    summary = _binary_summary(forecasts, eps)
    base = summary["base_rate"]
    groups: list[dict[str, Any]] = []
    if args.group_col:
        by_group: dict[str, list[Forecast]] = {}
        for f in forecasts:
            by_group.setdefault(f.group, []).append(f)
        for name in sorted(by_group):
            g = _binary_summary(by_group[name], eps)
            g["group"] = name
            g["thin"] = g["n"] < THIN_BIN
            groups.append(g)

    return {
        "mode": "binary",
        "rows_read": len(rows),
        "rows_scored": len(forecasts),
        "excluded": dict(excluded),
        "clip": eps,
        "clipped": sum(1 for f in forecasts if clip(f.p, eps) != f.p),
        "metrics": {k: summary[k] for k in ("log_loss", "brier", "base_rate", "brier_skill_vs_base_rate")},
        "baselines": {
            "coin": {"log_loss": math.log(2), "brier": 0.25},
            "base_rate_in_sample": {
                "log_loss": _mean([binary_log_loss(base, f.y, eps) for f in forecasts]),
                "brier": base * (1 - base),
            },
            "running_base_rate": running_base_rate(forecasts, eps) if args.time_col else None,
        },
        "calibration": calibration([(f.p, f.y) for f in forecasts], args.bins),
        "groups": groups,
        "warnings": [],
    }


# --- event mode --------------------------------------------------------------


@dataclass
class Event:
    probs: list[float]
    outcomes: list[int]
    group: str


def _event_scores(event: Event, eps: float) -> tuple[float, float]:
    winner = event.outcomes.index(1)
    log_loss = -math.log(clip(event.probs[winner], eps))
    brier = sum((p - y) ** 2 for p, y in zip(event.probs, event.outcomes))
    return log_loss, brier


def _event_summary(events: list[Event], eps: float) -> dict[str, Any]:
    scores = [_event_scores(e, eps) for e in events]
    log_loss = _mean([s[0] for s in scores])
    brier = _mean([s[1] for s in scores])
    uni_ll = _mean([math.log(len(e.probs)) for e in events])
    uni_brier = _mean([(len(e.probs) - 1) / len(e.probs) for e in events])
    return {
        "n": len(events),
        "log_loss": log_loss,
        "brier": brier,
        "log_loss_skill_vs_uniform": _skill(log_loss, uni_ll),
        "brier_skill_vs_uniform": _skill(brier, uni_brier),
        "mean_entrants": _mean([float(len(e.probs)) for e in events]),
        "uniform": {"log_loss": uni_ll, "brier": uni_brier},
    }


def score_events(rows: list[dict[str, Any]], args: argparse.Namespace) -> dict[str, Any]:
    excluded_rows: Counter[str] = Counter()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        key = row.get(args.event_col)
        if _blank(key):
            excluded_rows["missing_event"] += 1
            continue
        grouped.setdefault(str(key).strip(), []).append(row)

    excluded: Counter[str] = Counter()
    events: list[Event] = []
    sum_off = 0
    group_conflicts = 0
    for rows_in in grouped.values():
        parsed = [(parse_prob(r.get(args.prob_col))[0], parse_outcome(r.get(args.outcome_col))[0]) for r in rows_in]
        probs = [p for p, _ in parsed if p is not None]
        outcomes = [y for _, y in parsed if y is not None]
        if len(probs) != len(rows_in) or len(outcomes) != len(rows_in):
            excluded["bad_row"] += 1
            continue
        if len(probs) < 2:
            excluded["fewer_than_two_entrants"] += 1
            continue
        winners = sum(outcomes)
        if winners != 1:
            excluded["no_winner" if winners == 0 else "multiple_winners"] += 1
            continue
        total = sum(probs)
        if abs(total - 1.0) > SUM_TOLERANCE:
            sum_off += 1
        if args.normalize:
            if total <= 0.0:
                excluded["zero_probability_sum"] += 1
                continue
            probs = [p / total for p in probs]
        group = ""
        if args.group_col:
            group_conflicts += len({_label(r.get(args.group_col)) for r in rows_in}) > 1
            group = _label(rows_in[0].get(args.group_col))
        events.append(Event(probs, outcomes, group))
    if not events:
        raise InputError(f"no scorable events (excluded: {dict(excluded)})")

    eps = args.clip
    summary = _event_summary(events, eps)
    groups: list[dict[str, Any]] = []
    if args.group_col:
        by_group: dict[str, list[Event]] = {}
        for e in events:
            by_group.setdefault(e.group, []).append(e)
        for name in sorted(by_group):
            g = _event_summary(by_group[name], eps)
            g.pop("uniform")
            g["group"] = name
            g["thin"] = g["n"] < THIN_BIN
            groups.append(g)

    warnings: list[str] = []
    if sum_off:
        action = "renormalised" if args.normalize else "scored as given; pass --normalize to rescale"
        warnings.append(f"{sum_off} event(s) have probabilities summing outside 1 +/- {SUM_TOLERANCE} ({action})")
    if group_conflicts:
        warnings.append(f"{group_conflicts} event(s) mix group values; the first row's value was used")
    if args.time_col:
        warnings.append("--time-col is unused in event mode")

    pairs = [(p, y) for e in events for p, y in zip(e.probs, e.outcomes)]
    return {
        "mode": "event",
        "rows_read": len(rows),
        "excluded_rows": dict(excluded_rows),
        "events_scored": len(events),
        "events_excluded": dict(excluded),
        "sum_off_events": sum_off,
        "normalized": bool(args.normalize),
        "clip": eps,
        "clipped": sum(1 for e in events if clip(e.probs[e.outcomes.index(1)], eps) != e.probs[e.outcomes.index(1)]),
        "metrics": {
            k: summary[k]
            for k in ("log_loss", "brier", "log_loss_skill_vs_uniform", "brier_skill_vs_uniform", "mean_entrants")
        },
        "baselines": {"uniform": summary["uniform"]},
        "calibration": calibration(pairs, args.bins),
        "groups": groups,
        "warnings": warnings,
    }


# --- output ------------------------------------------------------------------


def _fmt(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def render_text(report: dict[str, Any]) -> str:
    m = report["metrics"]
    lines: list[str] = []
    if report["mode"] == "binary":
        lines.append(f"binary forecasts: {report['rows_scored']} scored of {report['rows_read']} rows")
        if report["excluded"]:
            lines.append(f"excluded: {report['excluded']}")
        lines.append(f"clipped for log loss at {report['clip']:g}: {report['clipped']}")
        lines.append("")
        lines.append(f"{'':28}{'log loss':>10}{'brier':>10}")
        lines.append(f"{'model':28}{_fmt(m['log_loss']):>10}{_fmt(m['brier']):>10}")
        for name, label in (
            ("coin", "coin flip (0.5)"),
            ("base_rate_in_sample", "base rate (in-sample)"),
            ("running_base_rate", "running base rate"),
        ):
            b = report["baselines"][name]
            if b is None:
                lines.append(f"{label:28}{'needs --time-col':>20}")
            else:
                lines.append(f"{label:28}{_fmt(b['log_loss']):>10}{_fmt(b['brier']):>10}")
        lines.append("")
        lines.append(
            f"base rate {_fmt(m['base_rate'])}, Brier skill vs base rate {_fmt(m['brier_skill_vs_base_rate'])}"
        )
    else:
        lines.append(f"events: {report['events_scored']} scored of {report['rows_read']} entrant rows")
        if report["events_excluded"]:
            lines.append(f"events excluded: {report['events_excluded']}")
        if report["excluded_rows"]:
            lines.append(f"rows excluded: {report['excluded_rows']}")
        lines.append(
            f"mean entrants per event {_fmt(m['mean_entrants'])}; clipped winners at {report['clip']:g}: {report['clipped']}"
        )
        lines.append("")
        lines.append(f"{'':28}{'log loss':>10}{'brier':>10}")
        lines.append(f"{'model':28}{_fmt(m['log_loss']):>10}{_fmt(m['brier']):>10}")
        u = report["baselines"]["uniform"]
        lines.append(f"{'uniform (1/k)':28}{_fmt(u['log_loss']):>10}{_fmt(u['brier']):>10}")
        lines.append("")
        lines.append(
            f"skill vs uniform: log loss {_fmt(m['log_loss_skill_vs_uniform'])}, Brier {_fmt(m['brier_skill_vs_uniform'])}"
        )

    cal = report["calibration"]
    lines.append("")
    lines.append(f"calibration (ECE {_fmt(cal['ece'])}; * = fewer than {THIN_BIN} rows)")
    lines.append(f"{'bin':>13}{'n':>7}{'mean p':>9}{'observed':>10}{'95% CI':>18}")
    for b in cal["bins"]:
        if not b["n"]:
            continue
        span = f"{b['lower']:.2f}-{b['upper']:.2f}"
        ci = f"{b['ci_low']:.3f}-{b['ci_high']:.3f}"
        thin = " *" if b["thin"] else ""
        lines.append(f"{span:>13}{b['n']:>7}{b['mean_p']:>9.3f}{b['observed']:>10.3f}{ci:>18}{thin}")

    if report["groups"]:
        lines.append("")
        lines.append(f"{'group':20}{'n':>7}{'log loss':>10}{'brier':>10}")
        for g in report["groups"]:
            thin = " *" if g["thin"] else ""
            lines.append(f"{g['group'][:20]:20}{g['n']:>7}{_fmt(g['log_loss']):>10}{_fmt(g['brier']):>10}{thin}")
    for w in report["warnings"]:
        lines.append(f"warning: {w}")
    return "\n".join(lines)


# --- CLI ---------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Score probability forecasts with log loss, Brier, baselines, and calibration.",
    )
    parser.add_argument("input", type=Path, help="CSV or JSONL file of forecasts")
    parser.add_argument("--prob-col", default="p", help="probability column (default: p)")
    parser.add_argument("--outcome-col", default="outcome", help="outcome column, 1 or 0 (default: outcome)")
    parser.add_argument("--time-col", help="time column; enables the running base-rate baseline")
    parser.add_argument("--group-col", help="column to break results down by (per event in event mode)")
    parser.add_argument("--event-col", help="event id column; switches to event mode (one row per entrant)")
    parser.add_argument("--bins", type=int, default=10, help="calibration bins (default: 10)")
    parser.add_argument("--clip", type=float, default=1e-3, help="log-loss clip, 0 < clip < 0.5 (default: 1e-3)")
    parser.add_argument("--normalize", action="store_true", help="event mode: rescale each event's p to sum to 1")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    return parser


def run(args: argparse.Namespace) -> dict[str, Any]:
    if args.bins < 1:
        raise InputError("--bins must be at least 1")
    if not 0.0 < args.clip < 0.5:
        raise InputError("--clip must be between 0 and 0.5")
    rows, columns = load_rows(args.input)
    if not rows:
        raise InputError(f"{args.input}: no data rows")
    needed = [args.prob_col, args.outcome_col, args.time_col, args.group_col, args.event_col]
    missing = [c for c in needed if c and c not in columns]
    if missing:
        raise InputError(f"{args.input}: missing column(s): {', '.join(missing)}")
    return score_events(rows, args) if args.event_col else score_binary(rows, args)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = run(args)
    except InputError as exc:
        print(f"forecast-score: {exc}", file=sys.stderr)
        return 2
    report["input"] = str(args.input)
    print(json.dumps(report, indent=2, allow_nan=False) if args.json else render_text(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
