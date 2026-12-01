"""Tests for scripts/jev_redact.py.

All secret-looking values here are obviously fake (repeated X / x characters).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import jev_redact

FAKE_AWS = "AKIA" + "X" * 16
FAKE_ASIA = "ASIA" + "X" * 16
FAKE_GHP = "ghp_" + "x" * 36
FAKE_GHO = "gho_" + "x" * 36
FAKE_OPENAI = "sk-" + "x" * 40
FAKE_STRIPE = "sk_live_" + "x" * 24
FAKE_STRIPE_TEST = "sk_test_" + "x" * 24
FAKE_SLACK = "xoxb-" + "1234567890-" + "x" * 24
FAKE_GOOGLE = "AIza" + "x" * 35
FAKE_JWT = "eyJ" + "a" * 20 + "." + "b" * 30 + "." + "c" * 40
FAKE_PEM = "-----BEGIN RSA PRIVATE KEY-----\nMIIEfakefakefake\nfakefake==\n-----END RSA PRIVATE KEY-----"  # security-review: ignore - synthetic redaction fixture
FAKE_HEX40 = "a" * 40


def _assert_gone(out: str, value: str) -> None:
    assert value not in out
    assert "<redacted:" in out


class TestVendorTokens:
    @pytest.mark.parametrize(
        ("value", "kind"),
        [
            (FAKE_AWS, "aws-key"),
            (FAKE_ASIA, "aws-key"),
            (FAKE_GHP, "github"),
            (FAKE_GHO, "github"),
            (FAKE_OPENAI, "openai"),
            (FAKE_STRIPE, "stripe"),
            (FAKE_STRIPE_TEST, "stripe"),
            (FAKE_SLACK, "slack"),
            (FAKE_GOOGLE, "google"),
            (FAKE_JWT, "jwt"),
            ("glpat-" + "x" * 20, "gitlab"),
            ("npm_" + "x" * 36, "npm"),
            ("hf_" + "x" * 34, "huggingface"),
            ("vck_" + "x" * 32, "vercel"),
            ("dckr_pat_" + "x" * 27, "docker"),
        ],
    )
    def test_redacts_each_vendor_format(self, value: str, kind: str) -> None:
        out, types = jev_redact.redact_text(f"value is {value} end")
        _assert_gone(out, value)
        assert types == [kind]
        assert f"<redacted:{kind}:{value[-4:]}>" in out

    def test_pem_block_replaced_whole(self) -> None:
        out, types = jev_redact.redact_text(f"cat key\n{FAKE_PEM}\ndone")
        assert "PRIVATE KEY" not in out
        assert "MIIEfake" not in out
        assert types == ["pem"]
        assert out == "cat key\n<redacted:pem:---->\ndone"


class TestHeaders:
    def test_bearer(self) -> None:
        out, types = jev_redact.redact_text("Authorization: Bearer " + "t" * 30)
        assert "t" * 30 not in out
        assert "bearer" in types

    def test_authorization_basic(self) -> None:
        out, types = jev_redact.redact_text("Authorization: Basic " + "QUJD" * 6)
        assert "QUJD" * 6 not in out
        assert types == ["authorization"]

    @pytest.mark.parametrize(
        ("header", "secret"),
        [
            ("Authorization: Token " + "t" * 20, "t" * 20),
            ("Authorization: ApiKey " + "k" * 20, "k" * 20),
            ('Authorization: Digest username="alice", response="' + "d" * 32 + '"', "d" * 32),
        ],
    )
    def test_authorization_schemes(self, header: str, secret: str) -> None:
        out, types = jev_redact.redact_text(header)
        assert secret not in out
        assert types == ["authorization"]
        assert "<redacted:authorization:" in out

    def test_cookie_and_set_cookie(self) -> None:
        text = "Cookie: session=abcdefghijklmnop; other=1\nSet-Cookie: sid=zyxwvutsrqponm; Path=/"
        out, types = jev_redact.redact_text(text)
        assert "abcdefghijklmnop" not in out
        assert "zyxwvutsrqponm" not in out
        assert types == ["cookie", "cookie"]


class TestKeyValue:
    @pytest.mark.parametrize(
        "text",
        [
            "API_KEY=supersecretvalue123",
            "api-key: supersecretvalue123",
            '"password": "supersecretvalue123"',  # security-review: ignore - synthetic redaction fixture
            "DB_PASSWORD='supersecretvalue123'",  # security-review: ignore - synthetic redaction fixture
            "private_token=supersecretvalue123",
            "credential = supersecretvalue123",
            "auth_secret=supersecretvalue123",
        ],
    )
    def test_kv_forms(self, text: str) -> None:
        out, types = jev_redact.redact_text(text)
        assert "supersecretvalue123" not in out
        assert types == ["kv"]
        assert out.endswith("<redacted:kv:e123>") or out.endswith("<redacted:kv:e123>'") or "<redacted:kv:e123>" in out

    def test_short_value_no_last4(self) -> None:
        out, types = jev_redact.redact_text("token=abcdefgh")
        assert out == "token=<redacted:kv>"
        assert types == ["kv"]

    def test_value_under_8_chars_untouched(self) -> None:
        out, types = jev_redact.redact_text("token=abc")
        assert out == "token=abc"
        assert types == []

    def test_url_credentials(self) -> None:
        out, types = jev_redact.redact_text("postgres://user:hunter2hunter2@db.internal:5432/app")
        assert "hunter2hunter2" not in out
        assert "user:" in out
        assert "@db.internal" in out
        assert types == ["url-cred"]

    def test_entropy_next_to_key_name(self) -> None:
        blob = "A" * 44
        out, types = jev_redact.redact_text(f"aws_secret_access_key -> {blob}")
        assert blob not in out
        assert types == ["entropy"]

    def test_aws_secret_key_pair(self) -> None:
        secret = "w" * 40  # security-review: ignore - synthetic redaction fixture
        text = f"aws_access_key_id = {FAKE_AWS}\naws_secret_access_key = {secret}"
        out, types = jev_redact.redact_text(text)
        assert FAKE_AWS not in out
        assert secret not in out
        assert sorted(types) == ["aws-key", "kv"]


class TestNegativeCases:
    @pytest.mark.parametrize(
        "text",
        [
            "id = 123e4567-e89b-12d3-a456-426614174000",
            f"commit {FAKE_HEX40} (HEAD -> main)",
            "src='data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAUAAAAFCAYAAACNbyblAAAAHElEQVQI12P4'",
            "def authenticate(user): return user.is_active",
            "author = 'Alice'",
            "the task-list is long and the desk-lamp is on",
            "SELECT * FROM tokens WHERE id = 1",
        ],
    )
    def test_untouched(self, text: str) -> None:
        out, types = jev_redact.redact_text(text)
        assert out == text
        assert types == []

    def test_empty_and_non_string(self) -> None:
        assert jev_redact.redact_text("") == ("", [])
        assert jev_redact.redact_text(None) == (None, [])  # type: ignore[arg-type]


class TestRedactPayload:
    def test_walks_state_and_questions(self) -> None:
        payload = {
            "model": "jev-latest",
            "state": {
                "text": f"export GITHUB_TOKEN={FAKE_GHP}",
                "history": [{"role": "user", "text": f"use {FAKE_AWS}"}, {"n": 3}],
                "nested": {"deep": [f"{FAKE_OPENAI}"]},
            },
            "questions": [
                {"id": "q1", "instructions": f"is {FAKE_JWT} valid", "criteria": ["clean", FAKE_SLACK]},
                {"id": "q2", "instructions": "no secrets here"},
            ],
        }
        original = repr(payload)
        out, n = jev_redact.redact_payload(payload)
        assert n == 5
        assert repr(payload) == original  # input untouched (deep copy)
        dumped = repr(out)
        for fake in (FAKE_GHP, FAKE_AWS, FAKE_OPENAI, FAKE_JWT, FAKE_SLACK):
            assert fake not in dumped
        assert out["model"] == "jev-latest"
        assert out["state"]["history"][1] == {"n": 3}
        assert out["questions"][1]["instructions"] == "no secrets here"

    def test_walks_dict_shaped_question_instructions_and_criteria(self) -> None:
        payload = {
            "state": {"safe": True},
            "questions": {
                "first": {
                    "type": "noul",
                    "instructions": f"classify token={FAKE_GHP}",
                    "criteria": {"yes": f"contains {FAKE_OPENAI}"},
                },
                "second": {"type": "noul", "instructions": "no secrets"},
            },
        }

        out, n = jev_redact.redact_payload(payload)

        assert n == 2
        dumped = repr(out)
        assert FAKE_GHP not in dumped
        assert FAKE_OPENAI not in dumped
        assert FAKE_GHP in repr(payload)

    def test_clean_payload_count_zero(self) -> None:
        payload = {"state": {"text": "hello world"}, "questions": [{"id": "q", "instructions": "ok"}]}
        out, n = jev_redact.redact_payload(payload)
        assert n == 0
        assert out == payload

    def test_redacts_secrets_in_dict_keys(self) -> None:
        payload = {"state": {f"https://host/x?access_token={FAKE_HEX40}": "page", "plain": FAKE_GHP}, "questions": {}}
        out, n = jev_redact.redact_payload(payload)
        assert n == 2
        dumped = repr(out)
        assert FAKE_HEX40 not in dumped
        assert FAKE_GHP not in dumped
        assert "plain" in out["state"]

    def test_keys_that_redact_to_one_placeholder_do_not_merge(self) -> None:
        payload = {"state": {f"token={'a' * 12}": 1, f"token={'a' * 12}.": 2}, "questions": {}}
        out, _ = jev_redact.redact_payload(payload)
        assert sorted(out["state"].values()) == [1, 2]

    def test_redacts_every_question_field(self) -> None:
        payload = {
            "state": {},
            "questions": {
                "q": {"type": "noul", "instructions": "x", "note": f"seen {FAKE_GHP}", "examples": [FAKE_AWS]}
            },
        }
        out, n = jev_redact.redact_payload(payload)
        assert n == 2
        assert FAKE_GHP not in repr(out)
        assert FAKE_AWS not in repr(out)

    def test_redacts_secrets_inside_tuples(self) -> None:
        payload = {
            "state": {
                "pair": (f"token={FAKE_GHP}", ("nested", {"key": FAKE_AWS})),
                "clean": ("safe", 42),
            },
            "questions": ({"id": "q1", "instructions": "ok", "examples": (FAKE_OPENAI, "plain")},),
        }
        original = repr(payload)
        out, n = jev_redact.redact_payload(payload)
        assert n == 3
        assert repr(payload) == original
        assert isinstance(out["state"]["pair"], tuple)
        assert isinstance(out["state"]["pair"][1], tuple)
        assert isinstance(out["questions"], tuple)
        assert isinstance(out["questions"][0]["examples"], tuple)
        assert out["state"]["clean"] == ("safe", 42)
        dumped = repr(out)
        for fake in (FAKE_GHP, FAKE_AWS, FAKE_OPENAI):
            assert fake not in dumped

    def test_redacts_nested_sensitive_key_dict_values(self) -> None:
        payload = {
            "state": {
                "api_key": "my_raw_secret_val",
                "nested": {
                    "password": "supersecret123",  # security-review: ignore - synthetic redaction fixture
                    "auth_token": "already_raw_tok_9999",  # security-review: ignore - synthetic redaction fixture
                    "short_token": "short",
                    "already_done": "<redacted:kv:1234>",
                    "vendor_api_key": FAKE_GHP,
                },
            },
            "questions": {},
        }
        out, n = jev_redact.redact_payload(payload)
        assert n == 4
        assert out["state"]["api_key"] == "<redacted:kv:_val>"
        assert out["state"]["nested"]["password"] == "<redacted:kv:t123>"
        assert out["state"]["nested"]["auth_token"] == "<redacted:kv:9999>"
        assert out["state"]["nested"]["short_token"] == "short"
        assert out["state"]["nested"]["already_done"] == "<redacted:kv:1234>"
        assert out["state"]["nested"]["vendor_api_key"] == "<redacted:github:xxxx>"
        # Idempotent on second pass
        out2, n2 = jev_redact.redact_payload(out)
        assert n2 == 0
        assert out2 == out

    def test_non_secret_metric_and_config_keys_untouched(self) -> None:
        payload = {
            "state": {
                "input_tokens": "12345678",
                "output_tokens": 99999999,
                "max_tokens": "10000000",
                "total_tokens": "87654321",
                "cache_read_tokens": "11112222",
                "auth_mode": "oauth2_pkce",
                "auth_type": "service_account",
                "token_type": "bearer_jwt",
                "route_key": "some_long_route_key",
                "turn_key": "turn_00000001",
                "key_name": "primary_index_key",
                "key": "non_secret_identifier",
            },
            "questions": {},
        }
        out, n = jev_redact.redact_payload(payload)
        assert n == 0
        assert out == payload

    def test_redos_regression_long_dotted_secret_string_is_fast(self) -> None:
        import time

        # ~12 KB dotted string containing "secret" without a matching separator.
        # Unbounded [A-Za-z0-9_.-]* backtracks quadratically (>5s); bounded {0,64} is linear.
        adversarial = "a." * 3000 + "secret" + ".a" * 3000
        start = time.monotonic()
        out, types = jev_redact.redact_text(adversarial)
        elapsed = time.monotonic() - start
        assert elapsed < 0.5, f"redact_text took {elapsed:.3f}s on 12KB dotted string"
        assert out == adversarial
        assert types == []


class TestToolInput:
    @pytest.mark.parametrize(
        "text",
        [
            '{"file_path":"/home/u/app/.env"}',
            '{"command":"cat ~/.ssh/id_rsa"}',
            '{"file_path":"/home/u/.aws/credentials"}',
            '{"command":"openssl x509 -in cert.pem"}',
        ],
    )
    def test_protected_path_input_is_withheld_whole(self, text: str) -> None:
        out, count = jev_redact.redact_tool_input(text)
        assert out == jev_redact.WITHHELD_INPUT
        assert count == 1

    def test_ordinary_input_is_redacted_not_withheld(self) -> None:
        out, count = jev_redact.redact_tool_input(f'{{"command":"echo {FAKE_GHP}"}}')
        assert FAKE_GHP not in out
        assert out != jev_redact.WITHHELD_INPUT
        assert count == 1

    def test_clean_input_unchanged(self) -> None:
        text = '{"file_path":"/src/app.py"}'
        assert jev_redact.redact_tool_input(text) == (text, 0)


class TestProtectedPath:
    @pytest.mark.parametrize(
        "path",
        [
            "/home/u/project/.env",
            "/home/u/project/.env.local",
            "certs/server.pem",
            "/home/u/.ssh/id_ed25519",
            "id_rsa",
            "token.json",
            "client.p12",
            "credentials.json",
            "service-account-prod.json",
            "/home/u/.gnupg/pubring.kbx",
            "/home/u/.config/gh/hosts.yml",
            "deploy/secrets/db.yaml",
            "keyring",
            "/var/lib/keyring/x",
        ],
    )
    def test_protected(self, path: str) -> None:
        assert jev_redact.is_protected_path(path) is True
        assert jev_redact.is_protected_path(Path(path)) is True

    @pytest.mark.parametrize(
        "path",
        [
            "/home/u/project/main.py",
            "README.md",
            "environment.yml",
            "docs/identity.md",
            "src/keys.py",
            "service-account.md",
            "tests/test_env.py",
        ],
    )
    def test_not_protected(self, path: str) -> None:
        assert jev_redact.is_protected_path(path) is False
