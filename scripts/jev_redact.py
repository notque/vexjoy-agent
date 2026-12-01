#!/usr/bin/env python3
"""Single redaction library for anything that leaves this host to the Jev API.

Owner rule: nothing goes to api.typesafe.ai with a secret in it. Every Jev
caller runs its payload through :func:`redact_payload` (``jev_router_common.call_jev``
does this unconditionally), and hooks run :func:`redact_text` locally before
deciding whether to call Jev at all.

Patterns started from ``hooks/lib/hook_utils.py`` ``_secrets_pattern()`` /
``_redact_secrets()`` (``Bearer``, ``token=``, ``key=``, ``password=``,
``secret=``). That module lives under ``hooks/lib`` and is not importable from
``scripts/``, so the patterns are ported here and extended. Stdlib only.

Replacement format: ``<redacted:TYPE:last4>`` when the matched value is at
least 12 characters, otherwise ``<redacted:TYPE>``. The last four characters
let a human confirm which credential fired without exposing it.

Usage:
    python3 scripts/jev_redact.py < text   # prints redacted text, types to stderr
"""

from __future__ import annotations

import copy
import re
import sys
from pathlib import PurePath
from typing import Any

LAST4_MIN_LEN = 12

# Key names that mark the following value as sensitive (KEY=VALUE / "key": "value").
_SENSITIVE_KEY = r"(?:secret|token|passw|api[_-]?key|private|credential|auth)"
_VALUE_CHARS = r"[A-Za-z0-9._~+/=\-]"
# Bounded to prevent quadratic backtracking on long dotted or dashed tokens.
_KEY_CHARS = r"[A-Za-z0-9_.-]{0,64}"

_SENSITIVE_DICT_KEY_RE = re.compile(
    r"^" + _KEY_CHARS + _SENSITIVE_KEY + _KEY_CHARS + r"$",
    re.IGNORECASE,
)

# Metric/config keys whose names contain a sensitive stem (token/auth/key) but
# never carry credential values.
_NON_SECRET_KEYS = frozenset(
    {
        "max_tokens",
        "input_tokens",
        "output_tokens",
        "token_count",
        "tokens_used",
        "cache_read_tokens",
        "cache_5m_tokens",
        "cache_1h_tokens",
        "token_remaining",
        "total_tokens",
        "tokens_per_request",
        "tokens_per_run",
        "avg_tokens_per_call",
        "max_request_tokens",
        "auth_mode",
        "auth_type",
        "token_type",
        "has_token",
        "is_authenticated",
        "key_name",
        "route_key",
        "turn_key",
        "key",
        "author",
        "authors",
    }
)

# (type, compiled regex, group index holding the secret value)
# Order matters: whole-block and header patterns first, then vendor formats,
# then generic key/value, then bare high-entropy strings next to a key name.
_PATTERNS: list[tuple[str, re.Pattern[str], int]] = [
    (
        "pem",
        re.compile(
            r"(-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----)",  # security-review: ignore - detection regex, not a credential
        ),
        1,
    ),
    ("cookie", re.compile(r"(?i)\b(?:Set-Cookie|Cookie)\s*[:=]\s*([^\r\n]+)"), 1),
    ("bearer", re.compile(r"(?i)\bBearer\s+(" + _VALUE_CHARS + r"{8,})"), 1),
    (
        "authorization",
        re.compile(
            r"(?i)\bAuthorization\s*[:=]\s*[\"']?Digest\s+("
            r"[A-Za-z0-9_.-]+=(?:\"[^\"\r\n]*\"|" + _VALUE_CHARS + r"+)"
            r"(?:,\s*[A-Za-z0-9_.-]+=(?:\"[^\"\r\n]*\"|" + _VALUE_CHARS + r"+))*)"
        ),
        1,
    ),
    (
        "authorization",
        re.compile(
            r"(?i)\bAuthorization\s*[:=]\s*[\"']?(?:(?:Basic|Token|ApiKey|Digest)\s+)?(" + _VALUE_CHARS + r"{8,})"
        ),
        1,
    ),
    (
        "jwt",
        re.compile(r"\b(eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,})"),
        1,
    ),
    ("aws-key", re.compile(r"\b((?:AKIA|ASIA)[0-9A-Z]{16})\b"), 1),
    ("github", re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{20,})\b"), 1),
    ("slack", re.compile(r"\b(xox[abp]-[A-Za-z0-9-]{10,})\b"), 1),
    ("gitlab", re.compile(r"\b(glpat-[A-Za-z0-9_-]{20,})"), 1),
    ("npm", re.compile(r"\b(npm_[A-Za-z0-9]{30,})\b"), 1),
    ("huggingface", re.compile(r"\b(hf_[A-Za-z0-9]{30,})\b"), 1),
    ("vercel", re.compile(r"\b(vck_[A-Za-z0-9_-]{20,})"), 1),
    ("docker", re.compile(r"\b(dckr_pat_[A-Za-z0-9_-]{20,})"), 1),
    ("google", re.compile(r"\b(AIza[0-9A-Za-z_-]{35})\b"), 1),
    ("stripe", re.compile(r"\b(sk_(?:live|test)_[A-Za-z0-9]{8,})\b"), 1),
    ("openai", re.compile(r"\b(sk-[A-Za-z0-9_-]{20,})\b"), 1),
    (
        "url-cred",
        re.compile(r"\b[A-Za-z][A-Za-z0-9+.-]{0,31}://[^\s/:@]+:([^\s/@]+)@"),
        1,
    ),
    (
        "kv",
        re.compile(
            r"(?i)[\"']?\b(?:"
            + _KEY_CHARS
            + _SENSITIVE_KEY
            + _KEY_CHARS
            + r")[\"']?\s*[:=]\s*[\"']?("
            + _VALUE_CHARS
            + r"{8,})"
        ),
        1,
    ),
    (
        "entropy",
        re.compile(
            r"(?i)\b" + _KEY_CHARS + _SENSITIVE_KEY + _KEY_CHARS + r"\W{1,6}((?:[A-Za-z0-9+/=_-]{32,}|[0-9a-f]{32,}))"
        ),
        1,
    ),
]

_PROTECTED_NAMES = frozenset({".env", "token.json", ".tokens", "keyring"})
_PROTECTED_DIRS = frozenset({".ssh", ".gnupg", ".aws", ".config", "secrets", "keyring"})
_PROTECTED_SUFFIXES = frozenset({".pem", ".key", ".p12", ".pfx"})


def _placeholder(kind: str, value: str) -> str:
    if len(value) >= LAST4_MIN_LEN:
        return f"<redacted:{kind}:{value[-4:]}>"
    return f"<redacted:{kind}>"


def redact_text(text: str) -> tuple[str, list[str]]:
    """Redact secrets in ``text``.

    Args:
        text: Any string. Non-strings are returned unchanged with no types.

    Returns:
        ``(redacted_text, types)`` where ``types`` lists one entry per redacted
        value (duplicates kept so ``len(types)`` is the count).
    """
    if not isinstance(text, str) or not text:
        return text, []

    found: list[str] = []

    for kind, pattern, group in _PATTERNS:

        def _sub(m: re.Match[str], kind: str = kind, group: int = group) -> str:
            value = m.group(group)
            found.append(kind)
            head = m.string[m.start() : m.start(group)]
            tail = m.string[m.end(group) : m.end()]
            return head + _placeholder(kind, value) + tail

        text = pattern.sub(_sub, text)

    return text, found


def _is_sensitive_dict_key(key: str) -> bool:
    """Return True when ``key`` names a secret field and is not a metric/config key."""
    norm = key.strip().lower()
    if not norm or norm in _NON_SECRET_KEYS:
        return False
    return bool(_SENSITIVE_DICT_KEY_RE.fullmatch(norm))


def _walk(node: Any, counter: list[int]) -> Any:
    if isinstance(node, str):
        out, types = redact_text(node)
        counter[0] += len(types)
        return out
    if isinstance(node, dict):
        walked: dict[Any, Any] = {}
        for key, value in node.items():
            # A key is text too: a URL or header line used as a key can carry a secret.
            new_key = _walk(key, counter) if isinstance(key, str) else key
            while new_key in walked:  # two keys redacted to one placeholder must not merge
                new_key = f"{new_key}#"
            if (
                isinstance(key, str)
                and isinstance(value, str)
                and _is_sensitive_dict_key(key)
                and len(value.strip()) >= 8
                and not value.lstrip().startswith("<redacted:")
            ):
                redacted_val, types = redact_text(value)
                if types and redacted_val.lstrip().startswith("<redacted:"):
                    counter[0] += len(types)
                    walked[new_key] = redacted_val
                else:
                    counter[0] += 1
                    walked[new_key] = _placeholder("kv", value)
            else:
                walked[new_key] = _walk(value, counter)
        return walked
    if isinstance(node, (list, tuple)):
        walked_seq = [_walk(v, counter) for v in node]
        return tuple(walked_seq) if isinstance(node, tuple) else walked_seq
    return node


def redact_payload(payload: dict) -> tuple[dict, int]:
    """Deep-copy ``payload`` and redact secrets from every part that carries request text.

    Walks ``payload["state"]`` (str, dict keys and values, list, tuple, recursively)
    and every field of each entry in ``payload["questions"]``.

    Returns:
        ``(redacted_payload, count)`` with ``count`` the number of values redacted.
    """
    out = copy.deepcopy(payload)
    counter = [0]
    if "state" in out:
        out["state"] = _walk(out["state"], counter)
    questions = out.get("questions")
    if isinstance(questions, dict):
        for qid, q in questions.items():
            if isinstance(q, dict):
                questions[qid] = _walk(q, counter)
    elif isinstance(questions, list):
        for i, q in enumerate(questions):
            if isinstance(q, dict):
                questions[i] = _walk(q, counter)
    elif isinstance(questions, tuple):
        out["questions"] = tuple(_walk(q, counter) if isinstance(q, dict) else q for q in questions)
    return out, counter[0]


def is_protected_path(path: str | PurePath) -> bool:
    """Return True when ``path`` names a credential/secret file or lives under a secret directory."""
    p = PurePath(str(path))
    name = p.name
    parts = set(p.parts[:-1])
    if parts & _PROTECTED_DIRS:
        return True
    if name in _PROTECTED_NAMES:
        return True
    if name.startswith(".env"):
        return True
    if p.suffix.lower() in _PROTECTED_SUFFIXES:
        return True
    if name.startswith("id_"):
        return True
    if name.startswith("credentials"):
        return True
    return bool(name.startswith("service-account") and name.endswith(".json"))


# A tool input that names one of these is withheld whole: the content is a credential
# file by construction, and the path alone says enough to Jev. Twin of
# ``namesProtectedPath`` in plugins/jev-auto-compact/hooks/redact.mjs.
_PROTECTED_INPUT = re.compile(
    "|".join(
        [
            r"(?:^|[\s\"'=/\\])\.env(?:\.[A-Za-z0-9_-]+)?\b",
            r"\.pem\b",
            r"\.key\b",
            r"(?:^|[\s\"'=/\\])id_[A-Za-z0-9]+\b",
            r"\.ssh[/\\]",
            r"\.aws[/\\]",
            r"\.gnupg[/\\]",
            r"\btoken\.json\b",
            r"\bcredentials[^/\\\s\"']*",
        ]
    ),
    re.IGNORECASE,
)

WITHHELD_INPUT = "[input withheld: protected path]"


def names_protected_path(text: str) -> bool:
    """Return True when a tool input string names a credential file or secret directory."""
    return bool(_PROTECTED_INPUT.search(str(text)))


def redact_tool_input(text: str) -> tuple[str, int]:
    """Redact one tool input: withheld whole when it names a protected path, else :func:`redact_text`.

    Returns ``(text, count)``; a withheld input counts as one redaction.
    """
    if names_protected_path(text):
        return WITHHELD_INPUT, 1
    out, types = redact_text(text)
    return out, len(types)


def main() -> int:
    text = sys.stdin.read()
    out, types = redact_text(text)
    sys.stdout.write(out)
    if types:
        print(f"[jev-redact] {len(types)} value(s) redacted: {sorted(set(types))}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
