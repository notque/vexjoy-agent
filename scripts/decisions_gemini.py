"""Gemini Decisions API backend for the provider-generic decisions layer.

Google's Decisions API (``POST /v1beta/decisions``, model ``gemini-decision-2``)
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
  Noul has none). Choice and Score keep it: on ``gemini-decision-2``, Choice
  uses ``max(probabilities)`` and Score uses spread-aware confidence in ``[0, 1]``
  (``gemini-decision-1`` used ``max(probabilities)`` for both). ``_meta.confidence_semantics``
  records which semantics apply. Do not reuse a ``confidence`` threshold tuned on Jev.
- Media (video, image, audio, PDF) goes in through ``media=[decisions_media.Media(...)]``;
  questions name media by label. ``JevImage`` objects and ``{img:name}``
  placeholders also work: each image becomes an inline image block labelled
  ``image_1``, ``image_2``, ... and every reference to it in state and
  questions is rewritten to that label. Box questions are refused (Jev only).

Every answer carries ``_meta.provider = "gemini"`` and ``_meta.is_jev = False``.

What the Jev path learned, applied here (batching many questions per request, and the rest):

- One request holds up to 1,000 questions and ~200k estimated tokens (262k context).
  More is split into as few parts as fit, each with the full state, sent in parallel
  (``MAX_IN_FLIGHT``), and merged; ``_meta.split`` records the parts. A failed part fails
  the call. Media is uploaded once and reused by every part.
- Same layers as ``call_jev``: redaction, a breaker (401/402/403, or a 400 naming the API
  key; Gemini only, file ``gemini-breaker.json``, ``JEV_BREAKER_TTL_S``), the SQLite answer
  cache (``JEV_CACHE_TTL_S``; key holds provider, model, and a media content digest),
  in-flight dedupe, the run budget (``JEV_MAX_RUN_TOKENS``, uncached parts only), retries
  (``JEV_RETRY_MAX``; 429/500/503/504, jittered backoff, ``Retry-After`` as a floor, one
  deadline per call), and one telemetry row per request, script ``gemini:<caller>``.

Env: ``DECISIONS_GEMINI_API_KEY`` (else ``GEMINI_API_KEY``, ``GOOGLE_API_KEY``), ``DECISIONS_GEMINI_MODEL``
(default ``gemini-decision-2``), ``DECISIONS_GEMINI_BASE_URL`` (tests only).
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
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
DEFAULT_MODEL = "gemini-decision-2"
DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
# Gemini's context is 262,144 tokens; keep a margin for the tokenizer gap in our estimate.
# A call over either cap is split into parts (see plan_parts), never refused for its question count.
MAX_REQUEST_TOKENS = 200_000
MAX_QUESTIONS = 1_000
# Gemini bills the input once per request and each question with ~33 tokens of fixed overhead
# on top of its text (measured live 2026-12-07: state +491 tokens cost +491 at 10 and at 40
# questions; each extra ~17-token question cost 50). Estimates add this per question.
QUESTION_OVERHEAD_TOKENS = 35
# Parts of one split call in flight at once. Splits are rare and small (1,200 questions is 2 parts);
# the free tier allows 200 requests per minute.
MAX_IN_FLIGHT = 4
# Google lists 429, 500, 503, and 504 as transient; anything else fails fast.
RETRY_STATUSES = frozenset({429, 500, 503, 504})
CONFIDENCE_SEMANTICS = "gemini-decision-2: choice=max(probabilities), score=spread-aware confidence in [0, 1]"
CONFIDENCE_SEMANTICS_V1 = "gemini-decision-1: probability that the top answer is correct"


def _confidence_semantics(model_name: str) -> str:
    if model_name == "gemini-decision-1":
        return CONFIDENCE_SEMANTICS_V1
    return CONFIDENCE_SEMANTICS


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

    def __init__(self, message: str, *, source: str, status: int | None = None, breaker: bool = False) -> None:
        super().__init__(message)
        self.source = source
        self.status = status
        # True when the breaker refused the call unsent (Gemini refused a recent one).
        self.breaker = breaker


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
    for name in ("legend", "probabilities"):
        table = answer.get(name)
        if not isinstance(table, dict) or not table:
            continue
        try:
            keys = {int(k) for k in table}
        except (TypeError, ValueError):
            raise GeminiDecisionsError(f"score {name} has non-numeric level keys", source=INVALID_RESPONSE) from None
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
# Circuit breaker (Gemini only; never trips Jev)
# ---------------------------------------------------------------------------

# 401 bad key, 402 billing, 403 spend cap or project block: every later call fails the same
# way, so stop sending until JEV_BREAKER_TTL_S passes. A 400 that names the API key is the same.
BREAKER_CODES = frozenset({401, 402, 403})
_breaker_lock = threading.Lock()
_gemini_down: tuple[int, float, str] | None = None  # (status, monotonic trip time, state dir)


def _breaker_path() -> Path:
    return jev_router_common._state_dir() / "gemini-breaker.json"


def _breaks(status: int, detail: str) -> bool:
    return status in BREAKER_CODES or (status == 400 and "api key" in detail.lower())


def _check_breaker() -> int | None:
    """Return the tripped HTTP status while the Gemini breaker is open, else None."""
    global _gemini_down
    ttl = jev_router_common._breaker_ttl()
    if ttl <= 0:
        return None
    where = str(_breaker_path())
    with _breaker_lock:
        if _gemini_down is not None and _gemini_down[2] == where:
            status, ts, _ = _gemini_down
            if time.monotonic() - ts < ttl:
                return status
        _gemini_down = None
        try:
            raw = json.loads(_breaker_path().read_text(encoding="utf-8"))
            age = time.time() - float(raw.get("ts", 0))
            if age < ttl:
                _gemini_down = (int(raw["status"]), time.monotonic() - age, where)
                return _gemini_down[0]
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return None


def _trip_breaker(status: int) -> None:
    global _gemini_down
    path = _breaker_path()
    with _breaker_lock:
        _gemini_down = (status, time.monotonic(), str(path))
        tmp: str | None = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".gemini-breaker.", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"status": status, "ts": time.time()}, f)
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
            tmp = None
        except OSError:
            if tmp is not None:
                Path(tmp).unlink(missing_ok=True)


def _clear_breaker() -> None:
    global _gemini_down
    with _breaker_lock:
        _gemini_down = None
        try:
            _breaker_path().unlink(missing_ok=True)
        except OSError:
            pass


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


def _retry_max() -> int:
    """Retries per request after 429/500/503/504 (env ``JEV_RETRY_MAX``, default 3, 0 disables)."""
    try:
        return max(0, int(os.environ.get("JEV_RETRY_MAX", "3")))
    except ValueError:
        return 3


class _RetryBudget:
    """Retries shared by every part of one split call, so a bad minute cannot multiply resends."""

    def __init__(self, parts: int) -> None:
        self.left = max(4, 2 * parts)
        self.used = 0
        self._lock = threading.Lock()

    def take(self) -> bool:
        with self._lock:
            if self.left <= 0:
                return False
            self.left -= 1
            self.used += 1
            return True


@dataclass
class _Part:
    """One request of a (possibly split) call: its caller keys, wire body, cache key, and token estimate."""

    keys: list[str]
    questions: dict[str, Any]  # wire key -> Gemini question
    wire_to_key: dict[str, str]
    phash: str
    tokens: int
    result: dict[str, Any] | None = None
    cached: bool = False


@dataclass
class _Call:
    """Shared context for the parts of one ``evaluate`` call."""

    input_text: str
    n_redacted: int
    deadline: float
    budget: _RetryBudget
    script: str
    media_blocks: list[dict[str, Any]] = field(default_factory=list)


def _http_error(exc: urllib.error.HTTPError) -> GeminiDecisionsError:
    status = exc.code
    try:
        err = json.loads(exc.read(4000) or b"{}").get("error", {})
    except (ValueError, AttributeError, OSError):
        err = {}
    if not isinstance(err, dict):
        err = {}
    # Gemini error messages describe the failure, not the payload; still cap the length.
    detail = f"{err.get('status') or ''} {str(err.get('message') or '')[:160]}".strip()
    if status == 403:
        detail += " (often a reached spend cap: check the project's spend in AI Studio)"
    try:
        exc.close()
    except Exception:
        pass
    return GeminiDecisionsError(f"HTTP {status}: {detail or 'no detail'}", source=HTTP_ERROR, status=status)


def _count(call: _Call, part: _Part, *, ok: bool, latency_ms: float, data: dict | None, error: str | None) -> None:
    jev_router_common._count_call(
        ok=ok,
        latency_ms=round(latency_ms, 2),
        data=data,
        n_questions=len(part.keys),
        n_redacted=call.n_redacted,
        error=error,
        payload_hash=part.phash,
        answers_json=jev_router_common._answers_json(data) if ok and data else None,
        cached=part.cached if ok else None,
        script_name=call.script,
    )


def _post(call: _Call, part: _Part, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """POST one decisions request with retries; return ``(reply, retries)``.

    Retries 429, 500, 503, and 504 with jittered exponential backoff; ``Retry-After`` or
    ``retry-after-ms`` is a floor. Every attempt shares the call's deadline and retry budget,
    and each refused attempt logs its own telemetry row, as ``call_jev`` does.
    """
    data = json.dumps(body).encode()
    opener = _opener()
    retries = 0
    started = time.monotonic()
    while True:
        remaining = call.deadline - time.monotonic()
        if remaining <= 0:
            raise GeminiDecisionsError("deadline passed before the request finished", source=HTTP_ERROR)
        request = urllib.request.Request(
            f"{_base_url()}/decisions",
            data=data,
            method="POST",
            headers={"x-goog-api-key": _api_key(), "Content-Type": "application/json"},
        )
        try:
            with opener.open(request, timeout=remaining) as response:
                parsed = json.loads(response.read())
            if not isinstance(parsed, dict):
                raise GeminiDecisionsError("reply is not a JSON object", source=INVALID_RESPONSE)
            return parsed, retries
        except urllib.error.HTTPError as exc:
            retry_after = jev_router_common._retry_after_seconds(exc.headers)
            error = _http_error(exc)
            if _breaks(exc.code, str(error)):
                _trip_breaker(exc.code)
            wait = jev_limits.backoff_delay(retries, retry_after)
            if (
                exc.code not in RETRY_STATUSES
                or retries >= _retry_max()
                or time.monotonic() + wait >= call.deadline
                or not call.budget.take()
            ):
                raise error from None
            _count(
                call,
                part,
                ok=False,
                latency_ms=(time.monotonic() - started) * 1000,
                data=None,
                error=f"HTTP {exc.code} (retrying)",
            )
            time.sleep(wait)
            retries += 1
            started = time.monotonic()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise GeminiDecisionsError(f"network error: {type(exc).__name__}", source=HTTP_ERROR) from None


# In-flight dedupe: concurrent callers with the same part hash share one request.
_inflight_lock = threading.Lock()
_inflight: dict[str, threading.Event] = {}
_inflight_results: dict[tuple[str, threading.Event], dict[str, Any]] = {}


def _drop_inflight_result(key: tuple[str, threading.Event]) -> None:
    with _inflight_lock:
        _inflight_results.pop(key, None)


def _send_part(call: _Call, part: _Part) -> dict[str, Any]:
    """Send one part (or wait for an identical one already in flight); return its Jev-shaped result."""
    with _inflight_lock:
        event = _inflight.get(part.phash)
        leader = event is None
        if leader:
            event = threading.Event()
            _inflight[part.phash] = event
    assert event is not None
    if not leader:
        event.wait(timeout=max(0.0, call.deadline - time.monotonic()) + 5.0)
        with _inflight_lock:
            shared = _inflight_results.get((part.phash, event))
        if shared is not None:
            part.cached = True
            result = copy.deepcopy(shared)
            result["usage"] = {"input_tokens": 0, "output_tokens": 0}
            result["_meta"] = {"retry": {"attempts": 0, "retries": 0}}
            _count(call, part, ok=True, latency_ms=0, data=result, error=None)
            return result
        # The leader failed or timed out: send our own request.
    result: dict[str, Any] | None = None
    started = time.monotonic()
    try:
        body: dict[str, Any] = {"model": model(), "input": call.input_text, "questions": part.questions}
        if call.media_blocks:
            body["input"] = [{"type": "text", "text": call.input_text}, *call.media_blocks]
        levels = {w: len(q["criteria"]) for w, q in part.questions.items() if q["type"] == "score"}
        try:
            reply, retries = _post(call, part, body)
            result = normalize_response(reply, part.wire_to_key, levels)
        except (GeminiDecisionsError, ValueError, TypeError, KeyError) as exc:
            if not isinstance(exc, GeminiDecisionsError):
                exc = GeminiDecisionsError(f"bad reply: {type(exc).__name__}", source=INVALID_RESPONSE)
            _count(
                call,
                part,
                ok=False,
                latency_ms=(time.monotonic() - started) * 1000,
                data=None,
                error=f"{exc.source}: {str(exc)[:160]}",
            )
            raise exc from None
        _clear_breaker()
        # Only a reply that passed normalize_response (validated, every answer present) is cached.
        jev_router_common._cache_store(part.phash, result["answers"], result.get("model"))
        result["_meta"] = {"retry": {"attempts": retries + 1, "retries": retries}}
        _count(call, part, ok=True, latency_ms=(time.monotonic() - started) * 1000, data=result, error=None)
        return result
    finally:
        if leader:
            key = (part.phash, event)
            with _inflight_lock:
                if result is not None:
                    _inflight_results[key] = copy.deepcopy(result)
                if _inflight.get(part.phash) is event:
                    _inflight.pop(part.phash, None)
            event.set()
            if result is not None:
                # Keep the result 10 s so late waiters can read it, then drop it.
                timer = threading.Timer(10.0, _drop_inflight_result, args=(key,))
                timer.daemon = True
                timer.start()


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


def _media_digest(media: list[decisions_media.Media], image_blocks: list[dict[str, Any]]) -> str:
    """Content digest of every media item and image, so a re-rendered file at the same path misses the cache."""
    digest = hashlib.sha256()
    for m in media:
        digest.update(f"{m.label}|{m.mime_type}|{m.resolution}|".encode())
        if m.is_remote:
            digest.update(str(m.source).encode())
        else:
            with open(m.source, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    digest.update(chunk)
        digest.update(b"\0")
    for block in image_blocks:
        digest.update(json.dumps(block, sort_keys=True).encode())
    return digest.hexdigest()


def question_tokens(question: dict[str, Any]) -> int:
    """Estimated billed tokens for one wire question, fixed per-question overhead included."""
    return jev_limits.estimate_tokens(question) + QUESTION_OVERHEAD_TOKENS


def _pack(input_tokens: int, wire_questions: dict[str, Any], target: int, max_questions: int) -> list[dict[str, Any]]:
    groups: list[dict[str, Any]] = []
    current: dict[str, Any] = {}
    used = input_tokens
    for wire, question in wire_questions.items():
        q_tokens = question_tokens(question)
        if input_tokens + q_tokens > target:
            raise GeminiDecisionsError(
                f"input plus question {wire!r} is ~{input_tokens + q_tokens} tokens, over the {target} Gemini "
                "cap; shrink the state or media (questions are split, the input is not)",
                source=REQUEST_TOO_LARGE,
            )
        if current and (used + q_tokens > target or len(current) >= max_questions):
            groups.append(current)
            current, used = {}, input_tokens
        current[wire] = question
        used += q_tokens
    if current:
        groups.append(current)
    return groups


def plan_parts(input_text: str, wire_questions: dict[str, Any], extra_tokens: int = 0) -> list[dict[str, Any]]:
    """Split wire questions into as few requests as fit: each at most ``MAX_QUESTIONS`` and ``MAX_REQUEST_TOKENS``.

    Every part carries the full input plus ``extra_tokens`` (media), billed once per part. Parts
    are balanced by question count when that does not add a request, so parallel parts finish together.
    """
    input_tokens = jev_limits.estimate_tokens(input_text) + extra_tokens
    groups = _pack(input_tokens, wire_questions, MAX_REQUEST_TOKENS, MAX_QUESTIONS)
    if len(groups) > 1:
        even = math.ceil(len(wire_questions) / len(groups))
        balanced = _pack(input_tokens, wire_questions, MAX_REQUEST_TOKENS, even)
        if len(balanced) == len(groups):
            groups = balanced
    return groups


def evaluate(
    state: Any,
    questions: dict[str, Any],
    *,
    timeout: float,
    images: dict[str, Any] | None = None,
    media: list[decisions_media.Media] | None = None,
    script_name: str | None = None,
) -> dict[str, Any]:
    """Answer Jev-shaped ``questions`` about ``state`` (plus any ``media``) with Gemini; return a Jev-shaped response.

    More than 1,000 questions, or more than the token cap, are split into as few requests as fit,
    each with the full state, sent in parallel; answers merge into one response and
    ``_meta.split`` records the parts. Layers, as in ``call_jev``: redaction, breaker, answer
    cache, run budget, in-flight dedupe, retries, telemetry. Media is uploaded once for all parts.
    """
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
    safe_questions: dict[str, Any] = safe["questions"]
    if not safe_questions:
        raise GeminiDecisionsError("no questions", source=UNSUPPORTED)
    script = f"{PROVIDER}:{script_name or jev_router_common._caller_script()}"
    started = time.monotonic()
    call = _Call(
        input_text=state_as_input(safe["state"]),
        n_redacted=n_redacted,
        deadline=0.0,
        budget=_RetryBudget(1),
        script=script,
    )

    def fail(exc: GeminiDecisionsError, n_questions: int) -> GeminiDecisionsError:
        jev_router_common._count_call(
            ok=False,
            latency_ms=round((time.monotonic() - started) * 1000, 2),
            data=None,
            n_questions=n_questions,
            n_redacted=n_redacted,
            error=f"{exc.source}: {str(exc)[:160]}",
            script_name=script,
        )
        return exc

    try:
        media_tokens = decisions_media.IMAGE_TOKENS * (len(image_blocks) // 2)
        media_tokens += sum(decisions_media.estimate_tokens(m) for m in media)
        media_digest = _media_digest(media, image_blocks) if (media or image_blocks) else ""
    except (decisions_media.MediaError, OSError) as exc:
        raise fail(GeminiDecisionsError(str(exc), source=UNSUPPORTED), len(safe_questions)) from None
    mapping = _wire_keys(list(safe_questions))
    wire_to_key = {wire: key for key, wire in mapping.items()}
    wire_questions = {mapping[k]: translate_question(k, q) for k, q in safe_questions.items()}
    groups = plan_parts(call.input_text, wire_questions, media_tokens)
    base_tokens = jev_limits.estimate_tokens(call.input_text) + media_tokens
    parts: list[_Part] = []
    for group in groups:
        keys = [wire_to_key[w] for w in group]
        key_payload = {
            "provider": PROVIDER,
            "model": model(),
            "input": call.input_text,
            "questions": {k: safe_questions[k] for k in keys},
            "media": media_digest,
        }
        parts.append(
            _Part(
                keys=keys,
                questions=group,
                wire_to_key={w: wire_to_key[w] for w in group},
                phash=jev_router_common._payload_hash(key_payload),
                tokens=base_tokens + sum(question_tokens(q) for q in group.values()),
            )
        )

    breaker = _check_breaker()
    if breaker is not None:
        for part in parts:
            _count(call, part, ok=False, latency_ms=0, data=None, error=f"HTTP {breaker} (breaker)")
        raise GeminiDecisionsError(
            f"HTTP {breaker} (breaker): Gemini refused a recent call; not sending for JEV_BREAKER_TTL_S",
            source=HTTP_ERROR,
            status=breaker,
            breaker=True,
        )

    for part in parts:
        answers = jev_router_common._cache_lookup(part.phash)
        if answers is not None and set(answers) == set(part.keys):
            part.cached = True
            part.result = {
                "answers": answers,
                "usage": {"input_tokens": 0, "output_tokens": 0},
                "model": model(),
                "_meta": {"retry": {"attempts": 0, "retries": 0}},
            }
            _count(call, part, ok=True, latency_ms=0, data=part.result, error=None)
    pending = [p for p in parts if p.result is None]

    uploaded: list[str] = []
    if pending:
        # Raises RunBudgetExceeded before any upload or send when JEV_MAX_RUN_TOKENS would be passed.
        # has_images=True only skips the Jev-specific 4.5k-per-request warning; Gemini takes 262k.
        jev_router_common.note_run_tokens(sum(p.tokens for p in pending), has_images=True)
        call.budget = _RetryBudget(len(pending))
        try:
            try:
                if media:
                    media_blocks, uploaded = decisions_media.blocks(
                        media, api_key=_api_key(), base_url=_base_url(), opener=_opener(), timeout=timeout
                    )
                    call.media_blocks = image_blocks + media_blocks
                else:
                    call.media_blocks = image_blocks
            except decisions_media.MediaError as exc:
                raise fail(GeminiDecisionsError(str(exc), source=UNSUPPORTED), len(safe_questions)) from None
            call.deadline = time.monotonic() + timeout
            if len(pending) == 1:
                pending[0].result = _send_part(call, pending[0])
            else:
                with ThreadPoolExecutor(max_workers=min(len(pending), MAX_IN_FLIGHT)) as pool:
                    for part, result in zip(pending, pool.map(lambda p: _send_part(call, p), pending)):
                        part.result = result
        finally:
            for name in uploaded:
                decisions_media.delete(
                    name, api_key=_api_key(), base_url=_base_url(), opener=_opener(), timeout=timeout
                )

    results = [p.result for p in parts if p.result is not None]
    caller_groups = [{k: safe_questions[k] for k in p.keys} for p in parts]
    if len(parts) == 1:
        result = results[0]
        meta: dict[str, Any] = dict(result.get("_meta") or {})
    else:
        result = jev_limits._merge_split_results(results, caller_groups, call.input_text)
        meta = result["_meta"]
        # The merge counts a cached part as one attempt; count only requests actually sent.
        meta["retry"]["attempts"] = sum(int(p.result["_meta"]["retry"]["attempts"]) for p in parts if p.result)
        meta["split"]["estimated_tokens"] = [p.tokens for p in parts]
        meta["split"]["cached_parts"] = sum(p.cached for p in parts)
        if media_tokens:
            meta["split"]["media_tokens_resent"] = media_tokens * (len(parts) - 1)
        print(
            f"[decisions] Gemini request split into {len(parts)} parts "
            f"({', '.join(str(len(p.keys)) for p in parts)} questions)",
            file=sys.stderr,
        )
    result.setdefault("model", model())
    meta.update(
        {
            "provider": PROVIDER,
            "transport": TRANSPORT,
            "is_jev": False,
            "model": result["model"],
            "n_redacted": n_redacted,
            "latency_ms": round((time.monotonic() - started) * 1000, 2),
            "confidence_semantics": _confidence_semantics(result["model"]),
            "cached": all(p.cached for p in parts),
        }
    )
    if media:
        meta["media"] = [{"label": m.label, "kind": m.kind} for m in media]
        meta["files_uploaded"] = len(uploaded)
    result["_meta"] = meta
    return result
