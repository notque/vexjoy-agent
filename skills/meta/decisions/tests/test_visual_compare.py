"""Offline tests for visual_compare.py and judge_calibration.py. A fake judge stands in; nothing is sent."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


vc = _load("visual_compare")
cal = _load("judge_calibration")
Image = pytest.importorskip("PIL.Image")


def _png(path: Path, colour: tuple[int, int, int], size: tuple[int, int] = (360, 640)) -> str:
    Image.new("RGB", size, colour).save(path)
    return str(path)


@pytest.fixture
def shots(tmp_path):
    before = _png(tmp_path / "before.png", (20, 20, 30))
    after = _png(tmp_path / "after.png", (30, 30, 40))
    same = _png(tmp_path / "same.png", (25, 25, 35))
    return before, after, same


class FakeJudge:
    """Reads which image is the candidate and answers like a judge that sees the change (or not)."""

    def __init__(self, visible: bool = True, floor: float = 0.31):
        self.visible = visible
        self.floor = floor
        self.requests: list[tuple[dict, dict, dict]] = []

    def __call__(self, state, questions, images):
        self.requests.append((state, questions, images))
        if "ladder" in questions:
            return {
                "answers": {"ladder": {"score": 2.0, "probabilities": {"2": 1.0}}},
                "usage": {"input_tokens": 10},
                "_meta": {"provider": "fake"},
            }
        cand_letter = next(k.split()[1] for k, v in state["versions"].items() if v == "the candidate")
        kept_letter = "A" if cand_letter == "B" else "B"
        cand = images[f"image_{cand_letter}_tile1"]
        kept = images[f"image_{kept_letter}_tile1"]
        better = worse = self.floor
        if cand != kept and self.visible:
            improving = "after" in cand and "before" in kept
            better, worse = (0.9, 0.15) if improving else (0.05, 0.9)
        answers = {"better": {"noul": better}, "worse": {"noul": worse}}
        return {"answers": answers, "usage": {"input_tokens": 100}, "_meta": {"provider": "fake"}}


def test_refuses_identical_tiles(shots):
    before, _, _ = shots
    with pytest.raises(vc.CompareError, match="byte-identical"):
        vc.compare([before], [before], ask=FakeJudge())


def test_refuses_change_description(shots):
    before, after, _ = shots
    with pytest.raises(vc.CompareError, match="describes the change"):
        vc.compare([before], [after], context={"screen": {"what_changed": "raised text to 13 px"}}, ask=FakeJudge())


def test_refuses_mismatched_tiles(shots):
    before, after, same = shots
    with pytest.raises(vc.CompareError, match="same number"):
        vc.compare([before, same], [after], ask=FakeJudge())


def test_four_way_keep_on_visible_improvement(shots):
    before, after, _ = shots
    judge = FakeJudge()
    res = vc.compare([before], [after], context={"product": "a game"}, ask=judge)
    assert res.verdict == "keep"
    assert res.forward == [0.9, 0.9] and res.swapped == [0.05, 0.05]
    assert res.requests == 8  # 2 floor + 2 forward + 2 swapped + 2 solo ladders
    # both orders asked: the candidate sits in slot A once and slot B once
    cand_slots = [
        next(k for k, v in s["versions"].items() if v == "the candidate") for s, q, _ in judge.requests if "better" in q
    ]
    assert cand_slots.count("version A") == cand_slots.count("version B") == 3
    # ladders are asked one version per request, with no other version's image
    ladders = [imgs for s, q, imgs in judge.requests if "ladder" in q]
    assert len(ladders) == 2 and all(len(i) == 1 for i in ladders)
    assert {Path(p).name for i in ladders for p in i.values()} == {"before.png", "after.png"}


def test_revert_on_regression(shots):
    before, after, _ = shots
    res = vc.compare([after], [before], ask=FakeJudge())
    assert res.verdict == "revert"


def test_undetectable_when_judge_is_blind(shots):
    before, after, _ = shots
    res = vc.compare([before], [after], ask=FakeJudge(visible=False))
    assert res.verdict == "undetectable"
    assert "cannot see" in res.reason


def test_reused_floor_skips_control_asks(shots):
    before, after, _ = shots
    judge = FakeJudge()
    res = vc.compare([before], [after], ask=judge, floor=(0.31, 0.31))
    assert res.requests == 6 and res.floor_better == 0.31


@pytest.mark.parametrize(
    ("forward", "swapped", "worse", "expected"),
    [
        ([0.89, 0.91], [0.05, 0.07], [0.06, 0.09], "keep"),  # measured: clear header change
        ([0.71, 0.28], [0.23, 0.12], [0.11, 0.47], "undecided"),  # measured: visible, big order swing
        ([0.34, 0.34], [0.26, 0.38], [0.44, 0.40], "undetectable"),  # measured: spacing change
        ([0.03, 0.03], [0.86, 0.94], [0.95, 0.93], "revert"),  # measured: fix run backwards
        ([0.86, 0.94], [0.03, 0.03], [0.65, 0.70], "revert"),  # better but `worse` far over the floor
    ],
)
def test_policy_on_measured_numbers(forward, swapped, worse, expected):
    verdict, _ = vc.decide(forward, swapped, worse, floor_better=0.31, floor_worse=0.31)
    assert verdict == expected


def test_cli_refusal_exit_code(shots, capsys):
    before, _, _ = shots
    assert vc.main(["--kept", before, "--cand", before]) == 2
    assert json.loads(capsys.readouterr().out)["verdict"] == "refused"


def test_plant_writes_distinct_variants(tmp_path):
    from PIL import ImageDraw

    clean = Image.new("RGB", (720, 1280), (15, 17, 22))
    d = ImageDraw.Draw(clean)
    for y in range(100, 1200, 60):
        d.text((40, y), "Some readable label text here", fill=(230, 230, 230))
    src = tmp_path / "screen.png"
    clean.save(src)
    paths = cal.plant(src, tmp_path / "out")
    assert set(paths) == {"overlap", "cutoff", "empty", "small", "wiped"}
    hashes = {vc.sha1(p) for p in paths.values()} | {vc.sha1(src)}
    assert len(hashes) == 6
    assert all(Image.open(p).size == (720, 1280) for p in paths.values())


def test_battery_summary(shots, tmp_path):
    before, after, same = shots
    cfg = {
        "context": {"product": "a game"},
        "identical": [same],
        "pairs": [{"name": "p1", "before": before, "after": after, "kind": "obvious"}],
        "planted": [{"image": same, "truth": {"overlap": 0}}, {"image": after, "truth": {"overlap": 1}}],
        "stability": [same],
        "repeats": 2,
    }

    def ask(state, questions, images):
        if "better" in questions:
            return FakeJudge()(state, questions, images)
        hit = any("after" in p for p in images.values())
        return {
            "answers": {**{k: {"noul": 0.9 if hit else 0.1} for k in cal.DEFECTS}, "ladder": {"score": 2.2}},
            "usage": {"input_tokens": 50},
            "_meta": {"provider": "fake"},
            "model": "fake-1",
        }

    summary, rows = cal.run_battery(cfg, tmp_path, ask, workers=2)
    assert summary["errors"] == 0 and summary["requests"] == len(rows) == 2 + 4 + 2 + 2
    assert summary["floor"]["better_mean"] == 0.31
    assert summary["direction"]["p1"]["verdict"] == "keep"
    assert summary["detection"]["overlap"] == {"hits": 1, "positives": 1, "false_flags": 0, "negatives": 1}
    assert summary["stability"]["max_range"] == 0.0
    assert "| p1 | obvious |" in cal.to_markdown(summary)


def test_battery_refuses_change_note_in_context(tmp_path):
    with pytest.raises(vc.CompareError):
        cal.run_battery({"context": {"change_note": "x"}}, tmp_path, FakeJudge())
