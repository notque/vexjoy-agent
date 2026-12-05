"""Tests for the google-ultra voice LoRA data scripts (no network, no GPU)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "skills" / "meta" / "google-ultra" / "scripts"


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fp = load("voice_fact_pairs")
wp = load("wp_author_corpus")


def test_passages_split_at_paragraphs_under_the_limit():
    text = "\n\n".join(" ".join(["w"] * 300) for _ in range(5))
    parts = fp.passages(text, 800)
    assert len(parts) == 3
    assert "\n\n".join(parts) == text
    assert all(len(p.split()) <= 800 for p in parts)


def test_short_text_is_one_passage():
    assert fp.passages("one\n\ntwo", 800) == ["one\n\ntwo"]


def test_fact_script_is_found_next_to_it():
    assert Path(fp.find_script()).name == "second_opinion.py"


def test_env_creds_need_both_values(monkeypatch):
    monkeypatch.delenv("SITEX_USER", raising=False)
    monkeypatch.delenv("SITEX_APP_PASSWORD", raising=False)
    assert wp.env_creds("SITEX") is None
    monkeypatch.setenv("SITEX_USER", "u")
    assert wp.env_creds("SITEX") is None
    monkeypatch.setenv("SITEX_APP_PASSWORD", "p")
    assert wp.env_creds("SITEX") == ("u", "p")


def test_site_and_author_are_required():
    import pytest

    with pytest.raises(SystemExit):
        wp.main(["--out", "x.jsonl"])


ev = load("model_climb_eval")


def _report(field_texts: dict[str, str], invented: int = 0) -> dict:
    samples = []
    for i in range(3):
        s = {"title": f"t{i}", "facts": "- f", "real": f"real text number {i} " * 30}
        for field, text in field_texts.items():
            s[field] = text
            s[f"invented_{field}"] = ["X"] * invented
        samples.append(s)
    return {s["title"]: s for s in samples}


def fake_evaluate(cand_text: str):
    """Jev stand-in: prefers whichever slot holds cand_text; real text scores top."""

    def evaluate(state, questions, timeout):
        if "text" in state:
            return {"answers": {"level": {"score": 4.0, "probabilities": [0, 0, 0, 0, 1]}}}
        cand_a = state["text_a"].startswith(cand_text[:20])
        win = {"A": 0.9, "B": 0.1, "tie": 0.0} if cand_a else {"A": 0.1, "B": 0.9, "tie": 0.0}
        return {
            "answers": {
                "voice": {"probabilities": win},
                "opening": {"probabilities": win},
                "adds_a": {"noul": 0.2},
                "adds_b": {"noul": 0.2},
                "level_a": {"score": 3.0 if cand_a else 1.0},
                "level_b": {"score": 1.0 if cand_a else 3.0},
            }
        }

    return evaluate


def test_climb_keeps_a_blind_winner_in_both_orders():
    kept = _report({"base": "generic words here " * 20})
    cand = _report({"adapter": "candidate voice words " * 20})
    pieces = ev.build_pieces(kept, cand, "base", "adapter")
    assert len(pieces) == 3 and all(len(p["refs"]) == 2 for p in pieces)
    rows, summary = ev.judge(pieces, 1, fake_evaluate("candidate voice words"))
    assert summary["voice_win_cand"] == 0.9
    assert ev.verdict(summary, 0.6) == "keep"
    assert all(len(r["orders"]) == 2 for r in rows)


def test_climb_reverts_when_invented_names_rise():
    kept = _report({"base": "generic words here " * 20})
    cand = _report({"adapter": "candidate voice words " * 20}, invented=3)
    pieces = ev.build_pieces(kept, cand, "base", "adapter")
    _, summary = ev.judge(pieces, 1, fake_evaluate("candidate voice words"))
    assert ev.verdict(summary, 0.6) == "revert"


def test_climb_is_void_when_real_text_scores_below_a_model():
    s = {"voice_win_cand": 0.9, "invented_cand": 0, "invented_kept": 0, "adds_facts_cand": 0,
         "adds_facts_kept": 0, "level_cand": 3.5, "level_kept": 1, "level_real": 2.0}  # fmt: skip
    assert ev.verdict(s, 0.6).startswith("void")


def test_copied_measures_shared_eight_word_runs():
    real = "one two three four five six seven eight nine ten"
    assert ev.copied(real, real) == 1.0
    assert ev.copied("entirely different words that share nothing at all here", real) == 0.0
