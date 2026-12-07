"""Decisions: one front door for Noul/Choice/Score questions, answered by Jev or Gemini.

Owner, 2026-12-07: "make sure our jev stuff becomes generic as "decisions" and
you can use gemini or jev".

Two named providers, picked by ``DECISIONS_PROVIDER`` (or the ``provider``
argument):

| value | provider |
|---|---|
| ``auto`` (default) | Gemini when its key is set, else Jev; Box questions always go to Jev |
| ``jev`` | TypeSafe Jev through ``jev_transport`` (Gateway or direct) |
| ``gemini`` | Google's Decisions API through ``decisions_gemini`` |

Requests and responses use the Jev shape on both providers (``state``,
``questions``; ``answers``, ``_meta``). ``_meta.provider`` names who answered
and ``_meta.is_jev`` is ``False`` for Gemini.

Owner, 2026-12-07: "i want everythign default gemini first". Gemini first, Jev
second: in ``auto`` mode only, a Gemini provider or transport failure (breaker
open, 401/402/403 such as a spend cap, network error or deadline, 429 or 5xx
after retries) is retried once on Jev when Jev is configured, and the answer
carries ``_meta.provider = "jev"``, ``_meta.fallback_from = "gemini"``, and
``_meta.fallback_reason``. A caller error (bad question, request too large,
invalid reply, other 4xx), the run budget, and ``media=`` never fall back. An
explicit ``gemini`` or ``jev`` pick never falls back: it fails closed.

Owner, 2026-12-07: "when it's working i want the d skill and building with
decisions and all of it to default to gemini decisions".

Video, audio, PDF, and images: pass ``media=[Media("clip.mp4", "kick_take3")]``
and name the label in the question text. Gemini only; Jev raises
``DecisionsError`` (source ``media_unsupported``).

``jev_transport.evaluate``/``evaluate_packed`` honor ``DECISIONS_PROVIDER`` and
the fallback too, so existing callers switch with the env var alone. Scripts
that send a Jev-shaped payload use ``call(payload, timeout)``. Only Jev-specific
tools (``jev-size-probe.py``, Box questions) call the Jev API directly.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import decisions_gemini
import decisions_media
import jev_transport
from decisions_media import Media

JEV = "jev"
GEMINI = "gemini"
PROVIDERS = (JEV, GEMINI)
_ALIASES = {"auto": "auto", "": "auto", "jev": JEV, "typesafe": JEV, "gemini": GEMINI, "google": GEMINI}


class DecisionsError(RuntimeError):
    """A decisions call failed. ``provider`` and ``source`` name where; ``__cause__`` holds the provider error."""

    def __init__(
        self, message: str, *, provider: str | None, source: str, telemetry: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.source = source
        self.telemetry = telemetry


AUTO = "auto"


def _raw(provider: str | None) -> str:
    return (provider if provider is not None else os.environ.get("DECISIONS_PROVIDER", AUTO)).strip().lower()


def requested_provider(provider: str | None = None) -> str | None:
    """The asked-for mode: ``auto``, ``jev``, or ``gemini``; None for an invalid name."""
    return _ALIASES.get(_raw(provider))


def select_provider(provider: str | None = None, questions: dict[str, Any] | None = None) -> tuple[str | None, str]:
    """Return ``(provider, reason)``; provider is None when nothing usable is configured.

    ``questions`` lets ``auto`` send Box questions (Jev only) to Jev.
    """
    raw = _raw(provider)
    requested = _ALIASES.get(raw)
    if requested is None:
        return None, f"invalid DECISIONS_PROVIDER={raw!r}; use auto, jev, or gemini"
    if requested == GEMINI:
        gem_ok, gem_reason = decisions_gemini.available()
        return (GEMINI, gem_reason) if gem_ok else (None, f"provider gemini: {gem_reason}")
    transport, jev_reason = jev_transport.select()
    if requested == JEV:
        return (JEV, jev_reason) if transport is not None else (None, f"provider jev: {jev_reason}")
    needs_jev = bool(questions) and jev_transport.jev_images.has_box(questions)
    gem_ok, gem_reason = decisions_gemini.available()
    if gem_ok and not needs_jev:
        return GEMINI, f"auto selected gemini ({gem_reason})"
    if transport is not None:
        why = "Box questions need jev" if needs_jev else gem_reason
        return JEV, f"auto selected jev ({why}; {jev_reason})"
    return None, f"no decisions provider configured: gemini: {gem_reason}; jev: {jev_reason}"


def available(provider: str | None = None) -> tuple[bool, str]:
    chosen, reason = select_provider(provider)
    return chosen is not None, reason


def transport_label(provider: str | None = None, questions: dict[str, Any] | None = None) -> tuple[str | None, str]:
    """Return ``(label, reason)``: ``gemini-decisions-api``, a Jev transport name, or None.

    For receipts that name the transport (``source``); read ``_meta.transport`` after a call,
    since an auto-mode fallback answers on Jev.
    """
    chosen, reason = select_provider(provider, questions)
    if chosen == GEMINI:
        return decisions_gemini.TRANSPORT, reason
    if chosen == JEV:
        transport, _ = jev_transport.select()
        return transport, reason
    return None, reason


def fallback_reason(exc: BaseException) -> str | None:
    """Why a Gemini failure may be retried once on Jev, or None when it must not be.

    Only provider and transport failures qualify: breaker open, 401/402/403 (auth, billing,
    spend cap), a 400 that names the API key, network error or deadline, and 429 or 5xx after
    retries. Bad questions, oversized or unsupported requests, invalid replies, and other 4xx
    are caller or validation errors and never fall back.
    """
    if not isinstance(exc, decisions_gemini.GeminiDecisionsError) or exc.source != decisions_gemini.HTTP_ERROR:
        return None
    status = exc.status
    if exc.breaker:
        return f"breaker open (HTTP {status})"
    if status is None:
        return "network error or deadline"
    if status in (401, 402, 403):
        return f"HTTP {status} (auth, billing, or spend cap)"
    if status == 429 or status >= 500:
        return f"HTTP {status} after retries"
    if status == 400 and "api key" in str(exc).lower():
        return "HTTP 400 (API key rejected)"
    return None


def _jev_ready(state: Any, questions: dict[str, Any], images: dict[str, Any] | None) -> bool:
    """True when Jev can take this request: a transport is set, and images have the direct API."""
    transport, _ = jev_transport.select()
    if transport is None:
        return False
    if jev_transport.jev_images.contains_images(state, questions, images):
        return bool(os.environ.get("TYPESAFE_API_KEY", "").strip())
    return True


def gemini_first(
    state: Any,
    questions: dict[str, Any],
    *,
    timeout: float,
    limit: int,
    images: dict[str, Any] | None = None,
    media: list[Media] | None = None,
    auto: bool,
) -> dict[str, Any]:
    """Ask Gemini; with ``auto``, retry once on Jev after a provider failure (see ``fallback_reason``).

    Raises ``GeminiDecisionsError`` when Gemini fails with no fallback, or ``JevTransportError``
    (source ``fallback_failed``, both errors in ``telemetry``) when Jev fails too.
    """
    try:
        return decisions_gemini.evaluate(state, questions, timeout=timeout, images=images, media=media)
    except decisions_gemini.GeminiDecisionsError as exc:
        why = fallback_reason(exc) if auto and not media else None
        if why is None or not _jev_ready(state, questions, images):
            raise
        print(f"[decisions] gemini failed ({why}); retrying once on jev", file=sys.stderr)
        started = time.monotonic()
        try:
            result = jev_transport._evaluate_jev(state, questions, timeout=timeout, limit=limit, images=images)
        except jev_transport.JevTransportError as jexc:
            raise jev_transport.JevTransportError(
                f"gemini failed ({why}); jev fallback also failed: {str(jexc)[:200]}",
                source=jev_transport.FALLBACK_FAILED,
                telemetry={
                    "fallback_from": GEMINI,
                    "gemini_source": exc.source,
                    "gemini_status": exc.status,
                    "gemini_error": str(exc)[:200],
                    "jev_source": jexc.source,
                    "jev_telemetry": jexc.telemetry,
                    "duration_ms": round((time.monotonic() - started) * 1000, 2),
                },
            ) from jexc
        meta = result.setdefault("_meta", {})
        meta.update({"provider": JEV, "is_jev": True, "fallback_from": GEMINI, "fallback_reason": why})
        return result


def _run(
    state: Any,
    questions: dict[str, Any],
    *,
    timeout: float,
    images: dict[str, Any] | None,
    provider: str | None,
    packed: bool,
    media: list[Media] | None = None,
) -> dict[str, Any]:
    chosen, reason = select_provider(provider, questions)
    if chosen is None:
        raise DecisionsError(reason, provider=None, source="unavailable")
    if media and chosen != GEMINI:
        raise DecisionsError(
            "media (video, audio, PDF) needs provider gemini; for images on Jev use JevImage",
            provider=chosen,
            source="media_unsupported",
        )
    limit = jev_transport.jev_limits.TARGET_REQUEST_TOKENS if packed else jev_transport.jev_limits.MAX_REQUEST_TOKENS
    if chosen == GEMINI:
        try:
            return gemini_first(
                state,
                questions,
                timeout=timeout,
                limit=limit,
                images=images,
                media=media,
                auto=requested_provider(provider) == AUTO,
            )
        except decisions_gemini.GeminiDecisionsError as exc:
            raise DecisionsError(str(exc), provider=GEMINI, source=exc.source) from exc
        except jev_transport.JevTransportError as exc:
            raise DecisionsError(str(exc), provider=JEV, source=exc.source, telemetry=exc.telemetry) from exc
        except jev_transport.jev_router_common.RunBudgetExceeded as exc:
            raise DecisionsError(str(exc), provider=GEMINI, source=jev_transport.RUN_BUDGET) from exc
        except Exception as exc:  # never let a raw error escape a decisions call
            raise DecisionsError(f"{type(exc).__name__}: {str(exc)[:200]}", provider=GEMINI, source="error") from exc
    try:
        result = jev_transport._evaluate_jev(state, questions, timeout=timeout, limit=limit, images=images)
    except jev_transport.JevTransportError as exc:
        raise DecisionsError(str(exc), provider=JEV, source=exc.source, telemetry=exc.telemetry) from exc
    except Exception as exc:  # never let a raw error escape a decisions call
        raise DecisionsError(f"{type(exc).__name__}: {str(exc)[:200]}", provider=JEV, source="error") from exc
    meta = result.setdefault("_meta", {})
    meta.setdefault("provider", JEV)
    meta.setdefault("is_jev", True)
    return result


def evaluate(
    state: Any,
    questions: dict[str, Any],
    *,
    timeout: float,
    images: dict[str, Any] | None = None,
    provider: str | None = None,
    media: list[Media] | None = None,
) -> dict[str, Any]:
    """Answer ``questions`` about ``state`` (and ``media``) with the selected provider. Raises ``DecisionsError``."""
    return _run(state, questions, timeout=timeout, images=images, provider=provider, packed=False, media=media)


def evaluate_packed(
    state: Any,
    questions: dict[str, Any],
    *,
    timeout: float,
    images: dict[str, Any] | None = None,
    provider: str | None = None,
    media: list[Media] | None = None,
) -> dict[str, Any]:
    """Like ``evaluate``; on Jev, splits at the 3,500-token target. Gemini packs up to 1,000 questions per request."""
    return _run(state, questions, timeout=timeout, images=images, provider=provider, packed=True, media=media)


def call(
    payload: dict[str, Any],
    timeout: float,
    *,
    provider: str | None = None,
) -> tuple[dict[str, Any], float]:
    """Send a Jev-shaped ``payload`` (``state``, ``questions``) through the decisions layer.

    Drop-in for ``jev_router_common.validated_call_jev``: returns ``(response, latency_ms)``
    and raises ``DecisionsError`` on any failure. ``model`` in the payload is ignored; the
    provider picks its own, named in ``response["model"]`` and ``response["_meta"]``. Every
    path validates the reply before it returns.
    """
    started = time.monotonic()
    data = evaluate_packed(payload.get("state", {}), payload.get("questions", {}), timeout=timeout, provider=provider)
    return data, (time.monotonic() - started) * 1000


def answered_by(data: Any) -> str:
    """The provider named in a response's ``_meta`` (``gemini`` or ``jev``); ``jev`` when absent."""
    meta = data.get("_meta") if isinstance(data, dict) else None
    provider = meta.get("provider") if isinstance(meta, dict) else None
    return provider if isinstance(provider, str) and provider else JEV


def second_opinion(
    state: Any,
    questions: dict[str, Any],
    *,
    timeout: float,
) -> dict[str, Any]:
    """Ask Jev and Gemini the same text questions; return both answers side by side, never merged.

    Returns ``{"jev": ..., "gemini": ..., "_meta": {"mode": "cross_provider"}}``; a failed side is
    ``{"error": <message>, "source": <label>}``.
    """
    out: dict[str, Any] = {"_meta": {"mode": "cross_provider"}}
    for name in PROVIDERS:
        try:
            out[name] = evaluate_packed(state, questions, timeout=timeout, provider=name)
        except DecisionsError as exc:
            if jev_transport._budget_refused(exc):
                raise
            out[name] = {"error": str(exc)[:300], "source": exc.source}
    return out


# A fixed toy state with no repo or personal content: safe to send to any provider's free tier.
LIVE_STATE = {"customer_note": "The mug arrived in pieces and the handle snapped off."}
LIVE_QUESTIONS = {
    "damaged": {
        "type": "noul",
        "instructions": "Did the item arrive damaged?",
        "criteria": {"true": {"what": "The item is broken or harmed"}, "false": {"what": "The item is intact"}},
    },
    "mood": {
        "type": "choice",
        "instructions": "What is the customer's mood?",
        "criteria": {"angry": "", "neutral": "", "happy": ""},
    },
    "severity": {
        "type": "score",
        "instructions": "How severe is the damage?",
        "criteria": ["no damage", "minor damage", "destroyed"],
    },
}


def main(argv: list[str] | None = None) -> int:
    """``python3 decisions.py [--provider P] [--live] [--media FILE --noul Q]``.

    No flags: show the provider. ``--live``: send one toy request. ``--media`` (repeatable,
    ``path`` or ``label=path``) with ``--noul``/``--score``/``--choice`` questions: ask about the media.
    """
    import argparse
    import json

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--provider", default=None, help="auto, jev, or gemini (default: DECISIONS_PROVIDER)")
    parser.add_argument("--live", action="store_true", help="send one fixed toy request (no repo content)")
    parser.add_argument("--media", action="append", default=[], help="media file or URL, as path or label=path")
    parser.add_argument("--resolution", choices=decisions_media.RESOLUTIONS, default=None)
    parser.add_argument("--noul", action="append", default=[], help="yes/no question (repeatable)")
    parser.add_argument("--score", action="append", default=[], help="'question|level0|level1|...' (repeatable)")
    parser.add_argument("--choice", action="append", default=[], help="'question|opt1|opt2|...' (repeatable)")
    parser.add_argument("--context", default="", help="text state sent with the media")
    args = parser.parse_args(argv)
    chosen, reason = select_provider(args.provider)
    print(f"provider={chosen or 'none'} reason={reason}")
    if chosen and (args.media or args.noul or args.score or args.choice):
        return _ask(args, chosen)
    if not chosen or not args.live:
        return 0 if chosen else 1
    try:
        result = evaluate(LIVE_STATE, LIVE_QUESTIONS, timeout=30, provider=chosen)
    except DecisionsError as exc:
        print(f"live: FAILED provider={exc.provider} source={exc.source}: {exc}")
        return 1
    print(
        json.dumps({"answers": result["answers"], "_meta": result.get("_meta"), "usage": result.get("usage")}, indent=1)
    )
    noul = result["answers"]["damaged"]["noul"]
    print(f"live: OK (damaged noul={noul}; expected high)")
    return 0


def _ask(args: Any, provider: str) -> int:
    """Ad hoc questions about media from the command line; prints answers as JSON."""
    import json

    questions: dict[str, Any] = {}
    for i, q in enumerate(args.noul):
        questions[f"noul_{i}"] = {"type": "noul", "instructions": q}
    for i, spec in enumerate(args.score):
        q, *levels = spec.split("|")
        questions[f"score_{i}"] = {"type": "score", "instructions": q, "criteria": levels}
    for i, spec in enumerate(args.choice):
        q, *options = spec.split("|")
        questions[f"choice_{i}"] = {"type": "choice", "instructions": q, "criteria": {o: "" for o in options}}
    if not questions:
        print("ask: give at least one --noul, --score, or --choice")
        return 2
    try:
        media = decisions_media.media_from_args(args.media, args.resolution)
        result = evaluate(
            args.context or "Judge the attached media.", questions, timeout=300, provider=provider, media=media
        )
    except (DecisionsError, decisions_media.MediaError) as exc:
        print(f"ask: FAILED {type(exc).__name__}: {exc}")
        return 1
    print(
        json.dumps({"answers": result["answers"], "usage": result.get("usage"), "_meta": result.get("_meta")}, indent=1)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
