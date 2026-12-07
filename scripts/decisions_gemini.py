"""Gemini Decisions API backend for the provider-generic decisions layer.

Google's Decisions API (``POST /v1beta/decisions``, model ``gemini-decision-1``)
answers the same three primitives Jev does: Noul, Choice, Score. This module
translates a Jev-shaped request (``state`` + ``questions``) into a Gemini
request, sends it over stdlib ``urllib``, and normalizes the reply back to the
Jev response shape so every caller reads one format.

Differences from Jev the translation handles:

- Gemini takes ``input`` (text), not ``state``: a non-string state is sent as
  JSON text, so ``inspect``/``compare`` state paths still resolve by name.
- Gemini ``instructions`` are text only: instruction objects are flattened
  to labeled lines.
- Gemini criteria are plain strings: Noul ``true``/``false`` objects become
  ``true_description``/``false_description``; Choice and Score level objects
  become one description string each.
- Local-only question fields (``report_when``, ``report_choices``) are dropped.
- Question keys must match ``[A-Za-z0-9_-]{1,64}``; others are renamed on the
  wire and mapped back.
- Noul answers drop Gemini's ``confidence`` (it is only ``max(p, 1-p)``; Jev
  Noul has none). Choice and Score keep it, but Gemini defines it as the
  probability the top answer is correct, so ``_meta.confidence_semantics``
  says so. Do not reuse a ``confidence`` threshold tuned on Jev.
- Media (video, image, audio, PDF) goes in through ``media=[decisions_media.Media(...)]``;
  questions name media by label. ``JevImage`` objects and ``{img:name}``
  placeholders also work: each image becomes an inline image block labelled
  ``image_1``, ``image_2``, ... and every reference to it in state and
  questions is rewritten to that label. Box questions are refused (Jev only).

Every answer carries ``_meta.provider = "gemini"`` and ``_meta.is_jev = False``.
Redaction, the run-token budget, and telemetry are the same ones Jev uses.

Env: ``DECISIONS_GEMINI_API_KEY`` (else ``GEMINI_API_KEY``, ``GOOGLE_API_KEY``), ``DECISIONS_GEMINI_MODEL``
(default ``gemini-decision-1``), ``DECISIONS_GEMINI_BASE_URL`` (tests only).
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import decisions_media
import jev_images
import jev_limits
import jev_redact
import jev_router_common

PROVIDER = "gemini"
TRANSPORT = "gemini-decisions-api"
DEFAULT_MODEL = "gemini-decision-1"
DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
# Gemini's context is 262,144 tokens; keep a margin for the tokenizer gap in our estimate.
MAX_REQUEST_TOKENS = 200_000
MAX_QUESTIONS = 1_000
MAX_ATTEMPTS = 3
RETRY_STATUSES = frozenset({429, 500, 503})
CONFIDENCE_SEMANTICS = "gemini: probability that the top answer is correct"
LOCAL_ONLY_FIELDS = ("report_when", "report_choices")
_KEY_OK = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_KEY_BAD_CHARS = re.compile(r"[^A-Za-z0-9_-]")

UNAVAILABLE = "unavailable"
UNSUPPORTED = "unsupported"
IMAGES_UNSUPPORTED = "images_unsupported"  # same label jev_transport uses
REQUEST_TOO_LARGE = "request_too_large"
HTTP_ERROR = "http_error"
INVALID_RESPONSE = "invalid_response"


class GeminiDecisionsError(RuntimeError):
    """A Gemini Decisions call failed. ``source`` names the failure class; no key or body text is included."""

    def __init__(self, message: str, *, source: str, status: int | None = None) -> None:
        super().__init__(message)
        self.source = source
        self.status = status


# DECISIONS_GEMINI_API_KEY comes first: the Gemini CLI ignores it, so it can stay set while
# GEMINI_API_KEY is left unset for the CLI's Google login.
KEY_VARS = ("DECISIONS_GEMINI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY")


def _api_key() -> str:
    for var in KEY_VARS:
        value = os.environ.get(var, "").strip()
        if value:
            return value
    return ""


def model() -> str:
    return os.environ.get("DECISIONS_GEMINI_MODEL", "").strip() or DEFAULT_MODEL


def available() -> tuple[bool, str]:
    for var in KEY_VARS:
        if os.environ.get(var, "").strip():
            return True, f"{var} set"
    return False, "DECISIONS_GEMINI_API_KEY (or GEMINI_API_KEY, GOOGLE_API_KEY) is unset"


# ---------------------------------------------------------------------------
# Request translation
# ---------------------------------------------------------------------------


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _describe(item: Any) -> str:
    """One criteria object (``{what, examples}``, ``{summary, signals}``, or any dict) as one string."""
    if isinstance(item, str):
        return item
    if not isinstance(item, dict):
        return _text(item)
    head = item.get("what") or item.get("summary") or item.get("description") or ""
    parts = [str(head)] if head else []
    for key, value in item.items():
        if key in ("what", "summary", "description"):
            continue
        label = key.replace("_", " ").capitalize()
        if isinstance(value, list):
            parts.append(f"{label}: " + "; ".join(_text(v) for v in value))
        else:
            parts.append(f"{label}: {_text(value)}")
    return ". ".join(p.rstrip(".") for p in parts if p) or ""


def flatten_instructions(instructions: Any) -> str:
    """Jev instruction objects as labeled text lines; strings pass through."""
    if isinstance(instructions, str):
        return instructions
    if isinstance(instructions, list):
        return "\n".join(flatten_instructions(i) for i in instructions)
    if not isinstance(instructions, dict):
        return _text(instructions)
    lines: list[str] = []
    if "question" in instructions:
        lines.append(str(instructions["question"]))
    for key, value in instructions.items():
        if key == "question":
            continue
        if key == "inspect":
            paths = value if isinstance(value, list) else [value]
            lines.append("Look at these input fields: " + ", ".join(_text(p) for p in paths))
        elif key == "compare":
            paths = value if isinstance(value, list) else [value]
            lines.append("Compare these input fields side by side: " + ", ".join(_text(p) for p in paths))
        elif isinstance(value, list):
            lines.append(f"{key.replace('_', ' ').capitalize()}: " + "; ".join(_text(v) for v in value))
        else:
            lines.append(f"{key.replace('_', ' ').capitalize()}: {_text(value)}")
    return "\n".join(lines)


def _noul_criteria(criteria: Any) -> dict[str, str] | None:
    if not isinstance(criteria, dict):
        return None
    if "true_description" in criteria or "false_description" in criteria:
        return {k: _describe(v) for k, v in criteria.items() if k in ("true_description", "false_description")}
    out: dict[str, str] = {}
    for jev_key, gem_key in (("true", "true_description"), ("false", "false_description")):
        if jev_key in criteria:
            out[gem_key] = _describe(criteria[jev_key])
    return out or None


def translate_question(key: str, question: dict[str, Any]) -> dict[str, Any]:
    """One Jev question as a Gemini question. Raises ``GeminiDecisionsError`` for unsupported types."""
    qtype = question.get("type")
    if qtype not in ("noul", "choice", "score"):
        raise GeminiDecisionsError(
            f"question {key!r}: type {qtype!r} is not supported by the Gemini Decisions API "
            "(only noul, choice, score); use the Jev provider",
            source=UNSUPPORTED,
        )
    out: dict[str, Any] = {"type": qtype, "instructions": flatten_instructions(question.get("instructions", ""))}
    criteria = question.get("criteria")
    if qtype == "noul":
        noul = _noul_criteria(criteria)
        if noul:
            out["criteria"] = noul
    elif qtype == "choice":
        if isinstance(criteria, dict):
            out["criteria"] = {str(opt): _describe(desc) for opt, desc in criteria.items()}
        elif isinstance(criteria, list):
            out["criteria"] = {str(opt): "" for opt in criteria}
        else:
            raise GeminiDecisionsError(f"question {key!r}: choice needs criteria", source=UNSUPPORTED)
    else:
        if not isinstance(criteria, list):
            raise GeminiDecisionsError(f"question {key!r}: score needs a criteria list", source=UNSUPPORTED)
        out["criteria"] = [_describe(level) or f"level {i}" for i, level in enumerate(criteria)]
    return out


def _wire_keys(keys: list[str]) -> dict[str, str]:
    """Map each caller key to a valid, unique Gemini key."""
    mapping: dict[str, str] = {}
    used: set[str] = set()
    for key in keys:
        if _KEY_OK.match(key) and key not in used:
            wire = key
        else:
            base = (_KEY_BAD_CHARS.sub("_", key) or "q")[:56]
            wire, n = base, 1
            while wire in used:
                wire = f"{base}_{n}"
                n += 1
        mapping[key] = wire
        used.add(wire)
    return mapping


def state_as_input(state: Any) -> str:
    if isinstance(state, str):
        return state
    return json.dumps(state, ensure_ascii=False, indent=1)


def build_request(state: Any, questions: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """Return ``(gemini_body, wire_key -> caller_key)``."""
    if not questions:
        raise GeminiDecisionsError("no questions", source=UNSUPPORTED)
    if len(questions) > MAX_QUESTIONS:
        raise GeminiDecisionsError(
            f"{len(questions)} questions; Gemini allows {MAX_QUESTIONS} per request", source=REQUEST_TOO_LARGE
        )
    mapping = _wire_keys(list(questions))
    wire_questions = {mapping[k]: translate_question(k, q) for k, q in questions.items()}
    body = {"model": model(), "input": state_as_input(state), "questions": wire_questions}
    return body, {wire: key for key, wire in mapping.items()}


# ---------------------------------------------------------------------------
# Response normalization
# ---------------------------------------------------------------------------


def _score_base(answer: dict[str, Any], n_levels: int | None) -> int:
    """0 or 1: the level-index base Gemini used. Unverified live; the docs do not state it.

    Reads ``legend`` first (it lists every level), else ``probabilities``. A key
    equal to ``n_levels`` means 1-based; a ``"0"`` key, or no way to tell, means 0-based.
    """
    for field in ("legend", "probabilities"):
        table = answer.get(field)
        if not isinstance(table, dict) or not table:
            continue
        try:
            keys = {int(k) for k in table}
        except (TypeError, ValueError):
            raise GeminiDecisionsError(f"score {field} has non-numeric level keys", source=INVALID_RESPONSE) from None
        if 0 in keys:
            return 0
        if n_levels is not None and n_levels in keys:
            return 1
        if field == "legend" and min(keys) == 1:
            return 1
    return 0


def _normalize_score(answer: dict[str, Any], n_levels: int | None = None) -> dict[str, Any]:
    """Return a 0-based Score answer whatever index base Gemini used in ``legend``/``probabilities``."""
    probs = answer.get("probabilities")
    legend = answer.get("legend")
    base = _score_base(answer, n_levels)
    out: dict[str, Any] = {"type": "score", "score": answer.get("score")}
    if base and isinstance(out["score"], (int, float)) and not isinstance(out["score"], bool):
        out["score"] = float(out["score"]) - base
    if isinstance(probs, dict):
        out["probabilities"] = {str(int(k) - base): v for k, v in probs.items()}
    if isinstance(legend, dict):
        out["legend"] = {str(int(k) - base): v for k, v in legend.items()}
    if "confidence" in answer:
        out["confidence"] = answer["confidence"]
    return out


def normalize_response(
    data: dict[str, Any], wire_to_key: dict[str, str], levels: dict[str, int] | None = None
) -> dict[str, Any]:
    """Gemini reply as a Jev-shaped response (``answers``, ``usage``, ``model``).

    ``levels`` maps a wire key to the number of Score levels sent, to tell the index base apart.
    """
    raw = data.get("answers")
    if not isinstance(raw, dict):
        raise GeminiDecisionsError("reply has no answers map", source=INVALID_RESPONSE)
    answers: dict[str, Any] = {}
    for wire, answer in raw.items():
        key = wire_to_key.get(wire, wire)
        if not isinstance(answer, dict):
            raise GeminiDecisionsError(f"answer {key!r} is not an object", source=INVALID_RESPONSE)
        atype = answer.get("type")
        if atype == "noul" or ("noul" in answer and atype is None):
            answers[key] = {"type": "noul", "noul": answer.get("noul")}
        elif atype == "choice" or "choice" in answer:
            out = {"type": "choice", "choice": answer.get("choice")}
            for field in ("probabilities", "confidence"):
                if field in answer:
                    out[field] = answer[field]
            answers[key] = out
        elif atype == "score" or "score" in answer:
            answers[key] = _normalize_score(answer, (levels or {}).get(wire))
        else:
            raise GeminiDecisionsError(f"answer {key!r} has unknown type {atype!r}", source=INVALID_RESPONSE)
    missing = set(wire_to_key.values()) - set(answers)
    if missing:
        raise GeminiDecisionsError(f"reply is missing {len(missing)} answer(s)", source=INVALID_RESPONSE)
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    result = {
        "answers": answers,
        "usage": {
            "input_tokens": usage.get("total_input_tokens"),
            "output_tokens": usage.get("total_output_tokens", 0),
        },
        "model": data.get("model") or model(),
    }
    ok, errors = jev_router_common.validate_jev_response(result)
    if not ok:
        raise GeminiDecisionsError("invalid Gemini reply: " + "; ".join(errors[:5]), source=INVALID_RESPONSE)
    return result


# ---------------------------------------------------------------------------
# Transport
# ---------------------------------------------------------------------------


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        return None


def _base_url() -> str:
    return os.environ.get("DECISIONS_GEMINI_BASE_URL", "").strip().rstrip("/") or DEFAULT_BASE_URL


def _opener() -> Any:
    return urllib.request.build_opener(_NoRedirect)


def _post(body: dict[str, Any], timeout: float) -> dict[str, Any]:
    base = _base_url()
    data = json.dumps(body).encode()
    opener = _opener()
    last: GeminiDecisionsError | None = None
    for attempt in range(MAX_ATTEMPTS):
        request = urllib.request.Request(
            f"{base}/decisions",
            data=data,
            method="POST",
            headers={"x-goog-api-key": _api_key(), "Content-Type": "application/json"},
        )
        try:
            with opener.open(request, timeout=timeout) as response:
                parsed = json.loads(response.read())
            if not isinstance(parsed, dict):
                raise GeminiDecisionsError("reply is not a JSON object", source=INVALID_RESPONSE)
            return parsed
        except urllib.error.HTTPError as exc:
            status = exc.code
            try:
                err = json.loads(exc.read() or b"{}").get("error", {})
            except (ValueError, AttributeError):
                err = {}
            # Gemini error messages describe the failure, not the payload; still cap the length.
            detail = f"{err.get('status') or ''} {str(err.get('message') or '')[:160]}".strip()
            if status == 403:
                detail += " (often a reached spend cap: check the project's spend in AI Studio)"
            last = GeminiDecisionsError(f"HTTP {status}: {detail or 'no detail'}", source=HTTP_ERROR, status=status)
            if status not in RETRY_STATUSES or attempt == MAX_ATTEMPTS - 1:
                raise last from None
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            try:
                wait = jev_limits.backoff_delay(attempt, float(retry_after) if retry_after else None)
            except ValueError:
                wait = jev_limits.backoff_delay(attempt)
            time.sleep(wait)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise GeminiDecisionsError(f"network error: {type(exc).__name__}", source=HTTP_ERROR) from None
    raise last or GeminiDecisionsError("no attempt made", source=HTTP_ERROR)


def _bind_jev_images(
    state: Any, questions: dict[str, Any], images: dict[str, Any] | None
) -> tuple[Any, dict[str, Any], list[dict[str, Any]]]:
    """Swap ``JevImage`` objects and ``{img:name}`` placeholders for ``image_N`` labels plus inline image blocks."""
    import base64

    bound = jev_images.bind_images(state, questions, images)
    labels = {ref: f"image_{i}" for i, ref in enumerate(bound.assets, 1)}

    def relabel(node: Any) -> Any:
        if isinstance(node, str):
            for ref, label in labels.items():
                node = node.replace(ref, label)
            return node
        if isinstance(node, dict):
            return {k: relabel(v) for k, v in node.items()}
        if isinstance(node, list):
            return [relabel(v) for v in node]
        return node

    blocks: list[dict[str, Any]] = []
    for ref, img in bound.assets.items():
        blocks.append({"type": "text", "text": f"\n\n[{labels[ref]}] (image):\n"})
        blocks.append({"type": "image", "mime_type": img.mime, "data": base64.b64encode(img.data).decode()})
    return relabel(bound.state), relabel(bound.questions), blocks


def evaluate(
    state: Any,
    questions: dict[str, Any],
    *,
    timeout: float,
    images: dict[str, Any] | None = None,
    media: list[decisions_media.Media] | None = None,
) -> dict[str, Any]:
    """Answer Jev-shaped ``questions`` about ``state`` (plus any ``media``) with Gemini; return a Jev-shaped response."""
    if jev_images.has_box(questions):
        raise GeminiDecisionsError("Box questions need the Jev provider", source=IMAGES_UNSUPPORTED)
    media = list(media or [])
    image_blocks: list[dict[str, Any]] = []
    if jev_images.contains_images(state, questions, images):
        try:
            state, questions, image_blocks = _bind_jev_images(state, questions, images)
        except jev_images.JevImageError as exc:
            raise GeminiDecisionsError(str(exc), source=UNSUPPORTED) from None
    ok, reason = available()
    if not ok:
        raise GeminiDecisionsError(reason, source=UNAVAILABLE)
    safe, n_redacted = jev_redact.redact_payload({"state": state, "questions": questions})
    if n_redacted:
        print(f"[jev-redact] {n_redacted} value(s) redacted before Gemini send", file=sys.stderr)
    body, wire_to_key = build_request(safe["state"], safe["questions"])
    tokens = jev_limits.request_tokens(safe["state"], safe["questions"])["total"]
    tokens += decisions_media.IMAGE_TOKENS * (len(image_blocks) // 2)
    try:
        tokens += sum(decisions_media.estimate_tokens(m) for m in media)
    except decisions_media.MediaError as exc:
        raise GeminiDecisionsError(str(exc), source=UNSUPPORTED) from None
    if tokens > MAX_REQUEST_TOKENS:
        raise GeminiDecisionsError(
            f"request is ~{tokens} tokens, over the {MAX_REQUEST_TOKENS} Gemini cap", source=REQUEST_TOO_LARGE
        )
    # Raises RunBudgetExceeded before sending when JEV_MAX_RUN_TOKENS would be passed.
    # has_images=True only skips the Jev-specific 4.5k-per-request warning; Gemini takes 262k.
    jev_router_common.note_run_tokens(tokens, has_images=True)
    started = time.monotonic()
    uploaded: list[str] = []
    try:
        if media or image_blocks:
            media_blocks: list[dict[str, Any]] = []
            if media:
                media_blocks, uploaded = decisions_media.blocks(
                    media, api_key=_api_key(), base_url=_base_url(), opener=_opener(), timeout=timeout
                )
            body["input"] = [{"type": "text", "text": body["input"]}, *image_blocks, *media_blocks]
        levels = {w: len(q["criteria"]) for w, q in body["questions"].items() if q["type"] == "score"}
        result = normalize_response(_post(body, timeout), wire_to_key, levels)
    except (GeminiDecisionsError, decisions_media.MediaError, ValueError, TypeError, KeyError) as exc:
        if isinstance(exc, decisions_media.MediaError):
            exc = GeminiDecisionsError(str(exc), source=UNSUPPORTED)
        elif not isinstance(exc, GeminiDecisionsError):
            exc = GeminiDecisionsError(f"bad reply: {type(exc).__name__}", source=INVALID_RESPONSE)
        jev_router_common._count_call(
            ok=False,
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            data=None,
            n_questions=len(questions),
            n_redacted=n_redacted,
            error=f"{exc.source}: {str(exc)[:160]}",
            script_name="decisions_gemini.py",
        )
        raise exc from None
    finally:
        for name in uploaded:
            decisions_media.delete(name, api_key=_api_key(), base_url=_base_url(), opener=_opener(), timeout=timeout)
    latency_ms = round((time.monotonic() - started) * 1000, 2)
    jev_router_common._count_call(
        ok=True,
        latency_ms=latency_ms,
        data=result,
        n_questions=len(questions),
        n_redacted=n_redacted,
        error=None,
        script_name="decisions_gemini.py",
    )
    result["_meta"] = {
        "provider": PROVIDER,
        "transport": TRANSPORT,
        "is_jev": False,
        "model": result["model"],
        "n_redacted": n_redacted,
        "latency_ms": latency_ms,
        "confidence_semantics": CONFIDENCE_SEMANTICS,
    }
    if media:
        result["_meta"]["media"] = [{"label": m.label, "kind": m.kind} for m in media]
        result["_meta"]["files_uploaded"] = len(uploaded)
    return result
