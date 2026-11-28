"""Tests for scripts/voice-stylometry.py.

ADR voice-stylometry-upgrade: three deterministic lenses (burstiness band,
punctuation profile, inverse AI-tell detectors) plus profile decay metadata.
Seeded fixtures; pytest green is the validation verdict.
"""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

stylo = importlib.import_module("voice-stylometry")

SCRIPT = Path(__file__).resolve().parent.parent / "voice-stylometry.py"

# ---------------------------------------------------------------------------
# Seeded fixtures
# ---------------------------------------------------------------------------

VARIED_CORPUS = """Sometimes the brightest lights shine in the darkest corners of the building.
She inspires.
The community came together to celebrate this moment, and what a celebration it was, filled with joy and laughter and the kind of warmth that only comes from shared experience.
She grows.
Whether the crowd knew it or not, the night belonged to the people who showed up early and stayed late.
Together, we rise."""

UNIFORM_DRAFT = """The match was exciting today. The crowd was very loud. The performers were all great. The finish was quite good. The show was real fun. The ending was very nice. The fans were all happy. The night was a success."""

VARIED_DRAFT = """The lights dimmed and the crowd held its breath, waiting for something none of them could name.
She walked out.
Nobody in the building expected what came next, a sequence so fast and so clean that the replay would trend for days afterward.
Silence.
Then the roar came back, louder than before, carrying everyone with it."""

EM_DASH_DRAFT = """The match — one of the best of the year — set a new standard for the company.
The underdog finally won — and the crowd erupted in disbelief.
Nobody saw it coming — least of all the champion."""

ANTITHESIS_DRAFT = """The crowd stayed long after the show ended.
It's not about the winning, it's about the story they watched unfold.
Everyone went home tired and happy."""

ANTITHESIS_SENTENCE_PAIR = """This is not a story about failure. It is a story about timing.
The rest of the night went quietly."""

TEMPORAL_OPENER_DRAFT = """In today's fast-paced world, wrestling shows compete with everything for attention.

The main event delivered anyway."""

UNIFORM_PARAGRAPH_DRAFT = """The opener set the tone early. The crowd responded with real energy. Both workers earned the reaction.

The second match slowed things down. The pacing dragged in the middle. The finish saved the segment.

The third match raised the stakes. The champion looked vulnerable throughout. The challenger gained real credibility.

The main event closed the loop. The story paid off every beat. The crowd left satisfied and loud."""

CLEAN_DRAFT = """The lights dimmed and the crowd held its breath, waiting for something none of them could name.
She walked out.
Nobody in the building expected what came next, a sequence so fast and so clean that the replay would trend for days afterward.

Silence. Then the roar came back, louder than before, carrying everyone with it. The night kept building from there.

By the final bell the building had nothing left to give."""

NOW = datetime(2026, 6, 12, tzinfo=timezone.utc)


@pytest.fixture
def varied_profile() -> dict:
    """Profile banded from the varied corpus, fresh decay metadata."""
    profile = stylo.build_band_profile([VARIED_CORPUS], refresh_after_days=90, analyzed_at=NOW)
    return profile


def rule_ids(findings) -> list[str]:
    return [f.rule_id for f in findings]


# ---------------------------------------------------------------------------
# Burstiness band
# ---------------------------------------------------------------------------


class TestBurstiness:
    def test_band_computed_from_corpus(self):
        band = stylo.compute_burstiness([VARIED_CORPUS])
        assert band["stdev"] > 0
        assert 0 <= band["band"]["min"] < band["band"]["max"]

    def test_uniform_draft_flagged(self, varied_profile):
        findings = stylo.check_burstiness(varied_profile, UNIFORM_DRAFT)
        assert rule_ids(findings) == ["burstiness.band"]
        f = findings[0]
        assert f.severity == "warning"
        assert f.span == (0, len(UNIFORM_DRAFT))

    def test_varied_draft_passes(self, varied_profile):
        assert stylo.check_burstiness(varied_profile, VARIED_DRAFT) == []

    def test_short_draft_skipped(self, varied_profile):
        assert stylo.check_burstiness(varied_profile, "One line. Two lines. Three.") == []

    def test_profile_without_band_skipped(self):
        assert stylo.check_burstiness({}, UNIFORM_DRAFT) == []


# ---------------------------------------------------------------------------
# Mean sentence length
# ---------------------------------------------------------------------------


def _make_sentences(count: int, words_per_sentence: int) -> str:
    body = " ".join(["word"] * words_per_sentence) + "."
    return " ".join([body] * count)


class TestMeanSentenceLength:
    def test_compute_burstiness_emits_mean_length(self):
        result = stylo.compute_burstiness([VARIED_CORPUS])
        assert result["mean_length"] > 0
        empty = stylo.compute_burstiness([""])
        assert empty["mean_length"] == 0.0

    def test_long_mean_sentence_length_flagged(self):
        profile = {"stylometry": {"burstiness": {"mean_length": 12.58}}}
        draft = _make_sentences(15, 20)
        findings = stylo.check_mean_sentence_length(profile, draft)
        assert rule_ids(findings) == ["sentence.mean_length"]
        f = findings[0]
        assert f.severity == "warning"
        assert f.span == (0, len(draft))
        assert "20.0" in f.message
        assert "16.98" in f.message

    def test_clean_mean_sentence_length_passes(self):
        profile = {"stylometry": {"burstiness": {"mean_length": 12.58}}}
        draft = _make_sentences(15, 16)
        assert stylo.check_mean_sentence_length(profile, draft) == []

    def test_short_draft_below_min_sentences_skipped(self):
        profile = {"stylometry": {"burstiness": {"mean_length": 12.58}}}
        draft = _make_sentences(14, 25)
        assert stylo.check_mean_sentence_length(profile, draft) == []

    def test_floor_applies_for_short_sentence_authors(self):
        profile = {"stylometry": {"burstiness": {"mean_length": 9.0}}}
        assert stylo.check_mean_sentence_length(profile, _make_sentences(15, 15)) == []
        assert rule_ids(stylo.check_mean_sentence_length(profile, _make_sentences(15, 16))) == ["sentence.mean_length"]

    def test_legacy_average_length_fallback_and_precedence(self):
        legacy = {"sentence_metrics": {"average_length": 12.7}}
        long_draft = _make_sentences(15, 20)
        assert rule_ids(stylo.check_mean_sentence_length(legacy, long_draft)) == ["sentence.mean_length"]
        combined = {**legacy, "stylometry": {"burstiness": {"mean_length": 18.0}}}
        assert stylo.check_mean_sentence_length(combined, long_draft) == []


# ---------------------------------------------------------------------------
# Punctuation profile
# ---------------------------------------------------------------------------


class TestPunctuation:
    def test_classes(self):
        assert stylo.classify_rate(0.0) == "never"
        assert stylo.classify_rate(0.05) == "rare"
        assert stylo.classify_rate(0.5) == "habitual"

    def test_profile_rates_and_classes(self):
        punct = stylo.compute_punctuation([EM_DASH_DRAFT])
        assert punct["em_dash"]["class"] == "habitual"
        assert punct["semicolon"]["class"] == "never"

    def test_never_profile_flags_em_dash_draft(self, varied_profile):
        findings = stylo.check_punctuation(varied_profile, EM_DASH_DRAFT)
        assert "punctuation.em_dash" in rule_ids(findings)
        f = next(x for x in findings if x.rule_id == "punctuation.em_dash")
        assert f.severity == "warning"

    def test_matching_draft_passes(self, varied_profile):
        assert stylo.check_punctuation(varied_profile, VARIED_DRAFT) == []

    def test_profile_without_punctuation_skipped(self):
        assert stylo.check_punctuation({}, EM_DASH_DRAFT) == []

    def test_rare_profile_allows_zero_and_rare_flags_habitual(self):
        profile = {"stylometry": {"punctuation": {"parenthetical": {"rate": 0.05, "class": "rare"}}}}
        assert stylo.check_punctuation(profile, VARIED_DRAFT) == []
        rare_draft = "One sentence here (aside). Two. Three. Four. Five. Six. Seven. Eight. Nine. Ten."
        assert stylo.check_punctuation(profile, rare_draft) == []
        habitual_draft = "First (a). Second (b). Third (c). Fourth (d)."
        assert rule_ids(stylo.check_punctuation(profile, habitual_draft)) == ["punctuation.parenthetical"]

    def test_never_profile_flags_rare_semicolon(self, varied_profile):
        rare_semi = "First sentence; second clause. " + "Short line. " * 10
        findings = stylo.check_punctuation(varied_profile, rare_semi)
        assert rule_ids(findings) == ["punctuation.semicolon"]
        assert findings[0].severity == "warning"


# ---------------------------------------------------------------------------
# Contraction rate
# ---------------------------------------------------------------------------

ZERO_CONTRACTION_DRAFT = """I do not think this system will work without proper bounds.
It is not ready for production, and we are not pretending otherwise.
They have not tested the fallback path yet, and I cannot see why they would not run it first.
That is the issue I am raising here. We will fix it when we have time, and it will hold up better."""

CONVERSATIONAL_DRAFT = """I don't think this system'll work without proper bounds.
It's not ready for production, and we're not pretending otherwise.
They haven't tested the fallback path yet, and I can't see why they wouldn't run it first.
That's the issue I'm raising here. We'll fix it when we've got time, and it'll hold up better."""


class TestContractions:
    def test_compute_contractions_counts_both_forms(self):
        text = "I don't know why it's broken, and I cannot tell if we will fix it. Let's check."
        result = stylo.compute_contractions([text])
        assert result["contracted"] == 3
        assert result["uncontracted"] == 2
        assert result["opportunities"] == 5
        assert result["rate"] == 0.6

    def test_zero_contraction_draft_flagged_against_conversational_profile(self):
        profile = {"stylometry": {"contractions": {"rate": 0.72}}}
        findings = stylo.check_contractions(profile, ZERO_CONTRACTION_DRAFT)
        assert rule_ids(findings) == ["contractions.rate"]
        assert findings[0].severity == "warning"
        assert "0.72" in findings[0].message

    def test_conversational_draft_passes_contraction_check(self):
        profile = {"stylometry": {"contractions": {"rate": 0.72}}}
        assert stylo.check_contractions(profile, CONVERSATIONAL_DRAFT) == []

    def test_short_draft_below_min_opportunities_skipped(self):
        profile = {"stylometry": {"contractions": {"rate": 0.72}}}
        short_formal = "I do not agree. It is clear. We cannot proceed."
        assert stylo.check_contractions(profile, short_formal) == []

    def test_low_baseline_profile_skips_contraction_check(self):
        profile = {"stylometry": {"contractions": {"rate": 0.15}}}
        assert stylo.check_contractions(profile, ZERO_CONTRACTION_DRAFT) == []

    def test_low_contraction_density_flagged_on_long_draft(self):
        profile = {"stylometry": {"contractions": {"rate": 0.673}}}
        # 650 words with only 3 contraction opportunities -> 0.46/100 words (< 1.50).
        filler = " ".join(["alpha beta gamma delta epsilon zeta eta theta iota kappa."] * 62)
        draft = f"I don't think it's broken and we're ready.\n\n{filler}"
        findings = stylo.check_contractions(profile, draft)
        assert rule_ids(findings) == ["contractions.density"]
        assert findings[0].severity == "warning"
        assert "0.67" in findings[0].message

    def test_healthy_contraction_density_passes_on_long_draft(self):
        profile = {"stylometry": {"contractions": {"rate": 0.673}}}
        # 15 contractions across ~620 words -> ~2.4/100 words (>= 1.50).
        block = "I don't mind when it's fast, because we're building tools that run cleanly every day. " + (
            "Alpha beta gamma delta epsilon zeta eta theta iota kappa. " * 2
        )
        draft = "\n\n".join([block] * 18)
        assert stylo.check_contractions(profile, draft) == []

    def test_contraction_density_skips_short_draft_and_low_baseline(self):
        high_profile = {"stylometry": {"contractions": {"rate": 0.673}}}
        mid_profile = {"stylometry": {"contractions": {"rate": 0.45}}}
        short_draft = " ".join(["alpha beta gamma delta epsilon."] * 100)  # 500 words (< 600)
        long_draft = " ".join(["alpha beta gamma delta epsilon."] * 130)  # 650 words (>= 600)
        assert stylo.check_contractions(high_profile, short_draft) == []
        assert stylo.check_contractions(mid_profile, long_draft) == []

    def test_legacy_word_metrics_enforces_contraction_density(self):
        legacy = {"word_metrics": {"contraction_rate": 0.72}}
        long_evasive = " ".join(["alpha beta gamma delta epsilon."] * 130)
        assert rule_ids(stylo.check_contractions(legacy, long_evasive)) == ["contractions.density"]


# ---------------------------------------------------------------------------
# Paragraph structure (long-form prose)
# ---------------------------------------------------------------------------


def _para(num_sentences: int, words_each: int = 20) -> str:
    sent = " ".join(["alpha"] * words_each) + "."
    return " ".join([sent] * num_sentences)


class TestParagraphStructure:
    def test_paragraph_ceiling_flagged_when_no_long_paragraphs(self):
        # 14 paragraphs x 2 sentences x 26 words = 728 words; max 2 sentences/para.
        draft = "\n\n".join([_para(2, 26) for _ in range(14)])
        findings = stylo.check_paragraph_structure(draft)
        assert rule_ids(findings) == ["structure.paragraph_ceiling"]
        assert findings[0].severity == "warning"

    def test_long_paragraph_clears_ceiling(self):
        paras = [_para(2, 26) for _ in range(13)] + [_para(4, 20)]
        assert stylo.check_paragraph_structure("\n\n".join(paras)) == []

    def test_missing_short_pivots_flagged_above_1200_words(self):
        # 24 paragraphs x 3 sentences x 20 words = 1440 words; includes 4-sentence para, 1 single-sentence pivot.
        paras = [_para(3, 20) for _ in range(22)] + [_para(4, 20), _para(1, 20)]
        findings = stylo.check_paragraph_structure("\n\n".join(paras))
        assert rule_ids(findings) == ["structure.missing_short_pivots"]
        assert findings[0].severity == "warning"

    def test_two_short_pivots_clear_missing_short_pivots(self):
        paras = [_para(3, 20) for _ in range(21)] + [_para(4, 20), _para(1, 15), _para(1, 15)]
        assert stylo.check_paragraph_structure("\n\n".join(paras)) == []

    def test_both_structure_rules_fire_together_on_flat_long_draft(self):
        draft = "\n\n".join([_para(2, 30) for _ in range(22)])
        assert set(rule_ids(stylo.check_paragraph_structure(draft))) == {
            "structure.paragraph_ceiling",
            "structure.missing_short_pivots",
        }

    def test_short_or_few_paragraph_draft_skipped_and_lists_excluded(self):
        # Short draft (< 700 words) skipped.
        short_draft = "\n\n".join([_para(2, 10) for _ in range(14)])
        assert stylo.check_paragraph_structure(short_draft) == []

        # 10 prose paragraphs + 5 bullet/numbered blocks -> < 12 prose paragraphs -> skipped.
        few_prose = "\n\n".join([_para(2, 35) for _ in range(10)] + ["- One item." for _ in range(5)])
        assert stylo.check_paragraph_structure(few_prose) == []

        # Bullet block with 4 sentences does not satisfy paragraph_ceiling for prose.
        list_with_four = "- First bullet. Second sentence. Third sentence. Fourth sentence."
        numbered_pivot = "1. Single numbered line."
        draft = "\n\n".join([_para(2, 30) for _ in range(22)] + [list_with_four, numbered_pivot, numbered_pivot])
        assert set(rule_ids(stylo.check_paragraph_structure(draft))) == {
            "structure.paragraph_ceiling",
            "structure.missing_short_pivots",
        }


# ---------------------------------------------------------------------------
# Curly typographic quotes
# ---------------------------------------------------------------------------


class TestCurlyQuotes:
    @pytest.mark.parametrize(
        ("draft", "expected_line", "expected_count", "expected_char"),
        [
            (
                "Line one is plain.\nLine two has \u201csmart\u201d quotes here.",
                2,
                2,
                "\u201c",
            ),
            (
                "Plain line.\nAnother plain line.\nIt\u2019s a \u2018single\u2019 curly quote.",
                3,
                3,
                "\u2019",
            ),
        ],
    )
    def test_curly_quotes_flagged_with_line_span_and_count(
        self, draft: str, expected_line: int, expected_count: int, expected_char: str
    ):
        findings = stylo.check_curly_quotes({}, draft)
        assert rule_ids(findings) == ["ai_tell.curly_quotes"]
        f = findings[0]
        assert f.severity == "warning"
        assert f.line == expected_line
        start, end = f.span
        assert draft[start:end] == expected_char
        assert f"{expected_count} occurrences" in f.message

    def test_allow_curly_quotes_opt_out(self):
        profile = {"stylometry": {"allow_curly_quotes": True}}
        draft = "She said \u201chello\u201d and didn\u2019t wait."
        assert stylo.check_curly_quotes(profile, draft) == []

    def test_curly_quotes_inside_skip_zones_ignored(self):
        draft = (
            "---\n"
            "title: \u201cCurly in frontmatter\u201d\n"
            "---\n\n"
            "Regular ASCII prose here.\n\n"
            "```python\n"
            'msg = "\u201csmart\u201d"\n'
            "```\n\n"
            "Inline `\u201ccode\u201d` is ignored too.\n\n"
            "> Quoted \u201cexcerpt\u201d from someone else.\n"
        )
        assert stylo.check_curly_quotes({}, draft) == []


# ---------------------------------------------------------------------------
# Markdown skip zones
# ---------------------------------------------------------------------------


class TestMarkdownSkipZones:
    def test_frontmatter_code_and_markdown_structures_do_not_false_positive(self, varied_profile):
        md_draft = (
            "---\n"
            'title: "Technical Post; With -- Flags and \u201cQuotes\u201d"\n'
            "date: 2026-06-12\n"
            "---\n\n"
            "## Section Heading (With Parenthetical)\n\n"
            f"{CLEAN_DRAFT}\n\n"
            "```go\n"
            "// not a bug, it's a feature; --flag\n"
            'fmt.Println("\u201chello\u201d"); fn(a, b)\n'
            "```\n\n"
            "~~~\n"
            "a; b; c -- d (e)\n"
            "~~~\n\n"
            "<!-- comment with ; and -- and \u201cquotes\u201d -->\n\n"
            "<details><summary>Raw log</summary>\n"
            "error; trace -- line (1)\n"
            "</details>\n\n"
            "| Metric | Value |\n"
            "| ------ | ----- |\n"
            "| Score  | 99    |\n\n"
            "---\n\n"
            "> Someone else wrote — with semicolons; and \u201ccurly\u201d quotes.\n\n"
            "Call `wtspd()` with `--flag` and `a; b` or see [the docs](https://example.com/a--b_(1)).\n"
        )
        findings = stylo.check_draft(varied_profile, md_draft, now=NOW)
        assert [f for f in findings if f.severity in ("error", "warning")] == []

    def test_findings_after_frontmatter_preserve_exact_line_and_span(self, varied_profile):
        md_draft = (
            "---\n"
            "title: Test\n"
            "---\n"
            "\n"
            "```bash\n"
            "echo hi --flag;\n"
            "```\n"
            "\n"
            "It's not about speed, it's about clarity.\n"
            "Line ten has \u201ccurly\u201d quotes.\n"
        )
        findings = stylo.check_draft(varied_profile, md_draft, now=NOW)
        by_rule = {f.rule_id: f for f in findings}
        anti = by_rule["ai_tell.corrective_antithesis"]
        assert anti.line == 9
        assert "not about speed" in md_draft[anti.span[0] : anti.span[1]]

        curly = by_rule["ai_tell.curly_quotes"]
        assert curly.line == 10
        assert md_draft[curly.span[0] : curly.span[1]] == "\u201c"

    def test_plain_text_unchanged(self):
        assert stylo.sanitize_markdown(CLEAN_DRAFT) == CLEAN_DRAFT


# ---------------------------------------------------------------------------
# Legacy profile.json schema fallback
# ---------------------------------------------------------------------------


class TestLegacySchemaFallback:
    @pytest.fixture
    def legacy_vexjoy_profile(self) -> dict:
        return {
            "meta": {"total_sentences": 435},
            "sentence_metrics": {"variance": 9.2},
            "punctuation_metrics": {"em_dash_count": 0, "semicolon_rate": 0.0},
            "word_metrics": {"contraction_rate": 0.72},
        }

    def test_legacy_sentence_metrics_variance_enforces_burstiness(self, legacy_vexjoy_profile):
        assert rule_ids(stylo.check_burstiness(legacy_vexjoy_profile, UNIFORM_DRAFT)) == ["burstiness.band"]
        assert stylo.check_burstiness(legacy_vexjoy_profile, VARIED_DRAFT) == []

    def test_legacy_punctuation_metrics_enforces_semicolon_and_em_dash(self, legacy_vexjoy_profile):
        semi_draft = "First clause; second clause. Short sentence. Another line. Final thought."
        assert "punctuation.semicolon" in rule_ids(stylo.check_punctuation(legacy_vexjoy_profile, semi_draft))
        assert "punctuation.em_dash" in rule_ids(stylo.check_punctuation(legacy_vexjoy_profile, EM_DASH_DRAFT))
        assert stylo.check_punctuation(legacy_vexjoy_profile, VARIED_DRAFT) == []

    def test_legacy_word_metrics_contraction_rate_enforces_floor(self, legacy_vexjoy_profile):
        findings = stylo.check_contractions(legacy_vexjoy_profile, ZERO_CONTRACTION_DRAFT)
        assert rule_ids(findings) == ["contractions.rate"]
        assert stylo.check_contractions(legacy_vexjoy_profile, CONVERSATIONAL_DRAFT) == []

    def test_stylometry_block_takes_precedence_over_legacy_fields(self, legacy_vexjoy_profile):
        combined = {
            **legacy_vexjoy_profile,
            "stylometry": {
                "punctuation": {"em_dash": {"rate": 0.5, "class": "habitual"}},
                "contractions": {"rate": 0.1},
            },
        }
        assert stylo.check_punctuation(combined, EM_DASH_DRAFT) == []
        assert stylo.check_contractions(combined, ZERO_CONTRACTION_DRAFT) == []


# ---------------------------------------------------------------------------
# Inverse AI-tell detectors
# ---------------------------------------------------------------------------


class TestAiTells:
    def test_corrective_antithesis_comma_form(self):
        findings = stylo.check_corrective_antithesis(ANTITHESIS_DRAFT)
        assert rule_ids(findings) == ["ai_tell.corrective_antithesis"]
        f = findings[0]
        assert f.severity == "error"
        start, end = f.span
        assert "not" in ANTITHESIS_DRAFT[start:end]
        assert f.line == 2

    def test_corrective_antithesis_sentence_pair(self):
        findings = stylo.check_corrective_antithesis(ANTITHESIS_SENTENCE_PAIR)
        assert rule_ids(findings) == ["ai_tell.corrective_antithesis"]

    def test_corrective_antithesis_clean(self):
        assert stylo.check_corrective_antithesis(CLEAN_DRAFT) == []

    def test_temporal_opener_at_paragraph_start(self):
        findings = stylo.check_temporal_openers(TEMPORAL_OPENER_DRAFT)
        assert rule_ids(findings) == ["ai_tell.temporal_opener"]
        start, end = findings[0].span
        assert TEMPORAL_OPENER_DRAFT[start:end].lower().startswith("in today")

    def test_temporal_phrase_mid_paragraph_not_flagged(self):
        text = "The show thrives even in today's crowded market.\n\nIt earned that."
        assert stylo.check_temporal_openers(text) == []

    def test_uniform_paragraphs_flagged(self):
        findings = stylo.check_uniform_paragraphs(UNIFORM_PARAGRAPH_DRAFT)
        assert rule_ids(findings) == ["ai_tell.uniform_paragraphs"]
        assert findings[0].severity == "error"

    def test_varied_paragraphs_pass(self):
        assert stylo.check_uniform_paragraphs(CLEAN_DRAFT) == []

    def test_few_paragraphs_skipped(self):
        text = "One. Two. Three.\n\nFour. Five. Six."
        assert stylo.check_uniform_paragraphs(text) == []


# ---------------------------------------------------------------------------
# Participial chains, fronted openers, telemetry cram
# ---------------------------------------------------------------------------


class TestParticipialChains:
    def test_dense_participial_chains_flagged_with_exact_line_and_span(self):
        prefix = "---\ntitle: Test\n---\n\nPlain intro sentence here.\n"
        chain_line = (
            "The worker ran the batch, turning raw logs into tables, "
            "and pushing clean summaries into storage without manual help.\n"
        )
        # 5 lines -> 10 matches across ~420 words (~23.8/1k > 7.5).
        filler = " ".join(["plain word token here."] * 85)
        draft = prefix + (chain_line * 5) + "\n" + filler
        findings = stylo.check_participial_chains(draft)
        assert rule_ids(findings) == ["ai_tell.participial_chains"]
        f = findings[0]
        assert f.severity == "warning"
        assert f.line == 6
        assert draft[f.span[0] : f.span[1]] == ", turning"
        assert "10 matches" in f.message

    def test_clean_or_below_threshold_passes(self):
        # 7 matches across 450 words (< 8 count minimum) -> pass.
        chains = " ".join(["The tool ran fast, making progress quickly."] * 7)
        filler = " ".join(["alpha beta gamma delta epsilon."] * 80)
        assert stylo.check_participial_chains(f"{chains} {filler}") == []

        # 8 matches across 1200 words (6.67/1k <= 7.5) -> pass.
        chains8 = " ".join(["The tool ran fast, making progress quickly."] * 8)
        filler_long = " ".join(["alpha beta gamma delta epsilon."] * 230)
        assert stylo.check_participial_chains(f"{chains8} {filler_long}") == []

    def test_short_draft_and_code_blocks_skipped(self):
        # < 400 words even with 12 matches -> skipped.
        short = " ".join(["The tool ran, making progress."] * 12)
        assert stylo.check_participial_chains(short) == []

        # Participial matches inside fenced code block ignored.
        code_chains = "```text\n" + ("The tool ran, making progress, leaving traces.\n" * 10) + "```\n\n"
        filler = " ".join(["alpha beta gamma delta epsilon."] * 90)
        assert stylo.check_participial_chains(code_chains + filler) == []


class TestFrontedOpeners:
    def test_excessive_fronted_openers_flagged_with_line_and_span(self):
        prefix = "---\ntitle: Test\n---\n\nThe system booted cleanly.\n"
        fronted = [
            "Between March and April, the team shipped four builds.",
            "During the overnight run, three workers stalled.",
            "After the second migration, latency dropped sharply.",
            "Counting every retry, the job took six hours.",
        ]
        plain = [f"Regular sentence number {i} ran fine." for i in range(12)]
        # 4 / 17 = 23.5% > 10.0%.
        draft = prefix + "\n".join(fronted) + "\n" + "\n".join(plain)
        findings = stylo.check_fronted_openers(draft)
        assert rule_ids(findings) == ["ai_tell.fronted_openers"]
        f = findings[0]
        assert f.severity == "warning"
        assert f.line == 6
        assert draft[f.span[0] : f.span[1]] == "Between March and April,"
        assert "4/17" in f.message

    def test_clean_rate_and_short_draft_pass(self):
        # 1 / 15 = 6.7% <= 10.0% -> pass.
        clean = "Between runs, nothing failed. " + " ".join(["The test passed cleanly."] * 14)
        assert stylo.check_fronted_openers(clean) == []

        # 14 sentences (< 15 minimum), all fronted -> skipped.
        short = " ".join(["During the build, everything worked."] * 14)
        assert stylo.check_fronted_openers(short) == []


class TestTelemetryCram:
    def test_single_sentence_with_seven_numbers_flagged(self):
        draft = (
            "---\n"
            "title: Metrics\n"
            "---\n\n"
            "Normal lead sentence.\n"
            "The run logged 12 jobs, 34 passes, 56 warnings, 78 errors, 90 retries, 12.5 ms, and 99% uptime.\n"
        )
        findings = stylo.check_telemetry_cram(draft)
        assert rule_ids(findings) == ["ai_tell.telemetry_cram"]
        f = findings[0]
        assert f.severity == "warning"
        assert f.line == 6
        assert draft[f.span[0] : f.span[1]].startswith("The run logged 12 jobs")
        assert "7 numeric tokens" in f.message

    def test_two_sentences_with_six_numbers_flagged(self):
        s1 = "Batch 1 ran 10 tests, 20 checks, 30 files, 40 rules, and 50 ms."
        s2 = "Batch 2 ran 11 tests, 22 checks, 33 files, 44 rules, and 55 ms."
        findings = stylo.check_telemetry_cram(f"{s1}\n{s2}")
        assert rule_ids(findings) == ["ai_tell.telemetry_cram"]
        assert findings[0].line == 1
        assert "6 numeric tokens" in findings[0].message

    def test_single_six_number_sentence_and_skip_zones_pass(self):
        # One 6-number sentence is allowed (calibration anchor: 55-hours-of-codex).
        one_six = "Batch 1 ran 10 tests, 20 checks, 30 files, 40 rules, and 50 ms.\nClean follow-up."
        assert stylo.check_telemetry_cram(one_six) == []

        # Dense numbers inside tables and fenced code blocks are ignored.
        skip_heavy = (
            "| A | B | C | D | E | F | G | H |\n"
            "| 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |\n\n"
            "```text\n"
            "1 2 3 4 5 6 7 8 9 10.\n"
            "```\n\n"
            "Plain prose with 1 number.\n"
        )
        assert stylo.check_telemetry_cram(skip_heavy) == []


class TestNumericParagraphBoldListAndCodeCram:
    def test_numeric_paragraph_flags_ten_plus_numbers(self):
        dense_para = (
            "The run covered 14 tasks across 2 rounds. Score hit 12 out of 14 vs 11 out of 14. "
            "Main loop held 81.2% vs 34.4% across 6 calls and 15 workers costing $2.21 vs $1.95."
        )
        findings = stylo.check_numeric_paragraph(dense_para)
        assert rule_ids(findings) == ["ai_tell.numeric_paragraph"]
        assert findings[0].line == 1

    def test_numeric_paragraph_allows_under_ten_and_tables(self):
        ok_para = "We ran 10 tests across 2 rounds and got 81% vs 34% with 2 bugs found."
        assert stylo.check_numeric_paragraph(ok_para) == []

        table_only = "| A | B | C | D | E |\n|---|---|---|---|---|\n| 1 | 2 | 3 | 4 | 5 |\n| 6 | 7 | 8 | 9 | 10 |\n"
        assert stylo.check_numeric_paragraph(table_only) == []

    def test_bold_lead_list_flags_two_or_more_items(self):
        draft = "Intro line.\n\n1. **Skill attachments.** First item.\n2. **Intent alignment.** Second item.\n"
        findings = stylo.check_bold_lead_list(draft)
        assert rule_ids(findings) == ["ai_tell.bold_lead_list"]
        assert findings[0].line == 3

    def test_bold_lead_list_ignores_plain_lists_and_fences(self):
        plain = "- `fan-out`: first item.\n- `worktree`: second item.\n"
        assert stylo.check_bold_lead_list(plain) == []

        fenced = "```markdown\n1. **One**: a\n2. **Two**: b\n```\n"
        assert stylo.check_bold_lead_list(fenced) == []

    def test_code_list_cram_flags_seven_plus_inline_code_spans(self):
        cram = (
            "The rest landed in `frontend`, `game-dev`, `data`, `testing`, "
            "`research`, `workflow`, `toolkit`, and `writing`."
        )
        findings = stylo.check_code_list_cram(cram)
        assert rule_ids(findings) == ["ai_tell.code_list_cram"]
        assert findings[0].line == 1

    def test_code_list_cram_allows_six_or_fewer_and_skips_tables(self):
        ok = "We kept `a`, `b`, `c`, `d`, `e`, and `f`."
        assert stylo.check_code_list_cram(ok) == []

        in_table = "| `a` | `b` | `c` | `d` | `e` | `f` | `g` | `h` |\n"
        assert stylo.check_code_list_cram(in_table) == []


# ---------------------------------------------------------------------------
# Profile decay
# ---------------------------------------------------------------------------


class TestDecay:
    def test_stale_profile_warns_advisory(self):
        profile = {"analyzed_at": "2025-01-01T00:00:00+00:00", "refresh_after_days": 30}
        findings = stylo.check_decay(profile, now=NOW)
        assert rule_ids(findings) == ["profile.stale"]
        assert findings[0].severity == "advisory"

    def test_fresh_profile_passes(self):
        profile = {"analyzed_at": "2026-06-01T00:00:00+00:00", "refresh_after_days": 90}
        assert stylo.check_decay(profile, now=NOW) == []

    def test_profile_without_metadata_skipped(self):
        assert stylo.check_decay({}, now=NOW) == []

    def test_zulu_timestamp_accepted(self):
        profile = {"analyzed_at": "2025-01-01T00:00:00Z", "refresh_after_days": 30}
        assert rule_ids(stylo.check_decay(profile, now=NOW)) == ["profile.stale"]


# ---------------------------------------------------------------------------
# Orchestration + add-only compatibility
# ---------------------------------------------------------------------------


class TestCheckDraft:
    def test_planted_violations_all_detected(self, varied_profile):
        planted = "\n\n".join(
            [
                "In today's fast-paced world, every show fights for attention.",
                "It's not about the winning, it's about the story.",
                UNIFORM_PARAGRAPH_DRAFT,
            ]
        )
        findings = stylo.check_draft(varied_profile, planted, now=NOW)
        ids = set(rule_ids(findings))
        assert {"ai_tell.temporal_opener", "ai_tell.corrective_antithesis", "ai_tell.uniform_paragraphs"} <= ids

    def test_clean_draft_passes(self, varied_profile):
        findings = stylo.check_draft(varied_profile, CLEAN_DRAFT, now=NOW)
        assert [f for f in findings if f.severity in ("error", "warning")] == []

    def test_legacy_profile_without_new_fields_still_valid(self):
        legacy = json.loads((Path(__file__).parent / "fixtures" / "expected_voice_profile.json").read_text())
        findings = stylo.check_draft(legacy, CLEAN_DRAFT, now=NOW)
        assert [f for f in findings if f.severity in ("error", "warning")] == []

    def test_stale_profile_advisory_does_not_block(self, varied_profile):
        varied_profile["analyzed_at"] = "2020-01-01T00:00:00+00:00"
        findings = stylo.check_draft(varied_profile, CLEAN_DRAFT, now=NOW)
        assert rule_ids(findings) == ["profile.stale"]
        assert stylo.verdict(findings) == "pass"

    def test_finding_dict_shape(self, varied_profile):
        findings = stylo.check_draft(varied_profile, ANTITHESIS_DRAFT, now=NOW)
        d = findings[0].to_dict()
        assert set(d) == {"rule_id", "severity", "span", "line", "message"}
        assert d["span"] == {"start": d["span"]["start"], "end": d["span"]["end"]}

    def test_check_draft_wires_new_deterministic_lenses(self):
        profile = {
            "stylometry": {
                "burstiness": {"mean_length": 12.58, "stdev": 8.38, "band": {"min": 4.19, "max": 12.57}},
                "contractions": {"rate": 0.673},
            }
        }
        # Long (>1200 words, 22 uniform 2-sentence paragraphs, 0 >=4-sentence paras, 0 1-sentence pivots,
        # mean > 17 words, 0 contractions, >10% fronted openers, >7.5/1k participial chains, 7-number sentence).
        para = (
            "During the overnight migration, the pipeline processed every queue item quickly, "
            "leaving clean checkpoints on disk, and writing final summaries for review. "
            "After the second pass, the scheduler verified every shard boundary cleanly, "
            "turning raw traces into structured reports without manual effort."
        )
        cram = "The final audit counted 11 nodes, 22 shards, 33 jobs, 44 retries, 55 warnings, 66 files, and 77 ms."
        draft = "\n\n".join([para] * 30 + [f"{para.split('. ')[0]}. {cram}"])
        ids = set(rule_ids(stylo.check_draft(profile, draft, now=NOW)))
        assert {
            "sentence.mean_length",
            "structure.paragraph_ceiling",
            "structure.missing_short_pivots",
            "contractions.density",
            "ai_tell.participial_chains",
            "ai_tell.fronted_openers",
            "ai_tell.telemetry_cram",
        } <= ids


# ---------------------------------------------------------------------------
# Profile build
# ---------------------------------------------------------------------------


class TestBuildBandProfile:
    def test_fields_present_and_add_only(self):
        profile = stylo.build_band_profile([VARIED_CORPUS], refresh_after_days=60, analyzed_at=NOW)
        assert profile["analyzed_at"] == "2026-06-12T00:00:00+00:00"
        assert profile["refresh_after_days"] == 60
        sty = profile["stylometry"]
        assert sty["burstiness"]["mean_length"] > 0
        assert sty["burstiness"]["band"]["min"] < sty["burstiness"]["band"]["max"]
        assert sty["punctuation"]["em_dash"]["class"] == "never"
        assert "contractions" in sty

    def test_band_unwraps_blockquote_collection_samples(self):
        sample = (
            "# HN Comments\n\n"
            "Source: Hacker News\n"
            "Context: Technical takes\n\n"
            "---\n\n"
            "## On Tools (Pushback)\n\n"
            "> \"Quoted article excerpt — with em-dashes — that isn't the author's prose\"\n"
            ">\n"
            "> > Nested quote from another commenter (with parenthetical)\n"
            ">\n"
            "> I don't think that's how it works at all. It's way simpler.\n"
            ">\n"
            "> You build a deterministic tool and wrap it in a skill, then let the agent invoke it when needed.\n"
            "> We're not reinventing anything here. That's the whole point.\n"
        )
        profile = stylo.build_band_profile([sample], analyzed_at=NOW)
        sty = profile["stylometry"]
        assert sty["punctuation"]["em_dash"]["class"] == "never"
        assert sty["punctuation"]["semicolon"]["class"] == "never"
        assert sty["punctuation"]["parenthetical"]["class"] == "never"
        assert sty["contractions"]["contracted"] == 5
        assert sty["contractions"]["rate"] == 1.0
        assert sty["burstiness"]["stdev"] > 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
    )


class TestCli:
    def test_band_command(self, tmp_path):
        sample = tmp_path / "s1.md"
        sample.write_text(VARIED_CORPUS)
        result = run_cli("band", "--samples", str(sample), "--analyzed-at", "2026-06-12T00:00:00+00:00")
        assert result.returncode == 0, result.stderr
        profile = json.loads(result.stdout)
        assert "stylometry" in profile
        assert profile["refresh_after_days"] == 90

    def test_check_clean_exits_zero(self, tmp_path):
        sample = tmp_path / "s1.md"
        sample.write_text(VARIED_CORPUS)
        band = run_cli("band", "--samples", str(sample), "--analyzed-at", "2026-06-12T00:00:00+00:00")
        profile = tmp_path / "profile.json"
        profile.write_text(band.stdout)
        draft = tmp_path / "draft.md"
        draft.write_text(CLEAN_DRAFT)
        result = run_cli(
            "check", "--profile", str(profile), "--draft", str(draft), "--now", "2026-06-12T00:00:00+00:00"
        )
        assert result.returncode == 0, result.stdout
        payload = json.loads(result.stdout)
        assert payload["verdict"] == "pass"

    def test_check_violations_exit_one(self, tmp_path):
        sample = tmp_path / "s1.md"
        sample.write_text(VARIED_CORPUS)
        band = run_cli("band", "--samples", str(sample), "--analyzed-at", "2026-06-12T00:00:00+00:00")
        profile = tmp_path / "profile.json"
        profile.write_text(band.stdout)
        draft = tmp_path / "draft.md"
        draft.write_text(ANTITHESIS_DRAFT)
        result = run_cli(
            "check", "--profile", str(profile), "--draft", str(draft), "--now", "2026-06-12T00:00:00+00:00"
        )
        assert result.returncode == 1
        payload = json.loads(result.stdout)
        assert payload["verdict"] == "fail"
        assert payload["findings"][0]["rule_id"] == "ai_tell.corrective_antithesis"

    def test_check_stale_profile_exits_zero(self, tmp_path):
        sample = tmp_path / "s1.md"
        sample.write_text(VARIED_CORPUS)
        band = run_cli("band", "--samples", str(sample), "--analyzed-at", "2020-01-01T00:00:00+00:00")
        profile = tmp_path / "profile.json"
        profile.write_text(band.stdout)
        draft = tmp_path / "draft.md"
        draft.write_text(CLEAN_DRAFT)
        result = run_cli(
            "check", "--profile", str(profile), "--draft", str(draft), "--now", "2026-06-12T00:00:00+00:00"
        )
        assert result.returncode == 0
        payload = json.loads(result.stdout)
        assert [f["rule_id"] for f in payload["findings"]] == ["profile.stale"]

    def test_check_legacy_profile_flags_contractions_semicolon_and_curly_quotes(self, tmp_path):
        profile = tmp_path / "legacy.json"
        profile.write_text(
            json.dumps(
                {
                    "meta": {"total_sentences": 400},
                    "sentence_metrics": {"variance": 9.2},
                    "punctuation_metrics": {"em_dash_count": 0, "semicolon_rate": 0.0},
                    "word_metrics": {"contraction_rate": 0.72},
                }
            )
        )
        draft = tmp_path / "draft.md"
        draft.write_text(
            f"{ZERO_CONTRACTION_DRAFT}\n\n"
            "This clause uses a semicolon; that breaks the author rule.\n"
            "And here are \u201ccurly\u201d quotes.\n"
        )
        result = run_cli("check", "--profile", str(profile), "--draft", str(draft))
        assert result.returncode == 1
        payload = json.loads(result.stdout)
        assert payload["verdict"] == "fail"
        ids = {f["rule_id"] for f in payload["findings"]}
        assert {"contractions.rate", "punctuation.semicolon", "ai_tell.curly_quotes"} <= ids
