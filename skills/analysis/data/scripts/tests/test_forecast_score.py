"""CLI contract for forecast-score.py: the scorer behind the data skill's Mode D.

Every expected value is worked out by hand in the test, never taken from the
script. Tests run the script as a subprocess, the way an agent runs it.
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "forecast-score.py"


def _write_csv(path: Path, header: list[str], rows: list[list[object]]) -> Path:
    lines = [",".join(header)] + [",".join("" if v is None else str(v) for v in row) for row in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        timeout=60,
    )


def _score(*args: str) -> dict[str, Any]:
    result = _run(*args, "--json")
    assert result.returncode == 0, result.stderr
    data: dict[str, Any] = json.loads(result.stdout)
    return data


def test_binary_metrics_and_baselines_match_hand_computation(tmp_path: Path) -> None:
    src = _write_csv(tmp_path / "f.csv", ["p", "outcome"], [[0.8, 1], [0.6, 0], [0.3, 0]])

    out = _score(str(src))

    ll = -(math.log(0.8) + math.log(0.4) + math.log(0.7)) / 3
    brier = (0.04 + 0.36 + 0.09) / 3
    base = 1 / 3
    assert out["mode"] == "binary"
    assert out["rows_scored"] == 3
    assert out["metrics"]["log_loss"] == pytest.approx(ll)
    assert out["metrics"]["brier"] == pytest.approx(brier)
    assert out["metrics"]["base_rate"] == pytest.approx(base)
    assert out["metrics"]["brier_skill_vs_base_rate"] == pytest.approx(1 - brier / (base * (1 - base)))
    assert out["baselines"]["coin"]["log_loss"] == pytest.approx(math.log(2))
    assert out["baselines"]["coin"]["brier"] == pytest.approx(0.25)
    in_sample = out["baselines"]["base_rate_in_sample"]
    assert in_sample["log_loss"] == pytest.approx(-(math.log(1 / 3) + 2 * math.log(2 / 3)) / 3)
    assert in_sample["brier"] == pytest.approx(2 / 9)
    assert out["baselines"]["running_base_rate"] is None


def test_clip_bounds_log_loss_only_and_is_counted(tmp_path: Path) -> None:
    src = _write_csv(tmp_path / "f.csv", ["p", "outcome"], [[1.0, 0], [0.5, 1]])

    out = _score(str(src), "--clip", "0.01")

    assert out["clipped"] == 1
    assert out["metrics"]["log_loss"] == pytest.approx((-math.log(0.01) + math.log(2)) / 2)
    assert out["metrics"]["brier"] == pytest.approx((1.0 + 0.25) / 2)


def test_bad_rows_are_excluded_with_counted_reasons(tmp_path: Path) -> None:
    src = _write_csv(
        tmp_path / "f.csv",
        ["p", "outcome"],
        [[0.7, 1], [None, 1], ["abc", 0], [1.5, 0], [0.4, 0.5], [0.4, 2], [0.2, None], ["nan", 1]],
    )

    out = _score(str(src))

    assert out["rows_read"] == 8
    assert out["rows_scored"] == 1
    assert out["excluded"] == {
        "missing_prob": 1,
        "bad_prob": 2,
        "prob_out_of_range": 1,
        "tie": 1,
        "bad_outcome": 1,
        "missing_outcome": 1,
    }


def test_calibration_bins_carry_wilson_interval_and_thin_flag(tmp_path: Path) -> None:
    rows: list[list[object]] = [[0.35, 1 if i < 3 else 0] for i in range(10)]
    src = _write_csv(tmp_path / "f.csv", ["p", "outcome"], rows)

    out = _score(str(src))

    bins = out["calibration"]["bins"]
    assert len(bins) == 10
    filled = bins[3]
    assert (filled["lower"], filled["upper"]) == (pytest.approx(0.3), pytest.approx(0.4))
    assert filled["n"] == 10
    assert filled["mean_p"] == pytest.approx(0.35)
    assert filled["observed"] == pytest.approx(0.3)
    # Wilson 95% for 3 of 10: 0.1078 to 0.6032.
    assert filled["ci_low"] == pytest.approx(0.1078, abs=1e-4)
    assert filled["ci_high"] == pytest.approx(0.6032, abs=1e-4)
    assert filled["thin"] is True
    assert bins[0]["n"] == 0
    assert bins[0]["ci_low"] is None
    assert out["calibration"]["ece"] == pytest.approx(0.05)


def test_probabilities_on_bin_edges_land_in_the_upper_bin(tmp_path: Path) -> None:
    probs = ["0.0", "0.1", "0.2", "0.3", "0.4", "0.5", "0.6", "0.7", "0.8", "0.9", "1.0"]
    src = _write_csv(tmp_path / "f.csv", ["p", "outcome"], [[p, 1] for p in probs])

    out = _score(str(src))

    assert [b["n"] for b in out["calibration"]["bins"]] == [1, 1, 1, 1, 1, 1, 1, 1, 1, 2]


def test_running_base_rate_never_sees_same_time_outcomes(tmp_path: Path) -> None:
    # File order is shuffled; the script must sort by time. Rows at time 1 see
    # nothing before them (0.5). The row at time 2 sees 2 wins of 2: (2+1)/(2+2).
    src = _write_csv(tmp_path / "f.csv", ["p", "outcome", "week"], [[0.5, 0, 2], [0.5, 1, 1], [0.5, 1, 1]])

    out = _score(str(src), "--time-col", "week")

    running = out["baselines"]["running_base_rate"]
    assert running["log_loss"] == pytest.approx((2 * math.log(2) - math.log(0.25)) / 3)
    assert running["brier"] == pytest.approx((0.25 + 0.25 + 0.75**2) / 3)


def test_numeric_time_values_sort_as_numbers(tmp_path: Path) -> None:
    # As strings "10" sorts before "9"; as numbers 9 comes first.
    src = _write_csv(tmp_path / "f.csv", ["p", "outcome", "t"], [[0.5, 0, 10], [0.5, 1, 9]])

    out = _score(str(src), "--time-col", "t")

    # t=9 predicted 0.5 and won; t=10 predicted (1+1)/(1+2) and lost.
    expected = (math.log(2) - math.log(1 / 3)) / 2
    assert out["baselines"]["running_base_rate"]["log_loss"] == pytest.approx(expected)


def test_groups_report_their_own_metrics(tmp_path: Path) -> None:
    src = _write_csv(
        tmp_path / "f.csv",
        ["p", "outcome", "league"],
        [[0.9, 1, "a"], [0.2, 0, "a"], [0.6, 0, "b"], [None, 0, None]],
    )

    out = _score(str(src), "--group-col", "league")

    groups = {g["group"]: g for g in out["groups"]}
    assert set(groups) == {"a", "b"}
    assert groups["a"]["n"] == 2
    assert groups["a"]["brier"] == pytest.approx((0.01 + 0.04) / 2)
    assert groups["b"]["brier"] == pytest.approx(0.36)
    assert groups["b"]["brier_skill_vs_base_rate"] is None
    assert groups["a"]["thin"] is True


def test_event_mode_multiclass_math_and_uniform_baseline(tmp_path: Path) -> None:
    src = _write_csv(
        tmp_path / "f.csv",
        ["match", "p", "outcome"],
        [["A", 0.5, 0], ["A", 0.3, 1], ["A", 0.2, 0], ["B", 0.6, 1], ["B", 0.4, 0]],
    )

    out = _score(str(src), "--event-col", "match")

    assert out["mode"] == "event"
    assert out["events_scored"] == 2
    assert out["metrics"]["log_loss"] == pytest.approx((-math.log(0.3) - math.log(0.6)) / 2)
    assert out["metrics"]["brier"] == pytest.approx((0.78 + 0.32) / 2)
    uniform = out["baselines"]["uniform"]
    assert uniform["log_loss"] == pytest.approx((math.log(3) + math.log(2)) / 2)
    assert uniform["brier"] == pytest.approx((2 / 3 + 1 / 2) / 2)
    assert sum(b["n"] for b in out["calibration"]["bins"]) == 5


@pytest.mark.parametrize(
    ("normalize", "expected_brier", "expected_ll"),
    [(False, 0.16 + 0.36, -math.log(0.6)), (True, 0.5, math.log(2))],
)
def test_event_sum_warning_and_optional_renormalising(
    tmp_path: Path, normalize: bool, expected_brier: float, expected_ll: float
) -> None:
    src = _write_csv(tmp_path / "f.csv", ["e", "p", "outcome"], [["X", 0.6, 1], ["X", 0.6, 0]])
    extra = ["--normalize"] if normalize else []

    out = _score(str(src), "--event-col", "e", *extra)

    assert out["sum_off_events"] == 1
    assert out["normalized"] is normalize
    assert out["metrics"]["brier"] == pytest.approx(expected_brier)
    assert out["metrics"]["log_loss"] == pytest.approx(expected_ll)


def test_event_mode_excludes_events_without_exactly_one_winner(tmp_path: Path) -> None:
    src = _write_csv(
        tmp_path / "f.csv",
        ["e", "p", "outcome"],
        [
            ["ok", 0.7, 1],
            ["ok", 0.3, 0],
            ["none", 0.5, 0],
            ["none", 0.5, 0],
            ["two", 0.5, 1],
            ["two", 0.5, 1],
            ["solo", 1.0, 1],
            ["badp", "x", 1],
            ["badp", 0.5, 0],
        ],
    )

    out = _score(str(src), "--event-col", "e")

    assert out["events_scored"] == 1
    assert out["events_excluded"] == {
        "no_winner": 1,
        "multiple_winners": 1,
        "fewer_than_two_entrants": 1,
        "bad_row": 1,
    }


def test_jsonl_input_matches_csv_input(tmp_path: Path) -> None:
    rows = [{"p": 0.8, "outcome": True}, {"p": 0.6, "outcome": False}, {"p": 0.3, "outcome": 0}]
    jsonl = tmp_path / "f.jsonl"
    jsonl.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    csv_src = _write_csv(tmp_path / "f.csv", ["p", "outcome"], [[0.8, "1.0"], [0.6, "0"], [0.3, "false"]])

    from_jsonl = _score(str(jsonl))
    from_csv = _score(str(csv_src))

    assert from_jsonl["metrics"] == from_csv["metrics"]
    assert from_jsonl["rows_scored"] == 3


def test_custom_column_names_and_text_report(tmp_path: Path) -> None:
    src = _write_csv(tmp_path / "f.csv", ["home_win_prob", "home_won"], [[0.7, 1], [0.4, 0]])

    result = _run(str(src), "--prob-col", "home_win_prob", "--outcome-col", "home_won")

    assert result.returncode == 0, result.stderr
    assert "log loss" in result.stdout
    assert "in-sample" in result.stdout


def test_degenerate_outcomes_give_null_skill_not_nan(tmp_path: Path) -> None:
    src = _write_csv(tmp_path / "f.csv", ["p", "outcome"], [[0.9, 1], [0.8, 1]])

    result = _run(str(src), "--json")

    assert result.returncode == 0, result.stderr
    assert "NaN" not in result.stdout and "Infinity" not in result.stdout
    assert json.loads(result.stdout)["metrics"]["brier_skill_vs_base_rate"] is None


@pytest.mark.parametrize(
    ("content", "suffix", "args"),
    [
        (None, ".csv", []),
        ("q,outcome\n0.5,1\n", ".csv", []),
        ('{"p": 0.5, "outcome": 1}\n{not json\n', ".jsonl", []),
        ("p,outcome\n0.5,1\n", ".csv", ["--bins", "0"]),
        ("p,outcome\n0.5,1\n", ".csv", ["--clip", "0.6"]),
        ("p,outcome\nabc,1\n", ".csv", []),
        ("p,outcome\n0.5,1\n", ".csv", ["--time-col", "week"]),
    ],
    ids=["missing-file", "missing-column", "bad-jsonl", "bad-bins", "bad-clip", "nothing-scorable", "missing-time-col"],
)
def test_bad_input_exits_2_with_a_message(tmp_path: Path, content: str | None, suffix: str, args: list[str]) -> None:
    src = tmp_path / f"in{suffix}"
    if content is not None:
        src.write_text(content, encoding="utf-8")

    result = _run(str(src), *args)

    assert result.returncode == 2
    assert result.stderr.strip()
    assert result.stdout == ""


def test_normalize_rescales_every_event_not_only_flagged_ones(tmp_path: Path) -> None:
    # Sum 1.01 is inside the 0.02 tolerance: no warning, but --normalize still rescales.
    src = _write_csv(tmp_path / "f.csv", ["e", "p", "outcome"], [["X", 0.505, 1], ["X", 0.505, 0]])

    out = _score(str(src), "--event-col", "e", "--normalize")

    assert out["sum_off_events"] == 0
    assert out["metrics"]["log_loss"] == pytest.approx(math.log(2))
    assert out["metrics"]["brier"] == pytest.approx(0.5)


def test_event_groups_take_the_first_row_value_and_warn_on_mixed(tmp_path: Path) -> None:
    src = _write_csv(
        tmp_path / "f.csv",
        ["e", "p", "outcome", "show"],
        [["A", 0.6, 1, "tv"], ["A", 0.4, 0, "ppv"], ["B", 0.2, 1, "ppv"], ["B", 0.8, 0, "ppv"]],
    )

    out = _score(str(src), "--event-col", "e", "--group-col", "show")

    groups = {g["group"]: g for g in out["groups"]}
    assert groups["tv"]["n"] == 1
    assert groups["tv"]["brier"] == pytest.approx(0.32)
    assert groups["ppv"]["n"] == 1
    assert groups["ppv"]["log_loss"] == pytest.approx(-math.log(0.2))
    assert any("mix group values" in w for w in out["warnings"])
