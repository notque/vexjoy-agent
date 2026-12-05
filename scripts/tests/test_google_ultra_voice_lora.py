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
