#!/usr/bin/env python3
"""Deterministic stylometry lenses for the voice system.

ADR voice-stylometry-upgrade. Deterministic lenses plus decay metadata:
1. Burstiness band & mean sentence length — sentence-length variance band and
   mean-length ceiling measured from the author corpus.
2. Punctuation profile — em-dash/semicolon/parenthetical rates classified as
   never/rare/habitual; drafts that deviate from the author's class are flagged.
3. Contraction rate & density — contracted vs. uncontracted ratio and
   opportunity density measured against the author's baseline.
4. Paragraph structure — long-form prose paragraph ceiling and short-pivot
   cadence checks (excluding bullet/numbered list blocks).
5. Inverse AI-tell detectors — corrective antithesis ("not X, it's Y"),
   throat-clearing temporal openers, uniform paragraph shapes, curly quotes,
   trailing participial chains, fronted qualifier openers, and telemetry cram.

Markdown skip zones (YAML frontmatter, fenced code blocks, inline code, HTML
comments/disclosures, horizontal rules, tables, headings, and blockquotes) are
blanked in-place with spaces so character spans and line numbers match the
original file verbatim.

Decay: profiles carry analyzed_at + refresh_after_days; a stale profile emits
an advisory finding that never blocks (verdict stays "pass").

Usage:
    python3 scripts/voice-stylometry.py band --samples s1.md s2.md \
        [--refresh-after-days 90] [--analyzed-at ISO] > stylometry.json
    python3 scripts/voice-stylometry.py check --profile profile.json \
        --draft draft.md [--now ISO]

Exit codes (check): 0 = pass (advisory findings allowed), 1 = fail, 2 = usage error.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# Severity ladder: error/warning fail the check; advisory never blocks.
BLOCKING_SEVERITIES = ("error", "warning")

# Punctuation class thresholds (rate = marks per sentence).
RARE_THRESHOLD = 0.15

# Burstiness band: corpus stdev s -> accepted draft stdev in [0.5*s, 1.5*s].
BAND_LOW_FACTOR = 0.5
BAND_HIGH_FACTOR = 1.5
MIN_SENTENCES_FOR_BURSTINESS = 4

# Mean sentence length ceiling: max(15.5, round(author_mean * 1.35, 2)).
MIN_SENTENCES_FOR_MEAN_LENGTH = 15
MEAN_SENTENCE_LENGTH_FLOOR = 15.5
MEAN_SENTENCE_LENGTH_FACTOR = 1.35

# Paragraph structure thresholds for long-form prose.
MIN_WORDS_FOR_PARAGRAPH_STRUCTURE = 700
MIN_PARAGRAPHS_FOR_STRUCTURE = 12
LONG_PARAGRAPH_MIN_SENTENCES = 4
MIN_WORDS_FOR_SHORT_PIVOTS = 1200
MIN_SHORT_PIVOT_PARAGRAPHS = 2

# Contraction-rate and contraction-density enforcement thresholds.
MIN_CONTRACTION_BASELINE = 0.40
MIN_CONTRACTION_OPPORTUNITIES = 10
CONTRACTION_FLOOR_FACTOR = 0.4
MIN_CONTRACTION_DENSITY_BASELINE = 0.50
MIN_WORDS_FOR_CONTRACTION_DENSITY = 600
MIN_CONTRACTION_DENSITY_PER_100 = 1.50

# Uniform-paragraph tell: need this many paragraphs, each with >= 2 sentences,
# all with the same sentence count.
MIN_PARAGRAPHS_FOR_UNIFORMITY = 4

# Trailing participial chain thresholds (", [verb]-ing").
MIN_WORDS_FOR_PARTICIPIAL_CHAINS = 400
MIN_PARTICIPIAL_CHAIN_COUNT = 8
MAX_PARTICIPIAL_CHAIN_RATE_PER_1K = 7.5

# Fronted qualifier opener thresholds.
MIN_SENTENCES_FOR_FRONTED_OPENERS = 15
MAX_FRONTED_OPENER_PCT = 10.0

# Telemetry cram thresholds (numeric tokens per sentence / per paragraph).
TELEMETRY_CRAM_SINGLE_SENTENCE = 7
TELEMETRY_CRAM_MULTI_SENTENCE = 6
TELEMETRY_CRAM_MULTI_COUNT = 2
NUMERIC_PARAGRAPH_MAX = 10

# Formatting & inline-code inventory cram thresholds.
BOLD_LEAD_LIST_MIN = 2
CODE_LIST_CRAM_MAX = 7

DEFAULT_REFRESH_AFTER_DAYS = 90

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_PARAGRAPH_SPLIT = re.compile(r"\n\s*\n")

# Markdown skip-zone patterns.
_YAML_FRONTMATTER = re.compile(r"\A---[ \t]*\r?\n(?:.*?\r?\n)?---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_FENCE_OPEN_BT = re.compile(r"^[ \t]{0,3}(`{3,})[^`\r\n]*\r?\n?$")
_FENCE_OPEN_TILDE = re.compile(r"^[ \t]{0,3}(~{3,})[^\r\n]*\r?\n?$")
_HORIZONTAL_RULE = re.compile(r"^[ \t]{0,3}(?:(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})[ \t]*\r?\n?$")
_BLOCKQUOTE_LINE = re.compile(r"^[ \t]{0,3}>")
_NESTED_BLOCKQUOTE_LINE = re.compile(r"^[ \t]{0,3}>[ \t]*>")
_ATX_HEADING = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+")
_TABLE_ROW = re.compile(r"^[ \t]*\|.*\|[ \t]*\r?\n?$")
_SAMPLE_META_LINE = re.compile(r"^[ \t]*(?:Source|Context):[ \t]+", re.IGNORECASE)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_HTML_DETAILS = re.compile(r"<details\b[^>]*>.*?</details>", re.DOTALL | re.IGNORECASE)
_HTML_TAG = re.compile(r"<[a-zA-Z/][^>\r\n]*>")
_INLINE_CODE = re.compile(r"(`+)(?!`)([^\r\n]+?)(?<!`)\1(?!`)")
_MD_LINK_TARGET = re.compile(r"(?<=\])\([^)\r\n]+\)")
_BOLD_LEAD_LIST = re.compile(r"^[ \t]*(?:[-*+]|\d+\.)[ \t]+\*\*[^*\r\n]+\*\*", re.MULTILINE)

# Curly apostrophe and en dash spelled as escapes so the regexes match
# typographic drafts without tripping ambiguous-Unicode lint (RUF001).
_APO = "'\u2019"
_CURLY_QUOTES = re.compile(r"[\u2018\u2019\u201c\u201d]")
_CONTRACTED = re.compile(
    rf"\b(?:"
    rf"(?:do|did|does|is|are|was|were|have|has|had|wo|would|could|should|ca|ai|must|need|might|sha)n[{_APO}]t"
    rf"|i[{_APO}](?:m|ve|ll|d)"
    rf"|(?:you|we|they)[{_APO}](?:re|ve|ll|d)"
    rf"|(?:he|she|it|that|there|here|what|who|where|when|why|how)[{_APO}](?:s|ll|d)"
    rf"|let[{_APO}]s"
    rf"|(?:would|could|should|might|must)[{_APO}]ve"
    rf")\b",
    re.IGNORECASE,
)
_UNCONTRACTED = re.compile(
    r"\b(?:"
    r"(?:do|did|does|is|are|was|were|have|has|had|will|would|could|should|can|must)\s+not"
    r"|cannot"
    r"|i\s+(?:am|have|will|would)"
    r"|(?:you|we|they)\s+(?:are|have|will|would)"
    r"|(?:he|she|it|that|there|here|what|who|where|when|why|how)\s+(?:is|will|would)"
    r"|let\s+us"
    r"|(?:would|could|should|might|must)\s+have"
    r")\b",
    re.IGNORECASE,
)
# "not X, it's Y" within one sentence.
_ANTITHESIS_INLINE = re.compile(
    rf"\bnot\s+(?:just\s+|only\s+|merely\s+|about\s+)?[\w{_APO}-]+(?:\s+[\w{_APO}-]+){{0,6}}"
    rf"\s*[,;—\u2013]\s*(?:it|that|this|they)(?:[{_APO}]s|[{_APO}]re|\s+is|\s+was|\s+are)\b",
    re.IGNORECASE,
)
# "It is not X. It is Y." across a sentence boundary.
_ANTITHESIS_PAIR = re.compile(
    rf"\b(?:it|this|that)(?:[{_APO}]s|\s+is)\s+not\b[^.!?\n]{{0,80}}[.!?]\s+(?:it|this|that)(?:[{_APO}]s|\s+is)\b",
    re.IGNORECASE,
)
_TEMPORAL_OPENER = re.compile(
    r"^(?:in\s+today'?s|in\s+an\s+era|in\s+a\s+world|in\s+recent\s+(?:years|months|times)"
    r"|in\s+the\s+(?:modern|digital|current)\s+(?:age|era|world|landscape)"
    r"|as\s+we\s+(?:move|navigate|enter)|nowadays|now\s+more\s+than\s+ever)\b",
    re.IGNORECASE,
)
_EM_DASH = re.compile(r"—|--")
_LIST_BLOCK = re.compile(r"^(?:[-*+]|\d+\.)\s")
_PARTICIPIAL_CHAIN = re.compile(r",\s+(?:and\s+)?([a-z]{3,}ing)\b", re.IGNORECASE)
_FRONTED_OPENER = re.compile(
    r"^(?:Between|During|Before|After|Across|Within|Without|Inside|Outside|Under|Over|Through"
    r"|For|In|On|At|By|From|With|To"
    r"|Counting|Moving|Keeping|Deleting|Retiring|Folding|Reading|Running|Watching"
    r"|Replacing|Passing|Asking|Picking|Writing)\b[^.!?\n]{2,60},",
    re.IGNORECASE,
)
_NUMERIC_TOKEN = re.compile(r"\b\d+(?:[.,:/]\d+)*%?\b")


@dataclass
class Finding:
    """One structured violation: rule, location, severity, human message."""

    rule_id: str
    severity: str
    span: tuple[int, int]
    line: int
    message: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize this finding to a JSON-compatible dictionary."""
        return {
            "rule_id": self.rule_id,
            "severity": self.severity,
            "span": {"start": self.span[0], "end": self.span[1]},
            "line": self.line,
            "message": self.message,
        }


# ---------------------------------------------------------------------------
# Text primitives & markdown skip-zone sanitizer
# ---------------------------------------------------------------------------


def _as_float(value: Any) -> float | None:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    return None


def _blank_keeping_newlines(text: str) -> str:
    return re.sub(r"[^\n]", " ", text)


def _blank_match(match: re.Match[str]) -> str:
    return _blank_keeping_newlines(match.group(0))


def sanitize_markdown(text: str, *, strip_blockquotes: bool = True) -> str:
    """Blank markdown non-prose zones with spaces while preserving offsets and line numbers.

    Stripped zones: YAML frontmatter, fenced code blocks, HTML comments and
    ``<details>`` disclosure blocks, HTML tags, horizontal rules, markdown
    table rows, ATX headings, inline code spans, markdown link URL targets,
    and (when *strip_blockquotes* is True) markdown blockquote lines.
    Plain-text inputs are returned unchanged.
    """
    cleaned = _YAML_FRONTMATTER.sub(_blank_match, text, count=1)

    out_lines: list[str] = []
    in_fence: tuple[str, int] | None = None
    for line in cleaned.splitlines(keepends=True):
        if in_fence is None:
            open_match = _FENCE_OPEN_BT.match(line) or _FENCE_OPEN_TILDE.match(line)
            if open_match:
                marker = open_match.group(1)
                in_fence = (marker[0], len(marker))
                out_lines.append(_blank_keeping_newlines(line))
                continue
        else:
            fence_char, fence_len = in_fence
            stripped = line.lstrip(" \t")
            indent = len(line) - len(stripped)
            if indent <= 3 and stripped.startswith(fence_char * fence_len):
                rest = stripped.lstrip(fence_char)
                if rest.strip() == "":
                    in_fence = None
            out_lines.append(_blank_keeping_newlines(line))
            continue

        if (
            _HORIZONTAL_RULE.match(line)
            or _TABLE_ROW.match(line)
            or _ATX_HEADING.match(line)
            or (strip_blockquotes and _BLOCKQUOTE_LINE.match(line))
        ):
            out_lines.append(_blank_keeping_newlines(line))
        else:
            out_lines.append(line)

    cleaned = "".join(out_lines)
    cleaned = _HTML_COMMENT.sub(_blank_match, cleaned)
    cleaned = _HTML_DETAILS.sub(_blank_match, cleaned)
    cleaned = _HTML_TAG.sub(_blank_match, cleaned)
    cleaned = _INLINE_CODE.sub(_blank_match, cleaned)
    cleaned = _MD_LINK_TARGET.sub(_blank_match, cleaned)
    return cleaned


def _prepare_sample_text(text: str) -> str:
    """Sanitize an author sample, unwrapping blockquote-collection files when needed."""
    no_fm = _YAML_FRONTMATTER.sub("", text, count=1)
    single_bq: list[str] = []
    regular_prose = 0
    in_fence: tuple[str, int] | None = None

    for line in no_fm.splitlines():
        if in_fence is None:
            open_match = _FENCE_OPEN_BT.match(line) or _FENCE_OPEN_TILDE.match(line)
            if open_match:
                marker = open_match.group(1)
                in_fence = (marker[0], len(marker))
                continue
        else:
            fence_char, fence_len = in_fence
            stripped = line.lstrip(" \t")
            indent = len(line) - len(stripped)
            if (
                indent <= 3
                and stripped.startswith(fence_char * fence_len)
                and stripped.lstrip(fence_char).strip() == ""
            ):
                in_fence = None
            continue

        stripped = line.strip()
        if not stripped:
            continue
        if _NESTED_BLOCKQUOTE_LINE.match(line):
            continue
        if _BLOCKQUOTE_LINE.match(line):
            inner = line.lstrip(" \t")[1:].lstrip()
            if not inner:
                single_bq.append("")
                continue
            # Skip standalone double-quoted article excerpts inside comment collections.
            if inner.startswith('"') and inner.endswith('"') and len(inner) > 20:
                continue
            single_bq.append(inner)
            continue
        if (
            _HORIZONTAL_RULE.match(line)
            or _ATX_HEADING.match(line)
            or _TABLE_ROW.match(line)
            or _SAMPLE_META_LINE.match(line)
        ):
            continue
        regular_prose += 1

    if single_bq and regular_prose == 0:
        return sanitize_markdown("\n".join(single_bq), strip_blockquotes=False)
    return sanitize_markdown(text, strip_blockquotes=True)


def split_sentences(text: str) -> list[str]:
    """Split text into sentences on terminal punctuation. Deterministic, no NLP."""
    parts = _SENTENCE_SPLIT.split(text.strip())
    return [p.strip() for p in parts if p.strip()]


def _sentences_with_offsets(text: str) -> list[tuple[int, str]]:
    """Return (start_offset, sentence_text) pairs aligned with split_sentences()."""
    sentences: list[tuple[int, str]] = []
    pos = 0
    for m in _SENTENCE_SPLIT.finditer(text):
        chunk = text[pos : m.start()]
        stripped = chunk.strip()
        if stripped:
            lead = len(chunk) - len(chunk.lstrip())
            sentences.append((pos + lead, stripped))
        pos = m.end()
    tail = text[pos:]
    stripped = tail.strip()
    if stripped:
        lead = len(tail) - len(tail.lstrip())
        sentences.append((pos + lead, stripped))
    return sentences


def sentence_word_counts(text: str) -> list[int]:
    """Return word counts for each sentence in *text*."""
    return [len(s.split()) for s in split_sentences(text)]


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _doc_finding(rule_id: str, severity: str, text: str, message: str) -> Finding:
    return Finding(rule_id=rule_id, severity=severity, span=(0, len(text)), line=1, message=message)


# ---------------------------------------------------------------------------
# Lens 1: burstiness band
# ---------------------------------------------------------------------------


def _stdev(values: list[int]) -> float:
    return statistics.pstdev(values) if len(values) >= 2 else 0.0


def compute_burstiness(sample_texts: list[str]) -> dict[str, Any]:
    """Pool sentence lengths across the corpus; band = [0.5*stdev, 1.5*stdev]."""
    lengths: list[int] = []
    for text in sample_texts:
        lengths.extend(sentence_word_counts(_prepare_sample_text(text)))
    stdev = round(_stdev(lengths), 2)
    mean_length = round(float(statistics.mean(lengths)), 2) if lengths else 0.0
    return {
        "mean_length": mean_length,
        "stdev": stdev,
        "band": {
            "min": round(BAND_LOW_FACTOR * stdev, 2),
            "max": round(BAND_HIGH_FACTOR * stdev, 2),
        },
    }


def _resolve_mean_sentence_length(profile: dict[str, Any]) -> float | None:
    stylometry = profile.get("stylometry")
    if isinstance(stylometry, dict):
        burstiness = stylometry.get("burstiness")
        if isinstance(burstiness, dict):
            mean_length = _as_float(burstiness.get("mean_length"))
            if mean_length is not None and mean_length > 0:
                return mean_length
    sentence_metrics = profile.get("sentence_metrics")
    if isinstance(sentence_metrics, dict):
        avg = _as_float(sentence_metrics.get("average_length"))
        if avg is not None and avg > 0:
            return avg
    return None


def check_mean_sentence_length(profile: dict[str, Any], draft: str) -> list[Finding]:
    """Flag drafts whose mean sentence length exceeds the author's calibrated ceiling."""
    author_mean = _resolve_mean_sentence_length(profile)
    if author_mean is None:
        return []
    clean = sanitize_markdown(draft)
    counts = sentence_word_counts(clean)
    if len(counts) < MIN_SENTENCES_FOR_MEAN_LENGTH:
        return []
    draft_mean = round(float(statistics.mean(counts)), 2)
    ceiling = max(MEAN_SENTENCE_LENGTH_FLOOR, round(author_mean * MEAN_SENTENCE_LENGTH_FACTOR, 2))
    if draft_mean <= ceiling:
        return []
    return [
        _doc_finding(
            "sentence.mean_length",
            "warning",
            clean,
            f"mean sentence length {draft_mean} words exceeds ceiling {ceiling} (author mean {author_mean})",
        )
    ]


def _resolve_burstiness_band(profile: dict[str, Any]) -> dict[str, float] | None:
    stylometry = profile.get("stylometry")
    if isinstance(stylometry, dict):
        burstiness = stylometry.get("burstiness")
        if isinstance(burstiness, dict):
            band = burstiness.get("band")
            if isinstance(band, dict):
                low = _as_float(band.get("min"))
                high = _as_float(band.get("max"))
                if low is not None and high is not None:
                    return {"min": low, "max": high}
    sentence_metrics = profile.get("sentence_metrics")
    if isinstance(sentence_metrics, dict):
        variance = _as_float(sentence_metrics.get("variance"))
        if variance is not None and variance > 0:
            return {
                "min": round(BAND_LOW_FACTOR * variance, 2),
                "max": round(BAND_HIGH_FACTOR * variance, 2),
            }
    return None


def check_burstiness(profile: dict[str, Any], draft: str) -> list[Finding]:
    """Flag drafts whose sentence-length stdev falls outside the author band."""
    band = _resolve_burstiness_band(profile)
    if not band:
        return []
    clean = sanitize_markdown(draft)
    counts = sentence_word_counts(clean)
    if len(counts) < MIN_SENTENCES_FOR_BURSTINESS:
        return []
    draft_stdev = round(_stdev(counts), 2)
    if band["min"] <= draft_stdev <= band["max"]:
        return []
    return [
        _doc_finding(
            "burstiness.band",
            "warning",
            clean,
            f"sentence-length stdev {draft_stdev} outside author band "
            f"[{band['min']}, {band['max']}] (uniform length is an AI tell)",
        )
    ]


# ---------------------------------------------------------------------------
# Lens 2: punctuation profile
# ---------------------------------------------------------------------------


def classify_rate(rate: float) -> str:
    """Classify a per-sentence punctuation rate as never, rare, or habitual."""
    if rate == 0:
        return "never"
    if rate <= RARE_THRESHOLD:
        return "rare"
    return "habitual"


def _punctuation_rates(text: str) -> dict[str, float]:
    sentences = max(len(split_sentences(text)), 1)
    return {
        "em_dash": len(_EM_DASH.findall(text)) / sentences,
        "semicolon": text.count(";") / sentences,
        "parenthetical": text.count("(") / sentences,
    }


def compute_punctuation(sample_texts: list[str]) -> dict[str, dict[str, Any]]:
    """Per-mark rate (marks per sentence) and never/rare/habitual class."""
    corpus = "\n".join(_prepare_sample_text(text) for text in sample_texts)
    rates = _punctuation_rates(corpus)
    return {mark: {"rate": round(rate, 3), "class": classify_rate(rate)} for mark, rate in rates.items()}


def _resolve_punctuation_profile(profile: dict[str, Any]) -> dict[str, dict[str, Any]] | None:
    stylometry = profile.get("stylometry")
    if isinstance(stylometry, dict):
        punct = stylometry.get("punctuation")
        if isinstance(punct, dict) and punct:
            return punct
    legacy = profile.get("punctuation_metrics")
    if not isinstance(legacy, dict):
        return None
    resolved: dict[str, dict[str, Any]] = {}
    semicolon_rate = _as_float(legacy.get("semicolon_rate"))
    if semicolon_rate is not None:
        resolved["semicolon"] = {"rate": round(semicolon_rate, 3), "class": classify_rate(semicolon_rate)}
    em_dash_rate = _as_float(legacy.get("em_dash_rate"))
    em_dash_count = _as_float(legacy.get("em_dash_count"))
    if em_dash_rate is not None:
        resolved["em_dash"] = {"rate": round(em_dash_rate, 3), "class": classify_rate(em_dash_rate)}
    elif em_dash_count is not None:
        if em_dash_count == 0:
            rate = 0.0
        else:
            meta = profile.get("meta")
            total_sentences = _as_float(meta.get("total_sentences")) if isinstance(meta, dict) else None
            rate = (
                em_dash_count / total_sentences
                if total_sentences is not None and total_sentences > 0
                else em_dash_count
            )
        resolved["em_dash"] = {"rate": round(rate, 3), "class": classify_rate(rate)}
    return resolved or None


def check_punctuation(profile: dict[str, Any], draft: str) -> list[Finding]:
    """Flag marks whose draft class deviates from the author's class."""
    punct = _resolve_punctuation_profile(profile)
    if not punct:
        return []
    clean = sanitize_markdown(draft)
    findings: list[Finding] = []
    draft_rates = _punctuation_rates(clean)
    for mark, expected in punct.items():
        if mark not in draft_rates or not isinstance(expected, dict) or "class" not in expected:
            continue
        expected_class = expected["class"]
        draft_class = classify_rate(draft_rates[mark])
        if expected_class == "rare" and draft_class == "never":
            continue
        if draft_class != expected_class:
            findings.append(
                _doc_finding(
                    f"punctuation.{mark}",
                    "warning",
                    clean,
                    f"{mark} usage is {draft_class} in draft but {expected_class} for this author",
                )
            )
    return findings


# ---------------------------------------------------------------------------
# Lens 3: contraction rate
# ---------------------------------------------------------------------------


def _count_contractions(text: str) -> tuple[int, int]:
    contracted = len(_CONTRACTED.findall(text))
    uncontracted = len(_UNCONTRACTED.findall(text))
    return contracted, uncontracted


def compute_contractions(sample_texts: list[str]) -> dict[str, Any]:
    """Compute contracted vs. uncontracted counts and contraction rate across samples."""
    corpus = "\n".join(_prepare_sample_text(text) for text in sample_texts)
    contracted, uncontracted = _count_contractions(corpus)
    total = contracted + uncontracted
    rate = round(contracted / total, 3) if total > 0 else 0.0
    return {
        "rate": rate,
        "contracted": contracted,
        "uncontracted": uncontracted,
        "opportunities": total,
    }


def _resolve_contraction_baseline(profile: dict[str, Any]) -> float | None:
    stylometry = profile.get("stylometry")
    if isinstance(stylometry, dict):
        contractions = stylometry.get("contractions")
        if isinstance(contractions, dict):
            rate = _as_float(contractions.get("rate"))
            if rate is not None:
                return rate
    word_metrics = profile.get("word_metrics")
    if isinstance(word_metrics, dict):
        return _as_float(word_metrics.get("contraction_rate"))
    return None


def check_contractions(profile: dict[str, Any], draft: str) -> list[Finding]:
    """Flag drafts with low contraction rate or sparse contraction opportunities."""
    baseline = _resolve_contraction_baseline(profile)
    if baseline is None:
        return []
    clean = sanitize_markdown(draft)
    contracted, uncontracted = _count_contractions(clean)
    total = contracted + uncontracted
    findings: list[Finding] = []
    if baseline >= MIN_CONTRACTION_BASELINE and total >= MIN_CONTRACTION_OPPORTUNITIES:
        draft_rate = contracted / total
        floor = CONTRACTION_FLOOR_FACTOR * baseline
        if draft_rate < floor:
            findings.append(
                _doc_finding(
                    "contractions.rate",
                    "warning",
                    clean,
                    f"contraction rate {draft_rate:.2f} ({contracted}/{total}) below floor "
                    f"{floor:.2f} (author baseline {baseline:.2f})",
                )
            )
    words = len(clean.split())
    if baseline >= MIN_CONTRACTION_DENSITY_BASELINE and words >= MIN_WORDS_FOR_CONTRACTION_DENSITY:
        density = 100.0 * total / words
        if density < MIN_CONTRACTION_DENSITY_PER_100:
            findings.append(
                _doc_finding(
                    "contractions.density",
                    "warning",
                    clean,
                    f"contraction opportunity density {density:.2f}/100 words ({total} in {words} words) "
                    f"below {MIN_CONTRACTION_DENSITY_PER_100:.2f} (author baseline {baseline:.2f})",
                )
            )
    return findings


def check_paragraph_structure(draft: str) -> list[Finding]:
    """Flag long-form prose missing multi-sentence depth or single-sentence pivots."""
    clean = sanitize_markdown(draft)
    words = len(clean.split())
    if words < MIN_WORDS_FOR_PARAGRAPH_STRUCTURE:
        return []
    prose_paras = [(offset, para) for offset, para in _paragraphs_with_offsets(clean) if not _LIST_BLOCK.match(para)]
    if len(prose_paras) < MIN_PARAGRAPHS_FOR_STRUCTURE:
        return []
    para_counts = [len(split_sentences(para)) for _, para in prose_paras]
    findings: list[Finding] = []
    if not any(c >= LONG_PARAGRAPH_MIN_SENTENCES for c in para_counts):
        findings.append(
            _doc_finding(
                "structure.paragraph_ceiling",
                "warning",
                clean,
                f"0 of {len(prose_paras)} prose paragraphs have >={LONG_PARAGRAPH_MIN_SENTENCES} sentences "
                f"(uniform short-paragraph ceiling)",
            )
        )
    if words >= MIN_WORDS_FOR_SHORT_PIVOTS:
        short_pivots = sum(1 for c in para_counts if c == 1)
        if short_pivots < MIN_SHORT_PIVOT_PARAGRAPHS:
            findings.append(
                _doc_finding(
                    "structure.missing_short_pivots",
                    "warning",
                    clean,
                    f"only {short_pivots} single-sentence pivot paragraph(s) across {words} words "
                    f"(expected >={MIN_SHORT_PIVOT_PARAGRAPHS})",
                )
            )
    return findings


# ---------------------------------------------------------------------------
# Lens 4: inverse AI-tell detectors
# ---------------------------------------------------------------------------


def check_corrective_antithesis(draft: str) -> list[Finding]:
    """Detect 'not X, it's Y' inline and 'It is not X. It is Y.' pair forms."""
    clean = sanitize_markdown(draft)
    findings: list[Finding] = []
    for pattern in (_ANTITHESIS_INLINE, _ANTITHESIS_PAIR):
        for m in pattern.finditer(clean):
            findings.append(
                Finding(
                    rule_id="ai_tell.corrective_antithesis",
                    severity="error",
                    span=(m.start(), m.end()),
                    line=_line_of(clean, m.start()),
                    message=f"corrective antithesis: {clean[m.start() : m.end()]!r}",
                )
            )
    return findings


def _paragraphs_with_offsets(text: str) -> list[tuple[int, str]]:
    paragraphs: list[tuple[int, str]] = []
    offset = 0
    for chunk in _PARAGRAPH_SPLIT.split(text):
        start = text.index(chunk, offset)
        if chunk.strip():
            lead = len(chunk) - len(chunk.lstrip())
            paragraphs.append((start + lead, chunk.strip()))
        offset = start + len(chunk)
    return paragraphs


def check_temporal_openers(draft: str) -> list[Finding]:
    """Detect throat-clearing temporal openers at paragraph starts."""
    clean = sanitize_markdown(draft)
    findings: list[Finding] = []
    for start, para in _paragraphs_with_offsets(clean):
        m = _TEMPORAL_OPENER.match(para)
        if m:
            findings.append(
                Finding(
                    rule_id="ai_tell.temporal_opener",
                    severity="error",
                    span=(start, start + m.end()),
                    line=_line_of(clean, start),
                    message=f"throat-clearing temporal opener: {m.group(0)!r}",
                )
            )
    return findings


def check_uniform_paragraphs(draft: str) -> list[Finding]:
    """Flag any run of >=4 consecutive paragraphs sharing one sentence count (>=2 each)."""
    clean = sanitize_markdown(draft)
    paragraphs = _paragraphs_with_offsets(clean)
    counts = [len(split_sentences(para)) for _, para in paragraphs]
    findings: list[Finding] = []
    run_start = 0
    for i in range(len(counts) + 1):
        if i < len(counts) and counts[i] == counts[run_start]:
            continue
        run_len = i - run_start
        if run_len >= MIN_PARAGRAPHS_FOR_UNIFORMITY and counts[run_start] >= 2:
            span_start = paragraphs[run_start][0]
            last_offset, last_para = paragraphs[i - 1]
            findings.append(
                Finding(
                    rule_id="ai_tell.uniform_paragraphs",
                    severity="error",
                    span=(span_start, last_offset + len(last_para)),
                    line=_line_of(clean, span_start),
                    message=f"{run_len} consecutive paragraphs all have exactly "
                    f"{counts[run_start]} sentences (uniform shape is an AI tell)",
                )
            )
        run_start = i
    return findings


def check_curly_quotes(profile: dict[str, Any], draft: str) -> list[Finding]:
    """Flag curly typographic quotes outside skip zones unless explicitly allowed."""
    stylometry = profile.get("stylometry")
    if isinstance(stylometry, dict) and stylometry.get("allow_curly_quotes") is True:
        return []
    clean = sanitize_markdown(draft)
    matches = list(_CURLY_QUOTES.finditer(clean))
    if not matches:
        return []
    first = matches[0]
    count = len(matches)
    noun = "occurrence" if count == 1 else "occurrences"
    return [
        Finding(
            rule_id="ai_tell.curly_quotes",
            severity="warning",
            span=(first.start(), first.end()),
            line=_line_of(clean, first.start()),
            message=f"curly typographic quotes found ({count} {noun}); use straight ASCII quotes",
        )
    ]


def check_participial_chains(draft: str) -> list[Finding]:
    """Flag prose overusing trailing ', [verb]-ing' participial appends."""
    clean = sanitize_markdown(draft)
    words = len(clean.split())
    if words < MIN_WORDS_FOR_PARTICIPIAL_CHAINS:
        return []
    matches = list(_PARTICIPIAL_CHAIN.finditer(clean))
    count = len(matches)
    if count < MIN_PARTICIPIAL_CHAIN_COUNT:
        return []
    rate = 1000.0 * count / words
    if rate <= MAX_PARTICIPIAL_CHAIN_RATE_PER_1K:
        return []
    first = matches[0]
    return [
        Finding(
            rule_id="ai_tell.participial_chains",
            severity="warning",
            span=(first.start(), first.end()),
            line=_line_of(clean, first.start()),
            message=f"trailing participial chains: {count} matches ({rate:.2f}/1k words, "
            f"limit {MAX_PARTICIPIAL_CHAIN_RATE_PER_1K})",
        )
    ]


def check_fronted_openers(draft: str) -> list[Finding]:
    """Flag prose with too many sentences opening with fronted qualifiers + comma."""
    clean = sanitize_markdown(draft)
    sentences = _sentences_with_offsets(clean)
    if len(sentences) < MIN_SENTENCES_FOR_FRONTED_OPENERS:
        return []
    matched: list[tuple[int, int]] = []
    for start, sent in sentences:
        m = _FRONTED_OPENER.match(sent)
        if m:
            matched.append((start, start + m.end()))
    count = len(matched)
    pct = 100.0 * count / len(sentences)
    if pct <= MAX_FRONTED_OPENER_PCT:
        return []
    first_start, first_end = matched[0]
    return [
        Finding(
            rule_id="ai_tell.fronted_openers",
            severity="warning",
            span=(first_start, first_end),
            line=_line_of(clean, first_start),
            message=f"fronted qualifier openers: {count}/{len(sentences)} sentences ({pct:.1f}%, "
            f"limit {MAX_FRONTED_OPENER_PCT:.1f}%)",
        )
    ]


def check_telemetry_cram(draft: str) -> list[Finding]:
    """Flag sentences crammed with dense inline numeric telemetry outside tables/code."""
    clean = sanitize_markdown(draft)
    sentences = _sentences_with_offsets(clean)
    worst_count = 0
    worst_start = 0
    worst_end = 0
    dense_sentences = 0
    for start, sent in sentences:
        count = len(_NUMERIC_TOKEN.findall(sent))
        if count >= TELEMETRY_CRAM_MULTI_SENTENCE:
            dense_sentences += 1
        if count > worst_count:
            worst_count = count
            worst_start = start
            worst_end = start + len(sent)
    if worst_count < TELEMETRY_CRAM_SINGLE_SENTENCE and dense_sentences < TELEMETRY_CRAM_MULTI_COUNT:
        return []
    return [
        Finding(
            rule_id="ai_tell.telemetry_cram",
            severity="warning",
            span=(worst_start, worst_end),
            line=_line_of(clean, worst_start),
            message=f"telemetry-crammed prose: worst sentence has {worst_count} numeric tokens "
            f"({dense_sentences} sentence(s) with >={TELEMETRY_CRAM_MULTI_SENTENCE})",
        )
    ]


def check_numeric_paragraph(draft: str) -> list[Finding]:
    """Flag any prose paragraph packed with >=10 numeric tokens outside tables/code."""
    clean = sanitize_markdown(draft)
    prose_paras = [(offset, para) for offset, para in _paragraphs_with_offsets(clean) if not _LIST_BLOCK.match(para)]
    worst_count = 0
    worst_offset = 0
    worst_len = 0
    dense_paras = 0
    for offset, para in prose_paras:
        count = len(_NUMERIC_TOKEN.findall(para))
        if count >= NUMERIC_PARAGRAPH_MAX:
            dense_paras += 1
            if count > worst_count:
                worst_count = count
                worst_offset = offset
                worst_len = len(para)
    if dense_paras == 0:
        return []
    return [
        Finding(
            rule_id="ai_tell.numeric_paragraph",
            severity="warning",
            span=(worst_offset, worst_offset + worst_len),
            line=_line_of(clean, worst_offset),
            message=f"numeric-dense paragraph: worst paragraph has {worst_count} numbers "
            f"({dense_paras} paragraph(s) with >={NUMERIC_PARAGRAPH_MAX}); trim or spread telemetry",
        )
    ]


def _blank_frontmatter_and_fences(text: str) -> str:
    """Blank YAML frontmatter and fenced code blocks while preserving line offsets."""
    buf = list(text)
    fm = _YAML_FRONTMATTER.match(text)
    if fm:
        for idx in range(fm.start(), fm.end()):
            if buf[idx] not in ("\n", "\r"):
                buf[idx] = " "
    pos = 0
    in_fence_char = ""
    in_fence_len = 0
    for line in text.splitlines(keepends=True):
        end = pos + len(line)
        if in_fence_char:
            for idx in range(pos, end):
                if buf[idx] not in ("\n", "\r"):
                    buf[idx] = " "
            stripped = line.strip()
            if stripped and set(stripped) == {in_fence_char} and len(stripped) >= in_fence_len:
                in_fence_char = ""
                in_fence_len = 0
        else:
            m = _FENCE_OPEN_BT.match(line) or _FENCE_OPEN_TILDE.match(line)
            if m:
                in_fence_char = m.group(1)[0]
                in_fence_len = len(m.group(1))
                for idx in range(pos, end):
                    if buf[idx] not in ("\n", "\r"):
                        buf[idx] = " "
        pos = end
    return "".join(buf)


def check_bold_lead_list(draft: str) -> list[Finding]:
    """Flag LLM-style bold-lead-in lists ('1. **Label**:' / '- **Label**:')."""
    body = _blank_frontmatter_and_fences(draft)
    matches = list(_BOLD_LEAD_LIST.finditer(body))
    if len(matches) < BOLD_LEAD_LIST_MIN:
        return []
    first = matches[0]
    return [
        Finding(
            rule_id="ai_tell.bold_lead_list",
            severity="warning",
            span=(first.start(), first.end()),
            line=_line_of(body, first.start()),
            message=f"bold-lead-in list items ({len(matches)} found); use plain prose or unbolded items",
        )
    ]


def check_code_list_cram(draft: str) -> list[Finding]:
    """Flag single prose sentences crammed with >=7 inline code spans."""
    body = _blank_frontmatter_and_fences(draft)
    buf = list(body)
    pos = 0
    for line in body.splitlines(keepends=True):
        end = pos + len(line)
        if _TABLE_ROW.match(line) or _ATX_HEADING.match(line) or _BLOCKQUOTE_LINE.match(line):
            for idx in range(pos, end):
                if buf[idx] not in ("\n", "\r"):
                    buf[idx] = " "
        pos = end
    cleaned = "".join(buf)
    worst_count = 0
    worst_start = 0
    worst_end = 0
    for start, sent in _sentences_with_offsets(cleaned):
        count = len(_INLINE_CODE.findall(sent))
        if count > worst_count:
            worst_count = count
            worst_start = start
            worst_end = start + len(sent)
    if worst_count < CODE_LIST_CRAM_MAX:
        return []
    return [
        Finding(
            rule_id="ai_tell.code_list_cram",
            severity="warning",
            span=(worst_start, worst_end),
            line=_line_of(cleaned, worst_start),
            message=f"inline-code inventory cram: sentence contains {worst_count} inline code spans "
            f"(limit <{CODE_LIST_CRAM_MAX}); summarize instead of enumerating every path/folder",
        )
    ]


# ---------------------------------------------------------------------------
# Profile decay
# ---------------------------------------------------------------------------


def _parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def check_decay(profile: dict[str, Any], now: datetime) -> list[Finding]:
    """Advisory when profile is older than its refresh window. Never blocks."""
    analyzed_at = profile.get("analyzed_at")
    refresh_days = profile.get("refresh_after_days")
    if not analyzed_at or not refresh_days:
        return []
    expires = _parse_iso(analyzed_at) + timedelta(days=int(refresh_days))
    if now <= expires:
        return []
    age_days = (now - _parse_iso(analyzed_at)).days
    return [
        Finding(
            rule_id="profile.stale",
            severity="advisory",
            span=(0, 0),
            line=1,
            message=f"profile analyzed {age_days} days ago, refresh window is "
            f"{refresh_days} days; re-run the analyzer on fresh samples",
        )
    ]


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def build_band_profile(
    sample_texts: list[str],
    refresh_after_days: int = DEFAULT_REFRESH_AFTER_DAYS,
    analyzed_at: datetime | None = None,
) -> dict[str, Any]:
    """Build the add-only profile block: stylometry bands + decay metadata."""
    analyzed = analyzed_at or datetime.now(timezone.utc)
    return {
        "stylometry": {
            "burstiness": compute_burstiness(sample_texts),
            "punctuation": compute_punctuation(sample_texts),
            "contractions": compute_contractions(sample_texts),
        },
        "analyzed_at": analyzed.isoformat(),
        "refresh_after_days": refresh_after_days,
    }


def check_draft(profile: dict[str, Any], draft: str, now: datetime | None = None) -> list[Finding]:
    """Run all lenses plus decay. Profiles missing new fields skip those lenses."""
    now = now or datetime.now(timezone.utc)
    findings: list[Finding] = []
    findings.extend(check_burstiness(profile, draft))
    findings.extend(check_mean_sentence_length(profile, draft))
    findings.extend(check_punctuation(profile, draft))
    findings.extend(check_contractions(profile, draft))
    findings.extend(check_paragraph_structure(draft))
    findings.extend(check_corrective_antithesis(draft))
    findings.extend(check_temporal_openers(draft))
    findings.extend(check_uniform_paragraphs(draft))
    findings.extend(check_curly_quotes(profile, draft))
    findings.extend(check_participial_chains(draft))
    findings.extend(check_fronted_openers(draft))
    findings.extend(check_telemetry_cram(draft))
    findings.extend(check_numeric_paragraph(draft))
    findings.extend(check_bold_lead_list(draft))
    findings.extend(check_code_list_cram(draft))
    findings.extend(check_decay(profile, now))
    return findings


def verdict(findings: list[Finding]) -> str:
    """Return 'fail' if any finding has a blocking severity, else 'pass'."""
    return "fail" if any(f.severity in BLOCKING_SEVERITIES for f in findings) else "pass"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _cmd_band(args: argparse.Namespace) -> int:
    texts = [Path(p).read_text(encoding="utf-8") for p in args.samples]
    analyzed_at = _parse_iso(args.analyzed_at) if args.analyzed_at else None
    profile = build_band_profile(texts, refresh_after_days=args.refresh_after_days, analyzed_at=analyzed_at)
    print(json.dumps(profile, indent=2))
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    profile = json.loads(Path(args.profile).read_text(encoding="utf-8"))
    draft = Path(args.draft).read_text(encoding="utf-8")
    now = _parse_iso(args.now) if args.now else None
    findings = check_draft(profile, draft, now=now)
    result = verdict(findings)
    print(json.dumps({"verdict": result, "findings": [f.to_dict() for f in findings]}, indent=2))
    return 0 if result == "pass" else 1


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for band computation and draft stylometry checks."""
    parser = argparse.ArgumentParser(description="Deterministic stylometry lenses for voice profiles.")
    sub = parser.add_subparsers(dest="command", required=True)

    band = sub.add_parser("band", help="Compute stylometry bands + decay metadata from author samples.")
    band.add_argument("--samples", nargs="+", required=True, help="Author sample files.")
    band.add_argument("--refresh-after-days", type=int, default=DEFAULT_REFRESH_AFTER_DAYS)
    band.add_argument("--analyzed-at", help="Override analyzed_at (ISO 8601) for reproducible output.")
    band.set_defaults(func=_cmd_band)

    check = sub.add_parser("check", help="Check a draft against a profile; exit 1 on violations.")
    check.add_argument("--profile", required=True, help="Voice profile JSON.")
    check.add_argument("--draft", required=True, help="Draft file to check.")
    check.add_argument("--now", help="Override current time (ISO 8601) for reproducible decay checks.")
    check.set_defaults(func=_cmd_check)

    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
