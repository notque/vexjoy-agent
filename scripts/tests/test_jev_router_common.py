"""Tests for scripts/jev_router_common.py Score helpers.

A live Jev Score answer is ``{"score": <float mean of 0..n-1>, ...}``. These
helpers turn that mean into a criteria index or a [0, 1] value.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import jev_router_common as common


class TestScoreLevel:
    @pytest.mark.parametrize(
        ("mean", "expected"),
        [(0.0, 0), (0.4, 0), (1.5, 2), (2.3, 2), (2.7, 3), (3.5, 4), (4.0, 4)],
    )
    def test_rounds_mean_to_nearest_level(self, mean: float, expected: int) -> None:
        assert common.score_level({"score": mean}, 5) == expected

    def test_clamps_above_top_level(self) -> None:
        assert common.score_level({"score": 9.9}, 5) == 4

    def test_clamps_below_zero(self) -> None:
        assert common.score_level({"score": -3.0}, 5) == 0

    def test_int_score_accepted(self) -> None:
        assert common.score_level({"score": 3}, 5) == 3

    @pytest.mark.parametrize("bad", ["High risk", None, True, False, [2], {"x": 1}])
    def test_non_numeric_returns_none(self, bad: object) -> None:
        assert common.score_level({"score": bad}, 5) is None

    def test_missing_score_returns_none(self) -> None:
        assert common.score_level({"probabilities": {"0": 1.0}}, 5) is None

    def test_zero_levels_returns_none(self) -> None:
        assert common.score_level({"score": 1.0}, 0) is None

    def test_single_level_always_zero(self) -> None:
        assert common.score_level({"score": 7.0}, 1) == 0


class TestScoreNormalized:
    @pytest.mark.parametrize(
        ("mean", "n", "expected"),
        [(0.0, 5, 0.0), (2.0, 5, 0.5), (4.0, 5, 1.0), (1.0, 3, 0.5), (1.5, 4, 0.5)],
    )
    def test_divides_by_top_level(self, mean: float, n: int, expected: float) -> None:
        assert common.score_normalized({"score": mean}, n) == pytest.approx(expected)

    def test_clamps_to_unit_interval(self) -> None:
        assert common.score_normalized({"score": 12.0}, 5) == 1.0
        assert common.score_normalized({"score": -1.0}, 5) == 0.0

    @pytest.mark.parametrize("bad", ["2.7", None, True])
    def test_non_numeric_returns_none(self, bad: object) -> None:
        assert common.score_normalized({"score": bad}, 5) is None

    @pytest.mark.parametrize("n", [0, 1])
    def test_fewer_than_two_levels_returns_none(self, n: int) -> None:
        assert common.score_normalized({"score": 0.0}, n) is None

    def test_no_rounding(self) -> None:
        assert common.score_normalized({"score": 2.3}, 5) == pytest.approx(0.575)


class TestCallJevRedaction:
    """call_jev must redact the payload before it leaves the host."""

    def test_sent_body_is_redacted(self, capsys) -> None:
        from unittest.mock import MagicMock, patch

        fake_token = "ghp_" + "x" * 36
        payload = {
            "model": "jev-latest",
            "state": {"text": f"export GITHUB_TOKEN={fake_token}"},
            "questions": [{"id": "q", "type": "noul", "instructions": f"uses {fake_token}?"}],
        }
        sent: dict[str, bytes] = {}

        def fake_urlopen(request, timeout=None):
            sent["body"] = request.data
            resp = MagicMock()
            resp.read.return_value = b'{"answers": {"q": {"noul": 0.1}}}'
            resp.__enter__.return_value = resp
            resp.__exit__.return_value = False
            return resp

        with patch.object(common, "_open_url", side_effect=fake_urlopen):
            data, _latency = common.call_jev(payload, "fake-api-key-not-real", timeout=1.0)

        body = sent["body"].decode("utf-8")
        assert fake_token not in body
        assert "<redacted:github:xxxx>" in body
        assert body.count("<redacted:") == 2
        assert data["answers"]["q"]["noul"] == 0.1
        # Caller's payload is untouched (deep copy).
        assert fake_token in payload["state"]["text"]
        err = capsys.readouterr().err
        assert "[jev-redact] 2 value(s) redacted before send" in err
        assert fake_token not in err

    def test_clean_payload_no_stderr_line(self, capsys) -> None:
        from unittest.mock import MagicMock, patch

        def fake_urlopen(request, timeout=None):
            resp = MagicMock()
            resp.read.return_value = b'{"answers": {}}'
            resp.__enter__.return_value = resp
            resp.__exit__.return_value = False
            return resp

        with patch.object(common, "_open_url", side_effect=fake_urlopen):
            common.call_jev({"state": {"text": "hello"}, "questions": []}, "fake-api-key-not-real", timeout=1.0)
        assert "[jev-redact]" not in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Task 1/2/5 tests: payload hash, cache, dedupe, breaker, answer persistence
# ---------------------------------------------------------------------------

import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import time
from unittest.mock import MagicMock, patch


class TestPayloadHash:
    """Task 1a: sha256 of canonical JSON, first 16 hex."""

    def test_deterministic(self) -> None:
        p = {"model": "jev-latest", "questions": {"a": 1}, "state": {"x": "y"}}
        h1 = common._payload_hash(p)
        h2 = common._payload_hash(p)
        assert h1 == h2
        assert len(h1) == 16
        assert all(c in "0123456789abcdef" for c in h1)

    def test_sort_keys_matters(self) -> None:
        """Different key order produces the same hash."""
        p1 = {"a": 1, "b": 2}
        p2 = {"b": 2, "a": 1}
        assert common._payload_hash(p1) == common._payload_hash(p2)

    def test_different_payloads_differ(self) -> None:
        p1 = {"model": "a", "state": {"x": 1}}
        p2 = {"model": "a", "state": {"x": 2}}
        assert common._payload_hash(p1) != common._payload_hash(p2)


class TestAnswersJson:
    """Task 1b: extract answers dict as compact JSON."""

    def test_extracts_answers(self) -> None:
        data = {"answers": {"q1": {"noul": 0.8}}, "usage": {"input_tokens": 10}}
        aj = common._answers_json(data)
        assert aj is not None
        parsed = json.loads(aj)
        assert parsed == {"q1": {"noul": 0.8}}
        # Must not contain usage or state
        assert "input_tokens" not in aj

    def test_missing_answers_returns_none(self) -> None:
        assert common._answers_json({"usage": {}}) is None

    def test_oversized_returns_none(self) -> None:
        big = {"answers": {"k": "x" * 70000}}
        assert common._answers_json(big) is None


def _fake_urlopen_factory(response_json: dict | None = None, status_code: int = 200):
    """Return a urlopen side_effect function that returns a fixed response."""
    call_count = {"n": 0}

    def fake_urlopen(request, timeout=None):
        call_count["n"] += 1
        if status_code != 200:
            exc = MagicMock()
            exc.code = status_code
            exc.read.return_value = b"error"
            raise common.urllib.error.HTTPError(
                url="http://test",
                code=status_code,
                msg="err",
                hdrs=None,
                fp=exc,
            )
        resp = MagicMock()
        body = json.dumps(response_json or {"answers": {}}).encode()
        resp.read.return_value = body
        resp.__enter__.return_value = resp
        resp.__exit__.return_value = False
        return resp

    return fake_urlopen, call_count


class TestCache:
    """Task 2: on-disk cache. Isolation via autouse _isolate_jev_state fixture."""

    def test_cache_hit_no_network(self) -> None:
        """Second identical call does not hit the network."""
        resp = {"answers": {"q": {"noul": 0.7}}}
        fake_urlopen, call_count = _fake_urlopen_factory(resp)

        with (
            patch.dict(os.environ, {"JEV_CACHE_TTL_S": "120"}),
            patch.object(common, "_open_url", side_effect=fake_urlopen),
        ):
            data1, lat1 = common.call_jev({"state": {}, "questions": {"q": {}}}, "fk", timeout=5.0)
            data2, lat2 = common.call_jev({"state": {}, "questions": {"q": {}}}, "fk", timeout=5.0)

        assert call_count["n"] == 1  # only one network call
        assert data1["answers"]["q"]["noul"] == 0.7
        assert data2["answers"]["q"]["noul"] == 0.7
        assert lat2 == 0.0
        assert data2.get("_meta", {}).get("cached") is True

    def test_different_payload_hits_network(self) -> None:
        resp = {"answers": {"q": {"noul": 0.5}}}
        fake_urlopen, call_count = _fake_urlopen_factory(resp)

        with (
            patch.dict(os.environ, {"JEV_CACHE_TTL_S": "120"}),
            patch.object(common, "_open_url", side_effect=fake_urlopen),
        ):
            common.call_jev({"state": {"a": 1}, "questions": {"q": {}}}, "fk", timeout=5.0)
            common.call_jev({"state": {"a": 2}, "questions": {"q": {}}}, "fk", timeout=5.0)

        assert call_count["n"] == 2

    def test_ttl_expiry_refetches(self) -> None:
        resp = {"answers": {"q": {"noul": 0.9}}}
        fake_urlopen, call_count = _fake_urlopen_factory(resp)

        real_time = time.time
        clock = {"now": real_time()}

        with (
            patch.dict(os.environ, {"JEV_CACHE_TTL_S": "10"}),
            patch.object(common.time, "time", side_effect=lambda: clock["now"]),
            patch.object(common, "_open_url", side_effect=fake_urlopen),
        ):
            common.call_jev({"state": {}, "questions": {"q": {}}}, "fk", timeout=5.0)
            clock["now"] += 11  # advance past the 10 s TTL
            common.call_jev({"state": {}, "questions": {"q": {}}}, "fk", timeout=5.0)

        assert call_count["n"] == 2

    def test_ttl_zero_disables_cache(self) -> None:
        resp = {"answers": {"q": {"noul": 0.5}}}
        fake_urlopen, call_count = _fake_urlopen_factory(resp)

        with (
            patch.dict(os.environ, {"JEV_CACHE_TTL_S": "0"}),
            patch.object(common, "_open_url", side_effect=fake_urlopen),
        ):
            common.call_jev({"state": {}, "questions": {"q": {}}}, "fk", timeout=5.0)
            common.call_jev({"state": {}, "questions": {"q": {}}}, "fk", timeout=5.0)

        assert call_count["n"] == 2

    def test_multithreaded_cache_store_and_lookup(self) -> None:
        """Concurrent threads share _cache_conn without ProgrammingError or lost writes."""
        n_threads = 8
        barrier = threading.Barrier(n_threads)
        errors: list[Exception] = []
        results: dict[int, dict | None] = {}

        with patch.dict(os.environ, {"JEV_CACHE_TTL_S": "120"}):
            # Prime connection on the main thread so worker threads exercise cross-thread access.
            common._cache_store("shared-seed", {"q": {"noul": 0.42}}, "jev-test")

            def worker(idx: int) -> None:
                try:
                    barrier.wait(timeout=5.0)
                    assert common._cache_lookup("shared-seed") == {"q": {"noul": 0.42}}
                    key = f"worker-{idx}"
                    expected = {"q": {"noul": round(idx / n_threads, 3)}}
                    common._cache_store(key, expected, "jev-test")
                    results[idx] = common._cache_lookup(key)
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_threads)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10.0)

        assert not errors, f"multi-threaded cache errors: {errors!r}"
        assert len(results) == n_threads
        for idx in range(n_threads):
            assert results[idx] == {"q": {"noul": round(idx / n_threads, 3)}}


class TestCircuitBreaker:
    """Task 5: circuit breaker on auth/billing errors. Isolation via autouse fixture."""

    def test_402_trips_breaker_second_call_no_network(self) -> None:
        """A 402 response trips the breaker; next call raises immediately without network."""
        fake_urlopen, call_count = _fake_urlopen_factory(status_code=402)

        with (
            patch.dict(os.environ, {"JEV_CACHE_TTL_S": "0", "JEV_BREAKER_TTL_S": "60"}),
            patch.object(common, "_open_url", side_effect=fake_urlopen),
        ):
            with pytest.raises(RuntimeError, match="HTTP 402"):
                common.call_jev({"state": {}, "questions": {}}, "fk", timeout=5.0)

            # Second call should not hit the network
            with pytest.raises(RuntimeError, match="HTTP 402 \\(breaker\\)"):
                common.call_jev({"state": {}, "questions": {}}, "fk", timeout=5.0)

        assert call_count["n"] == 1  # only one network call

    def test_breaker_file_written(self) -> None:
        """The breaker writes to disk so other processes can read it."""
        fake_urlopen, _ = _fake_urlopen_factory(status_code=402)

        with (
            patch.dict(os.environ, {"JEV_CACHE_TTL_S": "0", "JEV_BREAKER_TTL_S": "60"}),
            patch.object(common, "_open_url", side_effect=fake_urlopen),
            pytest.raises(RuntimeError),
        ):
            common.call_jev({"state": {}, "questions": {}}, "fk", timeout=5.0)

        assert common._breaker_path().exists()
        data = json.loads(common._breaker_path().read_text())
        assert data["status"] == 402
        assert "ts" in data

    def test_ttl_expiry_reprobes(self) -> None:
        """After the breaker TTL expires, the next call makes a network request."""
        call_count = {"n": 0}

        def fake_urlopen(request, timeout=None):
            call_count["n"] += 1
            if call_count["n"] == 1:
                exc = MagicMock()
                exc.code = 402
                exc.read.return_value = b"billing"
                raise common.urllib.error.HTTPError(
                    url="http://test",
                    code=402,
                    msg="err",
                    hdrs=None,
                    fp=exc,
                )
            # Second attempt succeeds
            resp = MagicMock()
            resp.read.return_value = b'{"answers": {"q": {"noul": 0.5}}}'
            resp.__enter__.return_value = resp
            resp.__exit__.return_value = False
            return resp

        real_time = time.time
        clock = {"now": real_time()}

        with (
            patch.dict(os.environ, {"JEV_CACHE_TTL_S": "0", "JEV_BREAKER_TTL_S": "10"}),
            patch.object(common.time, "time", side_effect=lambda: clock["now"]),
            patch.object(common, "_open_url", side_effect=fake_urlopen),
        ):
            with pytest.raises(RuntimeError, match="HTTP 402"):
                common.call_jev({"state": {}, "questions": {"q": {}}}, "fk", timeout=5.0)

            clock["now"] += 11  # advance past the 10 s breaker TTL
            common._jev_down = None  # clear in-process flag to test file TTL

            data, _ = common.call_jev({"state": {}, "questions": {"q": {}}}, "fk", timeout=5.0)

        assert call_count["n"] == 2
        assert data["answers"]["q"]["noul"] == 0.5

    def test_breaker_read_from_file_keeps_its_original_expiry(self) -> None:
        """A breaker another process tripped 50 s ago (TTL 60) expires 10 s from now, not 60."""
        common._breaker_path().write_text(json.dumps({"status": 402, "ts": time.time() - 50}), encoding="utf-8")
        common._jev_down = None
        with patch.dict(os.environ, {"JEV_BREAKER_TTL_S": "60"}):
            assert common._check_breaker() == 402
            common._breaker_path().unlink()  # only the in-process copy is left
            real = time.monotonic()
            with patch.object(common.time, "monotonic", return_value=real + 15):
                assert common._check_breaker() is None

    def test_success_clears_breaker(self) -> None:
        """A 2xx response clears the breaker file."""
        # Manually trip the breaker
        common._trip_breaker(402)
        assert common._breaker_path().exists()

        resp = {"answers": {"q": {"noul": 0.5}}}
        fake_urlopen, _ = _fake_urlopen_factory(resp)

        # Clear in-process flag but leave file so the function clears it
        common._jev_down = None

        with (
            patch.dict(os.environ, {"JEV_CACHE_TTL_S": "0", "JEV_BREAKER_TTL_S": "0"}),
            patch.object(common, "_open_url", side_effect=fake_urlopen),
        ):
            data, _ = common.call_jev({"state": {}, "questions": {"q": {}}}, "fk", timeout=5.0)

        assert data["answers"]["q"]["noul"] == 0.5
        # Breaker file should be cleared
        assert not common._breaker_path().exists()

    def test_breaker_ttl_zero_disables(self) -> None:
        """JEV_BREAKER_TTL_S=0 disables the breaker."""
        fake_urlopen, call_count = _fake_urlopen_factory(status_code=402)

        with (
            patch.dict(os.environ, {"JEV_CACHE_TTL_S": "0", "JEV_BREAKER_TTL_S": "0"}),
            patch.object(common, "_open_url", side_effect=fake_urlopen),
        ):
            with pytest.raises(RuntimeError, match="HTTP 402"):
                common.call_jev({"state": {}, "questions": {}}, "fk", timeout=5.0)
            # With breaker disabled, the second call still hits the network
            with pytest.raises(RuntimeError, match="HTTP 402"):
                common.call_jev({"state": {}, "questions": {}}, "fk", timeout=5.0)

        assert call_count["n"] == 2  # both hit the network


class TestLearningDbAnswerPersistence:
    """Task 1b/c: stored answers and read helpers."""

    def setup_method(self) -> None:
        self._tmpdir = tempfile.mkdtemp()
        os.environ["CLAUDE_LEARNING_DIR"] = self._tmpdir
        # Reset init state for fresh db
        import importlib

        sys.path.insert(0, str(Path(__file__).resolve().parents[1].parent / "hooks" / "lib"))
        import learning_db_v2 as db

        self._db = db
        db._initialized = False

    def teardown_method(self) -> None:
        os.environ.pop("CLAUDE_LEARNING_DIR", None)
        self._db._initialized = False

    def test_record_and_retrieve_answers(self) -> None:
        db = self._db
        db.record_jev_call(
            script="test-script.py",
            ok=True,
            payload_hash="abcdef0123456789",
            answers_json='{"q1":{"noul":0.8}}',
        )

        results = db.jev_answers_for("abcdef0123456789")
        assert len(results) == 1
        assert results[0]["answers"] == {"q1": {"noul": 0.8}}
        assert results[0]["ok"] is True

    def test_jev_calls_with_answers_filter(self) -> None:
        db = self._db
        db.record_jev_call(
            script="a.py",
            ok=True,
            payload_hash="hash1",
            answers_json='{"q":{"noul":0.5}}',
        )
        db.record_jev_call(
            script="b.py",
            ok=True,
            payload_hash="hash2",
            answers_json='{"q":{"noul":0.9}}',
        )
        db.record_jev_call(
            script="a.py",
            ok=False,
            error="timeout",
        )

        all_rows = db.jev_calls_with_answers()
        assert len(all_rows) == 2

        a_rows = db.jev_calls_with_answers(script="a.py")
        assert len(a_rows) == 1
        assert a_rows[0]["script"] == "a.py"

    def test_cached_column_persisted(self) -> None:
        db = self._db
        db.record_jev_call(
            script="test.py",
            ok=True,
            payload_hash="h1",
            cached=True,
        )
        db.record_jev_call(
            script="test.py",
            ok=True,
            payload_hash="h2",
            cached=False,
        )

        rows = db.jev_calls_with_answers(script="test.py")
        # Neither has answers_json, so they don't appear in jev_calls_with_answers
        assert len(rows) == 0

        # Check raw
        db.init_db()
        with db.get_connection() as conn:
            r = conn.execute("SELECT cached FROM jev_calls WHERE payload_hash = 'h1'").fetchone()
            assert r["cached"] == 1

    def test_oversized_answers_stored_as_null(self) -> None:
        db = self._db
        big = json.dumps({"k": "x" * 70000})
        db.record_jev_call(
            script="test.py",
            ok=True,
            payload_hash="big1",
            answers_json=big,
        )
        results = db.jev_answers_for("big1")
        assert len(results) == 0  # null answers_json filtered out


# ---------------------------------------------------------------------------
# Task 4: _count_call reads JEV_SESSION_ID and JEV_AGENT_ID
# ---------------------------------------------------------------------------


class TestCountCallSessionId:
    """Verify _count_call reads JEV_SESSION_ID, CLAUDE_SESSION_ID, and JEV_AGENT_ID."""

    @patch.dict("os.environ", {"JEV_SESSION_ID": "jev-sess-1"}, clear=False)
    @patch.object(common, "_record_jev_call")
    def test_jev_session_id_preferred(self, mock_record):
        """JEV_SESSION_ID takes priority over CLAUDE_SESSION_ID."""
        mock_record.return_value = True
        common._count_call(
            ok=True,
            latency_ms=10.0,
            data=None,
            n_questions=1,
            n_redacted=0,
            error=None,
        )
        mock_record.assert_called_once()
        assert mock_record.call_args.kwargs["session_id"] == "jev-sess-1"

    @patch.dict("os.environ", {"CLAUDE_SESSION_ID": "claude-sess-2"}, clear=False)
    @patch.object(common, "_record_jev_call")
    def test_claude_session_id_fallback(self, mock_record):
        """CLAUDE_SESSION_ID is used when JEV_SESSION_ID is absent."""
        # Ensure JEV_SESSION_ID is not set
        import os

        os.environ.pop("JEV_SESSION_ID", None)
        mock_record.return_value = True
        common._count_call(
            ok=True,
            latency_ms=10.0,
            data=None,
            n_questions=1,
            n_redacted=0,
            error=None,
        )
        mock_record.assert_called_once()
        assert mock_record.call_args.kwargs["session_id"] == "claude-sess-2"

    @patch.dict("os.environ", {"JEV_SESSION_ID": "sess-3", "JEV_AGENT_ID": "py-eng"}, clear=False)
    @patch.object(common, "_record_jev_call")
    def test_agent_id_appended(self, mock_record):
        """JEV_AGENT_ID is appended as <session>:<agent>."""
        mock_record.return_value = True
        common._count_call(
            ok=True,
            latency_ms=10.0,
            data=None,
            n_questions=1,
            n_redacted=0,
            error=None,
        )
        mock_record.assert_called_once()
        assert mock_record.call_args.kwargs["session_id"] == "sess-3:py-eng"

    @patch.dict("os.environ", {}, clear=False)
    @patch.object(common, "_record_jev_call")
    def test_no_env_vars_gives_the_run_id(self, mock_record):
        """No session env vars -> session_id is this process's run id, so a run can be totalled."""
        import os

        os.environ.pop("JEV_SESSION_ID", None)
        os.environ.pop("CLAUDE_SESSION_ID", None)
        os.environ.pop("JEV_AGENT_ID", None)
        mock_record.return_value = True
        common._count_call(
            ok=True,
            latency_ms=10.0,
            data=None,
            n_questions=1,
            n_redacted=0,
            error=None,
        )
        mock_record.assert_called_once()
        assert mock_record.call_args.kwargs["session_id"] == common.RUN_ID
        assert common.RUN_ID.startswith("run-")

    @patch.dict("os.environ", {"JEV_AGENT_ID": "py-eng"}, clear=False)
    @patch.object(common, "_record_jev_call")
    def test_agent_id_without_session_tags_the_run_id(self, mock_record):
        """JEV_AGENT_ID without a session id is appended to the run id, never a bare ':py-eng'."""
        import os

        os.environ.pop("JEV_SESSION_ID", None)
        os.environ.pop("CLAUDE_SESSION_ID", None)
        mock_record.return_value = True
        common._count_call(
            ok=True,
            latency_ms=10.0,
            data=None,
            n_questions=1,
            n_redacted=0,
            error=None,
        )
        mock_record.assert_called_once()
        assert mock_record.call_args.kwargs["session_id"] == f"{common.RUN_ID}:py-eng"


class TestRunBudget:
    """Every request that reaches the network counts toward one run, on any caller's path."""

    @pytest.fixture(autouse=True)
    def _fresh_run(self, monkeypatch):
        monkeypatch.setattr(common, "_run_tokens", 0)
        monkeypatch.setattr(common, "_run_warned", False)
        monkeypatch.delenv("JEV_MAX_RUN_TOKENS", raising=False)
        monkeypatch.setenv("JEV_CACHE_TTL_S", "0")

    def _payload(self, size: int, tag: str = "") -> dict:
        return {"model": "m", "state": {"t": tag + "x" * size}, "questions": {"q": {"type": "noul"}}}

    def test_direct_caller_over_the_request_limit_is_warned(self, monkeypatch, capsys) -> None:
        monkeypatch.setattr(common, "_open_url", lambda _request, **_kw: _ok_response({"q": {"noul": 0.5}}))
        common.validated_call_jev(self._payload(4 * (common.jev_limits.MAX_REQUEST_TOKENS + 50)), "k", 5)
        err = capsys.readouterr().err
        assert f"[jev-budget] {common.RUN_ID}: request is ~" in err

    def test_run_total_warns_once_past_the_per_run_budget(self, monkeypatch, capsys) -> None:
        monkeypatch.setattr(common, "_open_url", lambda _request, **_kw: _ok_response({"q": {"noul": 0.5}}))
        per_call = 4 * 4_000  # ~4k tokens each: under the request limit, 14 of them pass 50k
        for i in range(14):
            common.call_jev(self._payload(per_call, tag=str(i)), "k", 5)
        err = capsys.readouterr().err
        assert err.count("per-run budget") == 1
        assert common._run_tokens > common.jev_limits.CASCADE_TOKENS_PER_RUN

    def test_opt_in_hard_cap_refuses_before_sending(self, monkeypatch) -> None:
        monkeypatch.setenv("JEV_MAX_RUN_TOKENS", "100")
        sent = {"n": 0}

        def fake(request, timeout=None):
            sent["n"] += 1
            return _ok_response({"q": {"noul": 0.5}})

        monkeypatch.setattr(common, "_open_url", fake)
        with pytest.raises(common.RunBudgetExceeded, match="JEV_MAX_RUN_TOKENS=100"):
            common.call_jev(self._payload(4_000, tag="cap"), "k", 5)
        assert sent["n"] == 0
        assert common._inflight == {}  # the refused call released its in-flight slot


# ---------------------------------------------------------------------------
# Rate-limit retry and body-free errors
# ---------------------------------------------------------------------------


def _http_error(code: int, body: bytes = b"{}", headers: dict | None = None):
    import io
    from email.message import Message

    hdrs = Message()
    for k, v in (headers or {}).items():
        hdrs[k] = v
    return common.urllib.error.HTTPError(url="http://test", code=code, msg="err", hdrs=hdrs, fp=io.BytesIO(body))


def _ok_response(answers: dict):
    resp = MagicMock()
    resp.read.return_value = json.dumps({"answers": answers}).encode()
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    return resp


class TestRetry:
    @pytest.fixture(autouse=True)
    def _pin_jitter(self, monkeypatch):
        monkeypatch.setattr(common, "_jitter", lambda: 1.0)

    def test_jitter_spreads_parallel_retries(self, monkeypatch):
        monkeypatch.setattr(common, "_jitter", lambda: 0.0)
        assert common._retry_delay(_http_error(429), 1) == pytest.approx(0.5)  # half of the 1.0 s step

    def _payload(self, tag: str) -> dict:
        return {"model": "m", "state": {"t": tag}, "questions": {"q": {"type": "noul", "instructions": "x"}}}

    def test_retries_429_then_succeeds(self, monkeypatch):
        sleeps: list[float] = []
        monkeypatch.setattr(common.time, "sleep", sleeps.append)
        monkeypatch.setenv("JEV_RETRY_MAX", "2")
        seq = [_http_error(429), _http_error(529), _ok_response({"q": {"noul": 0.9}})]

        def fake(request, timeout=None):
            item = seq.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        monkeypatch.setattr(common, "_open_url", fake)
        data, _ = common.call_jev(self._payload("retry-ok"), "k", 5)
        assert data["answers"]["q"]["noul"] == 0.9
        # Filter out daemon-thread sleeps (cleanup thread sleeps 10s)
        retry_sleeps = [s for s in sleeps if s < 10]
        assert retry_sleeps == [0.5, 1.0]

    def test_honors_retry_after_up_to_the_cap(self, monkeypatch):
        sleeps: list[float] = []
        monkeypatch.setattr(common.time, "sleep", sleeps.append)
        monkeypatch.setenv("JEV_RETRY_MAX", "2")
        seq = [_http_error(429, headers={"Retry-After": "3"}), _http_error(429, headers={"Retry-After": "600"})]
        seq.append(_ok_response({"q": {"noul": 0.1}}))

        def fake(request, timeout=None):
            item = seq.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        monkeypatch.setattr(common, "_open_url", fake)
        common.call_jev(self._payload("retry-after"), "k", 20)
        # Filter out daemon-thread sleeps (cleanup thread sleeps 10s)
        retry_sleeps = [s for s in sleeps if s < 10]
        assert retry_sleeps == [3.0, common._RETRY_MAX_SLEEP_S]

    def test_retry_after_ms_wins_over_retry_after(self):
        assert common._retry_after_seconds({"retry-after-ms": "1500", "Retry-After": "9"}) == pytest.approx(1.5)
        assert common._retry_after_seconds({"Retry-After": "4"}) == 4.0

    @pytest.mark.parametrize("headers", [None, {}, {"retry-after-ms": "soon"}, {"Retry-After": "-2"}])
    def test_retry_after_ignores_missing_or_bad_values(self, headers):
        assert common._retry_after_seconds(headers) is None

    def test_bad_retry_after_ms_falls_back_to_retry_after(self):
        assert common._retry_after_seconds({"retry-after-ms": "x", "Retry-After": "2"}) == 2.0

    def test_retry_delay_honors_retry_after_ms_as_a_floor(self):
        delay = common._retry_delay(_http_error(429, headers={"retry-after-ms": "3000"}), 0)
        assert delay == pytest.approx(3.0)

    def test_gives_up_after_the_retry_limit(self, monkeypatch):
        sleeps: list[float] = []
        monkeypatch.setattr(common.time, "sleep", sleeps.append)
        monkeypatch.setenv("JEV_RETRY_MAX", "2")
        calls = {"n": 0}

        def fake(request, timeout=None):
            calls["n"] += 1
            raise _http_error(429)

        monkeypatch.setattr(common, "_open_url", fake)
        with pytest.raises(RuntimeError, match="HTTP 429"):
            common.call_jev(self._payload("retry-limit"), "k", 5)
        assert calls["n"] == 3 and len(sleeps) == 2

    @pytest.mark.parametrize("code", [400, 401, 402, 422, 500])
    def test_other_statuses_are_not_retried(self, monkeypatch, code):
        sleeps: list[float] = []
        monkeypatch.setattr(common.time, "sleep", sleeps.append)
        calls = {"n": 0}

        def fake(request, timeout=None):
            calls["n"] += 1
            raise _http_error(code)

        monkeypatch.setattr(common, "_open_url", fake)
        with pytest.raises(RuntimeError):
            common.call_jev(self._payload(f"no-retry-{code}"), "k", 5)
        assert calls["n"] == 1 and sleeps == []


class TestErrorTextCarriesNoBody:
    def _payload(self, tag: str) -> dict:
        return {"model": "m", "state": {"t": tag}, "questions": {"q": {"type": "noul", "instructions": "x"}}}

    def test_422_names_the_field_and_omits_the_echoed_input(self, monkeypatch):
        body = json.dumps(
            {
                "detail": [
                    {
                        "type": "missing",
                        "loc": ["body", "questions", "q", "score", "criteria"],
                        "msg": "Field required",
                        "input": {"instructions": "PRIVATE QUESTION TEXT"},
                    }
                ]
            }
        ).encode()

        def fake(request, timeout=None):
            raise _http_error(422, body)

        monkeypatch.setattr(common, "_open_url", fake)
        with pytest.raises(RuntimeError) as err:
            common.call_jev(self._payload("err-422"), "k", 5)
        text = str(err.value)
        assert "body.questions.q.score.criteria" in text
        assert "PRIVATE QUESTION TEXT" not in text

    def test_402_reports_the_error_type_only(self, monkeypatch):
        body = json.dumps({"error": {"type": "billing_error", "message": "account 12345 has no credits"}}).encode()

        def fake(request, timeout=None):
            raise _http_error(402, body)

        monkeypatch.setattr(common, "_open_url", fake)
        with pytest.raises(RuntimeError) as err:
            common.call_jev(self._payload("err-402"), "k", 5)
        assert str(err.value) == "HTTP 402 (billing_error)"


# ---------------------------------------------------------------------------
# Pinned endpoint: a redirect must never carry the key to another host
# ---------------------------------------------------------------------------


class TestRedirectRefused:
    def test_redirect_is_not_followed_and_key_is_not_resent(self, monkeypatch) -> None:
        import http.server
        import threading

        seen: list[str | None] = []

        class Target(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                seen.append(self.headers.get("Authorization"))
                body = b'{"answers": {"q": {"noul": 0.9}}}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: object) -> None:
                pass

        target = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Target)

        class Redirector(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{target.server_port}/v1/systemone")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args: object) -> None:
                pass

        redirector = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Redirector)
        threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in (target, redirector)]
        for t in threads:
            t.start()
        monkeypatch.setattr(common, "TYPESAFE_URL", f"http://127.0.0.1:{redirector.server_port}/v1/systemone")
        try:
            payload = {
                "model": "m",
                "state": {"t": "redirect"},
                "questions": {"q": {"type": "noul", "instructions": "x"}},
            }
            with pytest.raises(RuntimeError, match="HTTP 302"):
                common.call_jev(payload, "secret-key-123", timeout=5)
        finally:
            for s in (target, redirector):
                s.shutdown()
                s.server_close()
        assert seen == []


class TestValidatedCallFailsClosed:
    @pytest.mark.parametrize(
        "answers",
        [
            {"q": {"noul": float("nan")}},
            {"q": {"noul": 4}},
            {"q": {"noul": True}},
            {"q": {"noul": "0.9"}},
            {"q": "yes"},
            {"q": {"text": "no recognized type"}},
            {"q": {"choice": "a", "probabilities": {"a": 0.2, "b": 0.2}}},
            {"q": {"score": True}},
        ],
    )
    def test_invalid_response_raises_instead_of_returning_data(self, monkeypatch, capsys, answers) -> None:
        monkeypatch.setattr(common, "call_jev", lambda *_a, **_k: ({"answers": answers}, 1.0))
        with pytest.raises(ValueError, match="invalid Jev response"):
            common.validated_call_jev({"state": {}, "questions": {}}, "k", 5)
        assert "[jev-validate]" in capsys.readouterr().err

    def test_valid_response_passes_through(self, monkeypatch) -> None:
        data = {"answers": {"q": {"noul": 0.4}, "c": {"choice": "a", "probabilities": {"a": 1.0}}}}
        monkeypatch.setattr(common, "call_jev", lambda *_a, **_k: (data, 2.0))
        assert common.validated_call_jev({}, "k", 5) == (data, 2.0)


def _raw_response(body: bytes):
    resp = MagicMock()
    resp.read.return_value = body
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    return resp


class TestCallJevReleasesAndValidates:
    """A bad reply must not stall the next caller, poison the cache, or reach only one waiter."""

    def _payload(self, tag: str) -> dict:
        return {"model": "m", "state": {"t": tag}, "questions": {"q": {"type": "noul", "instructions": "x"}}}

    def test_non_json_reply_releases_the_in_flight_slot(self, monkeypatch) -> None:
        replies = [_raw_response(b"<html>gateway error</html>"), _raw_response(b'{"answers": {"q": {"noul": 0.3}}}')]
        monkeypatch.setattr(common, "_open_url", lambda _request, **_kw: replies.pop(0))
        with pytest.raises(ValueError, match="not JSON"):
            common.call_jev(self._payload("non-json"), "k", 5)
        assert common._inflight == {}
        started = time.monotonic()
        data, _ = common.call_jev(self._payload("non-json"), "k", 5)
        assert time.monotonic() - started < 2.0  # no wait on an orphaned in-flight event
        assert data["answers"]["q"]["noul"] == 0.3

    def test_invalid_answers_are_not_cached(self, monkeypatch) -> None:
        monkeypatch.setenv("JEV_CACHE_TTL_S", "120")
        replies = [_ok_response({"q": {"noul": 4}}), _ok_response({"q": {"noul": 0.2}})]
        calls = {"n": 0}

        def fake(request, timeout=None):
            calls["n"] += 1
            return replies.pop(0)

        monkeypatch.setattr(common, "_open_url", fake)
        with pytest.raises(ValueError, match="invalid Jev response"):
            common.validated_call_jev(self._payload("bad-cache"), "k", 5)
        data, _ = common.validated_call_jev(self._payload("bad-cache"), "k", 5)
        assert calls["n"] == 2  # the bad answer was never served from the cache
        assert data["answers"]["q"]["noul"] == 0.2

    def test_every_waiter_gets_the_in_flight_result(self, monkeypatch) -> None:
        monkeypatch.setenv("JEV_CACHE_TTL_S", "0")
        entered = threading.Event()
        release = threading.Event()
        calls = {"n": 0}

        def slow(request, timeout=None):
            calls["n"] += 1
            entered.set()
            release.wait(5)
            return _ok_response({"q": {"noul": 0.6}})

        monkeypatch.setattr(common, "_open_url", slow)
        results: list = []

        def call() -> None:
            results.append(common.call_jev(self._payload("waiters"), "k", 5)[0])

        leader = threading.Thread(target=call)
        leader.start()
        assert entered.wait(5)
        waiters = [threading.Thread(target=call) for _ in range(2)]
        for t in waiters:
            t.start()
        time.sleep(0.3)  # let both waiters block on the leader's event
        release.set()
        for t in [leader, *waiters]:
            t.join(10)
        assert calls["n"] == 1
        assert [r["answers"]["q"]["noul"] for r in results] == [0.6, 0.6, 0.6]
        # Waiters get independent deep copies, not aliased references.
        assert results[0] is not results[1]
        assert results[1] is not results[2]
        results[0]["answers"]["q"]["noul"] = 0.0
        assert results[1]["answers"]["q"]["noul"] == 0.6

    def test_image_ref_lost_in_redaction_raises_even_when_assets_has_key(self, monkeypatch) -> None:
        # Use a sensitive key name whose value is the asset ref so redaction strips it from state,
        # while payload["assets"] still carries the ref as a dict key.
        payload = {
            "model": "m",
            "state": {"note": "token=img_ref_shot_0001"},
            "questions": {"q": {"type": "noul", "instructions": "check image"}},
            "assets": {"img_ref_shot_0001": {"part": "img_0"}},
        }
        with pytest.raises(RuntimeError, match="image reference lost in redaction"):
            common.call_jev(
                payload,
                "k",
                5,
                image_parts={"img_0": (b"\xff\xd8\xff", "image/jpeg")},
            )

    def test_retried_http_error_is_closed_before_sleep(self, monkeypatch) -> None:
        import io
        import urllib.error

        monkeypatch.setenv("JEV_CACHE_TTL_S", "0")
        monkeypatch.setattr(common.time, "sleep", lambda _s: None)
        closed = {"flag": False}

        class _TrackedHTTPError(urllib.error.HTTPError):
            def close(self) -> None:
                closed["flag"] = True
                super().close()

        err = _TrackedHTTPError("https://example.test", 429, "Too Many", {}, io.BytesIO(b"{}"))
        seq: list = [err, _ok_response({"q": {"noul": 0.4}})]

        def fake_open(_req, timeout=None):
            item = seq.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        monkeypatch.setattr(common, "_open_url", fake_open)
        data, _ = common.call_jev(self._payload("retry-close"), "k", 5)
        assert data["answers"]["q"]["noul"] == 0.4
        assert closed["flag"] is True

    def test_atomic_breaker_write_leaves_no_temp_files(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setenv("JEV_STATE_DIR", str(tmp_path))
        common._clear_breaker()
        common._trip_breaker(402)
        assert common._check_breaker() == 402
        assert list(tmp_path.glob("*.tmp")) == []
        common._clear_breaker()


class TestValidationHardening:
    @pytest.mark.parametrize(
        "answers",
        [
            {"q": {"score": float("nan")}},
            {"q": {"score": float("inf")}},
            {"q": {"score": float("-inf")}},
            {"q": {"noul": float("inf")}},
            {"q": {"noul": float("-inf")}},
            {"q": {"noul": 0.5, "confidence": float("nan")}},
            {"q": {"noul": 0.5, "confidence": float("inf")}},
            {"q": {"choice": "a", "probabilities": {"a": True, "b": False}}},
            {"q": {"choice": "a", "probabilities": {"a": float("nan"), "b": 1.0}}},
            {"q": {"choice": "a", "probabilities": {"a": float("inf"), "b": 0.0}}},
        ],
    )
    def test_rejects_non_finite_and_bool_probabilities(self, answers: dict) -> None:
        is_valid, errors = common.validate_jev_response({"answers": answers})
        assert is_valid is False
        assert errors

    @pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
    def test_score_helpers_return_none_on_non_finite(self, bad: float) -> None:
        assert common._score_mean({"score": bad}) is None
        assert common.score_level({"score": bad}, 5) is None
        assert common.score_normalized({"score": bad}, 5) is None


class TestRetryDeadline:
    def _payload(self, tag: str) -> dict:
        return {"model": "m", "state": {"t": tag}, "questions": {"q": {"type": "noul", "instructions": "x"}}}

    def test_enforces_overall_deadline_across_retries(self, monkeypatch) -> None:
        """Each attempt gets remaining deadline; a retry whose sleep would pass deadline raises immediately."""
        monkeypatch.setenv("JEV_CACHE_TTL_S", "0")
        monkeypatch.setenv("JEV_RETRY_MAX", "3")
        monkeypatch.setattr(common, "_jitter", lambda: 1.0)

        now = {"t": 100.0}
        sleeps: list[float] = []
        timeouts: list[float] = []
        logged: list[dict] = []

        def fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)
            now["t"] += seconds

        def fake_open(_req, timeout=None):
            timeouts.append(timeout)
            now["t"] += 0.3  # simulate 300ms network round-trip before 429
            raise _http_error(429)

        monkeypatch.setattr(common.time, "monotonic", lambda: now["t"])
        monkeypatch.setattr(common.time, "sleep", fake_sleep)
        monkeypatch.setattr(common, "_open_url", fake_open)
        monkeypatch.setattr(common, "_count_call", lambda **kw: logged.append(kw))

        # Overall timeout = 1.5s (deadline = 101.5):
        # Attempt 0: starts at 100.0 (remaining=1.5), ends at 100.3, delay=0.5 -> 100.8 < 101.5 -> sleeps 0.5 -> t=100.8
        # Attempt 1: starts at 100.8 (remaining=0.7), ends at 101.1, delay=1.0 -> 102.1 >= 101.5 -> raises immediately!
        with pytest.raises(RuntimeError, match="HTTP 429"):
            common.call_jev(self._payload("deadline-enforced"), "k", timeout=1.5)

        assert len(timeouts) == 2
        assert timeouts[0] == pytest.approx(1.5)
        assert timeouts[1] == pytest.approx(0.7)
        assert sleeps == [0.5]
        assert [row["error"] for row in logged] == ["HTTP 429 (retrying)", "HTTP 429"]

    def test_retry_after_past_deadline_raises_without_sleeping(self, monkeypatch) -> None:
        monkeypatch.setenv("JEV_CACHE_TTL_S", "0")
        monkeypatch.setenv("JEV_RETRY_MAX", "2")
        monkeypatch.setattr(common, "_jitter", lambda: 1.0)

        now = {"t": 50.0}
        sleeps: list[float] = []
        calls = {"n": 0}

        def fake_open(_req, timeout=None):
            calls["n"] += 1
            raise _http_error(429, headers={"Retry-After": "6"})

        monkeypatch.setattr(common.time, "monotonic", lambda: now["t"])
        monkeypatch.setattr(common.time, "sleep", sleeps.append)
        monkeypatch.setattr(common, "_open_url", fake_open)

        with pytest.raises(RuntimeError, match="HTTP 429"):
            common.call_jev(self._payload("retry-after-deadline"), "k", timeout=5.0)

        assert calls["n"] == 1
        assert sleeps == []


class TestLazyNetworkStack:
    """The prompt hook imports these modules on every prompt; the HTTP stack loads on first request."""

    def test_import_model_routing_skips_urllib_request(self) -> None:
        import subprocess

        code = (
            f"import sys; sys.path.insert(0, {str(_SCRIPTS_DIR)!r}); import jev_model_routing; "
            "print('urllib.request' in sys.modules)"
        )
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=True)
        assert result.stdout.strip() == "False"

    def test_no_redirect_handler_refuses(self) -> None:
        handler = common._no_redirect_class()()
        assert handler.redirect_request(None, None, 302, "Found", {}, "https://other.example/") is None

    def test_opener_uses_no_redirect_handler_and_is_cached(self) -> None:
        opener = common._opener()
        assert opener is common._opener()
        assert any(isinstance(h, common._no_redirect_class()) for h in opener.handlers)

    def test_opener_turns_redirect_into_http_error(self) -> None:
        import email.message
        import io
        import urllib.request

        request = urllib.request.Request(common.TYPESAFE_URL, headers={"Authorization": "Bearer test"})
        headers = email.message.Message()
        headers["Location"] = "https://other.example/steal"
        with pytest.raises(common.urllib.error.HTTPError) as exc:
            common._opener().error("http", request, io.BytesIO(b""), 302, "Found", headers)
        assert exc.value.code == 302
