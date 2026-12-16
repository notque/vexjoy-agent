"""Tests for the provider-generic decisions layer (decisions.py, decisions_gemini.py)."""

from __future__ import annotations

import io
import json
import sys
import threading
import time
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import decisions
import decisions_gemini as dg
import decisions_media as dm
import jev_images
import jev_router_common
import jev_transport


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for key in (
        "DECISIONS_PROVIDER",
        "DECISIONS_GEMINI_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "AI_GATEWAY_API_KEY",
        "TYPESAFE_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("JEV_TRANSPORT", raising=False)
    monkeypatch.delenv("JEV_MAX_RUN_TOKENS", raising=False)
    monkeypatch.setattr(jev_router_common, "_count_call", lambda **_: None)


GEMINI_REPLY = {
    "answers": {
        "damaged": {"type": "noul", "noul": 0.97, "confidence": 0.97},
        "mood": {
            "type": "choice",
            "choice": "angry",
            "probabilities": {"angry": 0.8, "neutral": 0.15, "happy": 0.05},
            "confidence": 0.8,
        },
        "severity": {
            "type": "score",
            "score": 2.6,
            "legend": {"1": "none", "2": "minor", "3": "total"},
            "probabilities": {"1": 0.0, "2": 0.4, "3": 0.6},
            "confidence": 0.6,
        },
    },
    "usage": {"total_input_tokens": 120, "total_output_tokens": 0, "total_tokens": 120},
}

QUESTIONS = {
    "damaged": {
        "type": "noul",
        "report_when": "false",
        "instructions": {"question": "Did the item arrive damaged?", "inspect": "note"},
        "criteria": {
            "true": {"what": "Broken or harmed", "examples": ["cracked", "snapped"]},
            "false": {"what": "Intact"},
        },
    },
    "mood": {
        "type": "choice",
        "report_choices": ["angry"],
        "instructions": "Customer mood?",
        "criteria": {"angry": {"what": "upset"}, "neutral": "", "happy": ""},
    },
    "severity": {
        "type": "score",
        "instructions": {"question": "How severe?", "compare": ["note", "photo_caption"]},
        "criteria": [{"summary": "None", "signals": ["intact"]}, "minor", {"summary": "Total"}],
    },
}


# --- translation -------------------------------------------------------------


def test_translate_flattens_jev_shapes_and_drops_local_fields():
    body, wire_to_key = dg.build_request({"note": "mug arrived in pieces"}, QUESTIONS)
    assert body["model"] == "gemini-decision-2"
    assert json.loads(body["input"]) == {"note": "mug arrived in pieces"}
    damaged = body["questions"]["damaged"]
    assert damaged == {
        "type": "noul",
        "instructions": "Did the item arrive damaged?\nLook at these input fields: note",
        "criteria": {"true_description": "Broken or harmed. Examples: cracked; snapped", "false_description": "Intact"},
    }
    assert body["questions"]["mood"]["criteria"] == {"angry": "upset", "neutral": "", "happy": ""}
    assert "report_choices" not in body["questions"]["mood"]
    sev = body["questions"]["severity"]
    assert sev["criteria"] == ["None. Signals: intact", "minor", "Total"]
    assert "Compare these input fields side by side: note, photo_caption" in sev["instructions"]
    assert wire_to_key == {"damaged": "damaged", "mood": "mood", "severity": "severity"}


def test_string_state_passes_through():
    body, _ = dg.build_request("plain text", {"q": {"type": "noul", "instructions": "x?"}})
    assert body["input"] == "plain text"
    assert "criteria" not in body["questions"]["q"]


def test_invalid_and_duplicate_keys_are_renamed_and_mapped_back():
    qs = {"a.b": {"type": "noul", "instructions": "x"}, "a_b": {"type": "noul", "instructions": "y"}}
    body, wire_to_key = dg.build_request("s", qs)
    assert set(wire_to_key.values()) == {"a.b", "a_b"}
    assert len(body["questions"]) == 2
    for wire in body["questions"]:
        assert dg._KEY_OK.match(wire)


@pytest.mark.parametrize(
    "question",
    [
        {"type": "box", "instructions": "where?"},
        {"type": "choice", "instructions": "x"},
        {"type": "score", "instructions": "x", "criteria": {"a": "b"}},
    ],
)
def test_unsupported_questions_are_refused(question):
    with pytest.raises(dg.GeminiDecisionsError) as err:
        dg.build_request("s", {"q": question})
    assert err.value.source == dg.UNSUPPORTED


def test_too_many_questions_refused():
    qs = {f"q{i}": {"type": "noul", "instructions": "x"} for i in range(dg.MAX_QUESTIONS + 1)}
    with pytest.raises(dg.GeminiDecisionsError) as err:
        dg.build_request("s", qs)
    assert err.value.source == dg.REQUEST_TOO_LARGE


# --- normalization -----------------------------------------------------------


def test_normalize_drops_noul_confidence_and_rebases_score():
    # The 1-based legend is a hypothetical: the live base is unverified.
    keys = {"damaged": "damaged", "mood": "mood", "severity": "severity"}
    out = dg.normalize_response(GEMINI_REPLY, keys, {"severity": 3})
    assert out["answers"]["damaged"] == {"type": "noul", "noul": 0.97}
    assert out["answers"]["mood"]["confidence"] == 0.8
    sev = out["answers"]["severity"]
    assert sev["score"] == pytest.approx(1.6)
    assert sev["probabilities"] == {"0": 0.0, "1": 0.4, "2": 0.6}
    assert sev["legend"]["0"] == "none"
    assert jev_router_common.score_level(sev, 3) == 2
    assert out["usage"] == {"input_tokens": 120, "output_tokens": 0}


def test_normalize_keeps_zero_based_score():
    reply = {"answers": {"s": {"type": "score", "score": 1.0, "probabilities": {"0": 0.0, "1": 1.0}}}}
    assert dg.normalize_response(reply, {"s": "s"})["answers"]["s"]["score"] == 1.0


def test_normalize_maps_wire_keys_back_and_flags_missing():
    reply = {"answers": {"a_b": {"type": "noul", "noul": 0.2}}}
    assert "a.b" in dg.normalize_response(reply, {"a_b": "a.b"})["answers"]
    with pytest.raises(dg.GeminiDecisionsError) as err:
        dg.normalize_response(reply, {"a_b": "a.b", "c": "c"})
    assert err.value.source == dg.INVALID_RESPONSE


def test_normalize_rejects_bad_values():
    with pytest.raises(dg.GeminiDecisionsError):
        dg.normalize_response({"answers": {"q": {"type": "noul", "noul": 3}}}, {"q": "q"})


# --- transport ---------------------------------------------------------------


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Opener:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return _Resp(json.dumps(outcome).encode())


def _http_error(code, message="nope"):
    body = json.dumps({"error": {"code": code, "message": message, "status": "X"}}).encode()
    return urllib.error.HTTPError("u", code, "m", {}, io.BytesIO(body))


def _install_opener(monkeypatch, outcomes):
    opener = _Opener(outcomes)
    monkeypatch.setattr(dg.urllib.request, "build_opener", lambda *_a: opener)
    monkeypatch.setattr(dg.time, "sleep", lambda _s: None)
    return opener


def test_evaluate_end_to_end_with_mocked_http(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    opener = _install_opener(monkeypatch, [GEMINI_REPLY])
    out = dg.evaluate({"note": "mug arrived in pieces"}, QUESTIONS, timeout=5)
    req = opener.requests[0]
    assert req.full_url == "https://generativelanguage.googleapis.com/v1beta/decisions"
    assert req.get_header("X-goog-api-key") == "test-key-not-real"
    sent = json.loads(req.data)
    assert set(sent) == {"model", "input", "questions"}
    assert out["_meta"]["provider"] == "gemini"
    assert out["_meta"]["is_jev"] is False
    assert out["_meta"]["confidence_semantics"] == dg.CONFIDENCE_SEMANTICS


def test_evaluate_decision_2_unclipped_noul_and_v1_confidence_semantics(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    reply_v2 = {
        "model": "gemini-decision-2",
        "answers": {
            "hi": {"type": "noul", "noul": 0.9952},
            "lo": {"type": "noul", "noul": 0.0038},
            "s": {
                "type": "score",
                "score": 1.92,
                "probabilities": {"0": 0.0056, "1": 0.0646, "2": 0.9298},
                "legend": {"0": "bad", "1": "ok", "2": "good"},
                "confidence": 0.8591,
            },
        },
    }
    qs = {
        "hi": {"type": "noul", "instructions": "yes?"},
        "lo": {"type": "noul", "instructions": "no?"},
        "s": {"type": "score", "instructions": "rate", "criteria": ["bad", "ok", "good"]},
    }
    _install_opener(monkeypatch, [reply_v2])
    out = dg.evaluate("s", qs, timeout=5)
    assert out["answers"]["hi"]["noul"] == 0.9952
    assert out["answers"]["lo"]["noul"] == 0.0038
    assert out["answers"]["s"]["confidence"] == 0.8591
    assert out["_meta"]["confidence_semantics"] == dg.CONFIDENCE_SEMANTICS

    monkeypatch.setenv("DECISIONS_GEMINI_MODEL", "gemini-decision-1")
    _install_opener(monkeypatch, [{"model": "gemini-decision-1", "answers": {"hi": {"type": "noul", "noul": 0.9}}}])
    out_v1 = dg.evaluate("s", {"hi": {"type": "noul", "instructions": "yes?"}}, timeout=5)
    assert out_v1["_meta"]["confidence_semantics"] == dg.CONFIDENCE_SEMANTICS_V1


def test_evaluate_redacts_before_send(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    opener = _install_opener(monkeypatch, [{"answers": {"q": {"type": "noul", "noul": 0.5}}}])
    fake_ghp = "ghp_" + "x" * 36
    dg.evaluate({"note": f"token {fake_ghp}"}, {"q": {"type": "noul", "instructions": "x?"}}, timeout=5)
    assert fake_ghp not in opener.requests[0].data.decode()


def test_evaluate_retries_429_then_succeeds(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    opener = _install_opener(monkeypatch, [_http_error(429), {"answers": {"q": {"type": "noul", "noul": 0.4}}}])
    out = dg.evaluate("s", {"q": {"type": "noul", "instructions": "x?"}}, timeout=5)
    assert out["answers"]["q"]["noul"] == 0.4
    assert len(opener.requests) == 2


def test_evaluate_403_fails_fast_without_key_in_message(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "secret-key-value")
    opener = _install_opener(monkeypatch, [_http_error(403, "Permission denied on the service.")])
    with pytest.raises(dg.GeminiDecisionsError) as err:
        dg.evaluate("s", {"q": {"type": "noul", "instructions": "x?"}}, timeout=5)
    assert err.value.status == 403
    assert "secret-key-value" not in str(err.value)
    assert len(opener.requests) == 1


def test_evaluate_refuses_box_and_missing_key(monkeypatch):
    with pytest.raises(dg.GeminiDecisionsError) as err:
        dg.evaluate("s", {"q": {"type": "noul", "instructions": "x?"}}, timeout=5)
    assert err.value.source == dg.UNAVAILABLE
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    with pytest.raises(dg.GeminiDecisionsError) as err:
        dg.evaluate("s", {"b": {"type": "box", "instructions": "where?"}}, timeout=5)
    assert err.value.source == dg.IMAGES_UNSUPPORTED


def test_jev_images_become_labelled_image_blocks(monkeypatch, tmp_path):
    from PIL import Image

    path = tmp_path / "shot.png"
    Image.new("RGB", (400, 300), "red").save(path)
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    opener = _install_opener(monkeypatch, [{"answers": {"q": {"type": "noul", "noul": 0.7}}}])
    shot = jev_images.JevImage(path)
    out = dg.evaluate(
        {"screen": shot, "note": "title screen"},
        {"q": {"type": "noul", "instructions": "Is {img:shot} readable?"}},
        timeout=5,
        images={"shot": shot},
    )
    body = json.loads(opener.requests[0].data)
    text, label, image = body["input"][0], body["input"][1], body["input"][2]
    assert '"screen": "image_1"' in text["text"]
    assert label["text"] == "\n\n[image_1] (image):\n"
    assert image["type"] == "image" and image["mime_type"].startswith("image/") and image["data"]
    assert body["questions"]["q"]["instructions"] == "Is image_1 readable?"
    assert len(body["input"]) == 3
    assert out["answers"]["q"]["noul"] == 0.7


def test_evaluate_respects_run_budget(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("JEV_MAX_RUN_TOKENS", "1")
    opener = _install_opener(monkeypatch, [])
    with pytest.raises(jev_router_common.RunBudgetExceeded):
        dg.evaluate("s" * 400, {"q": {"type": "noul", "instructions": "x?"}}, timeout=5)
    assert opener.requests == []


# --- provider selection ------------------------------------------------------


def test_auto_prefers_gemini_then_jev(monkeypatch):
    assert decisions.select_provider()[0] is None
    monkeypatch.setenv("TYPESAFE_API_KEY", "t")
    assert decisions.select_provider()[0] == "jev"
    monkeypatch.setenv("DECISIONS_GEMINI_API_KEY", "k")
    assert decisions.select_provider()[0] == "gemini"
    assert decisions.select_provider("jev")[0] == "jev"
    monkeypatch.setenv("DECISIONS_PROVIDER", "jev")
    assert decisions.select_provider()[0] == "jev"


def test_auto_sends_box_questions_to_jev(monkeypatch):
    monkeypatch.setenv("DECISIONS_GEMINI_API_KEY", "k")
    box = {"b": {"type": "box", "instructions": "where?"}}
    assert decisions.select_provider(None, box)[0] is None
    monkeypatch.setenv("TYPESAFE_API_KEY", "t")
    chosen, reason = decisions.select_provider(None, box)
    assert chosen == "jev" and "Box" in reason


def test_jev_transport_available_follows_provider(monkeypatch):
    assert jev_transport.available()[0] is False
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    assert jev_transport.available()[0] is True
    monkeypatch.setenv("DECISIONS_PROVIDER", "jev")
    assert jev_transport.available()[0] is False


def test_explicit_provider_without_key_fails_closed(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "t")
    monkeypatch.setenv("DECISIONS_PROVIDER", "gemini")
    chosen, reason = decisions.select_provider()
    assert chosen is None and "gemini" in reason
    with pytest.raises(decisions.DecisionsError) as err:
        decisions.evaluate("s", {"q": {"type": "noul", "instructions": "x?"}}, timeout=5)
    assert err.value.source == "unavailable"


def test_invalid_provider_name():
    assert decisions.select_provider("openai")[0] is None


def test_decisions_routes_to_gemini_and_wraps_errors(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    _install_opener(monkeypatch, [{"answers": {"q": {"type": "noul", "noul": 0.9}}}, _http_error(400)])
    out = decisions.evaluate_packed("s", {"q": {"type": "noul", "instructions": "x?"}}, timeout=5, provider="gemini")
    assert out["_meta"]["provider"] == "gemini"
    with pytest.raises(decisions.DecisionsError) as err:
        decisions.evaluate("s2", {"q": {"type": "noul", "instructions": "x?"}}, timeout=5, provider="gemini")
    assert err.value.provider == "gemini" and err.value.source == dg.HTTP_ERROR


def test_decisions_jev_path_tags_provider(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "t")
    seen = {}

    def fake(state, questions, *, timeout, limit, images=None):
        seen["limit"] = limit
        return {"answers": {"q": {"type": "noul", "noul": 0.1}}}

    monkeypatch.setattr(jev_transport, "_evaluate_jev", fake)
    out = decisions.evaluate_packed("s", {"q": {"type": "noul", "instructions": "x?"}}, timeout=5)
    assert out["_meta"] == {"provider": "jev", "is_jev": True}
    assert seen["limit"] == jev_transport.jev_limits.TARGET_REQUEST_TOKENS


def test_jev_transport_honors_decisions_provider(monkeypatch):
    """Existing callers of jev_transport switch to Gemini with the env var alone."""
    monkeypatch.setenv("TYPESAFE_API_KEY", "t")
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("DECISIONS_PROVIDER", "gemini")
    monkeypatch.setattr(jev_transport, "_evaluate_jev", lambda *_a, **_k: pytest.fail("Jev must not be called"))
    _install_opener(monkeypatch, [{"answers": {"q": {"type": "noul", "noul": 0.9}}}, _http_error(403)])
    out = jev_transport.evaluate_packed("s", {"q": {"type": "noul", "instructions": "x?"}}, timeout=5)
    assert out["_meta"]["is_jev"] is False
    with pytest.raises(jev_transport.JevTransportError) as err:
        jev_transport.evaluate("s2", {"q": {"type": "noul", "instructions": "x?"}}, timeout=5)
    assert err.value.source == "gemini:http_error"


def test_fallback_keeps_is_jev_false_for_gemini(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("DECISIONS_PROVIDER", "gemini")
    _install_opener(monkeypatch, [{"answers": {"q": {"type": "noul", "noul": 0.9}}}])
    out = jev_transport.evaluate_with_fallback("s", {"q": {"type": "noul", "instructions": "x?"}}, timeout=5)
    assert out["_meta"]["is_jev"] is False


def test_second_opinion_reports_both_sides(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "t")
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setattr(
        jev_transport, "_evaluate_jev", lambda *_a, **_k: {"answers": {"q": {"type": "noul", "noul": 0.2}}}
    )
    _install_opener(monkeypatch, [_http_error(403)])
    out = decisions.second_opinion("s", {"q": {"type": "noul", "instructions": "x?"}}, timeout=5)
    assert out["jev"]["answers"]["q"]["noul"] == 0.2
    assert out["gemini"]["source"] == dg.HTTP_ERROR


def test_jev_transport_wraps_gemini_budget_and_bad_json(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("DECISIONS_PROVIDER", "gemini")
    q = {"q": {"type": "noul", "instructions": "x?"}}
    monkeypatch.setenv("JEV_MAX_RUN_TOKENS", "1")
    with pytest.raises(jev_transport.JevTransportError) as err:
        jev_transport.evaluate("s" * 400, q, timeout=5)
    assert err.value.source == jev_transport.RUN_BUDGET
    monkeypatch.delenv("JEV_MAX_RUN_TOKENS")
    opener = _Opener([])
    opener.open = lambda _request, _timeout: _Resp(b"not json")
    monkeypatch.setattr(dg.urllib.request, "build_opener", lambda *_a: opener)
    with pytest.raises(jev_transport.JevTransportError) as err:
        jev_transport.evaluate("s", q, timeout=5)
    assert err.value.source == "gemini:invalid_response"


def test_score_base_zero_when_level_zero_missing_from_probabilities():
    reply = {"answers": {"s": {"type": "score", "score": 1.5, "probabilities": {"1": 0.5, "2": 0.5}}}}
    out = dg.normalize_response(reply, {"s": "s"}, {"s": 3})
    assert out["answers"]["s"]["score"] == 1.5


def test_score_base_one_when_top_key_equals_level_count():
    reply = {"answers": {"s": {"type": "score", "score": 2.5, "probabilities": {"2": 0.5, "3": 0.5}}}}
    out = dg.normalize_response(reply, {"s": "s"}, {"s": 3})
    assert out["answers"]["s"]["score"] == 1.5
    assert out["answers"]["s"]["probabilities"] == {"1": 0.5, "2": 0.5}


def test_score_non_numeric_legend_is_invalid():
    reply = {"answers": {"s": {"type": "score", "score": 1.0, "legend": {"low": "x"}}}}
    with pytest.raises(dg.GeminiDecisionsError) as err:
        dg.normalize_response(reply, {"s": "s"}, {"s": 2})
    assert err.value.source == dg.INVALID_RESPONSE


def test_decisions_key_wins_over_cli_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "cli-key")
    monkeypatch.setenv("DECISIONS_GEMINI_API_KEY", "decisions-key")
    assert dg._api_key() == "decisions-key"
    assert dg.available() == (True, "DECISIONS_GEMINI_API_KEY set")
    monkeypatch.delenv("GEMINI_API_KEY")
    assert dg.available()[0] is True


# --- media -------------------------------------------------------------------


class _Headers(dict):
    def get(self, key, default=None):
        for k, v in self.items():
            if k.lower() == key.lower():
                return v
        return default


class _MediaResp(io.BytesIO):
    def __init__(self, body: bytes, headers=None):
        super().__init__(body)
        self.headers = _Headers(headers or {})

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _RouteOpener:
    """Answers by URL: upload start, upload finalize, file poll, delete, decisions."""

    def __init__(self, states=("ACTIVE",), reply=None):
        self.calls = []
        self.states = list(states)
        self.reply = reply or {"answers": {"q": {"type": "noul", "noul": 0.8}}}

    def open(self, request, timeout):
        url, method = request.full_url, request.get_method()
        self.calls.append((method, url, request))
        if url.endswith("/upload/v1beta/files"):
            return _MediaResp(b"", {"X-Goog-Upload-URL": "https://upload.example/session1"})
        if url == "https://upload.example/session1":
            state = self.states.pop(0)
            body = {"file": {"uri": "https://g/v1beta/files/abc", "name": "files/abc", "state": state}}
            return _MediaResp(json.dumps(body).encode())
        if url.endswith("/files/abc") and method == "GET":
            return _MediaResp(json.dumps({"name": "files/abc", "state": self.states.pop(0)}).encode())
        if url.endswith("/files/abc") and method == "DELETE":
            return _MediaResp(b"{}")
        if url.endswith("/decisions"):
            return _MediaResp(json.dumps(self.reply).encode())
        raise AssertionError(url)


def _video(tmp_path, size=1000, name="kick.mp4"):
    path = tmp_path / name
    path.write_bytes(b"\0" * size)
    return path


def test_media_type_and_label_checks(tmp_path):
    clip = _video(tmp_path)
    assert dm.Media(clip, "kick").kind == "video"
    assert dm.Media(clip, "kick").mime_type == "video/mp4"
    assert dm.Media(_video(tmp_path, name="a.mov"), "a").mime_type == "video/mov"
    assert dm.Media(_video(tmp_path, name="p.pdf"), "p").kind == "document"
    with pytest.raises(dm.MediaError):
        dm.Media(clip, "")
    with pytest.raises(dm.MediaError):
        dm.Media(tmp_path / "missing.mp4", "x")
    with pytest.raises(dm.MediaError):
        dm.Media(_video(tmp_path, name="x.xyz"), "x")
    with pytest.raises(dm.MediaError):
        dm.Media(clip, "kick", resolution="huge")
    assert dm.media_from_args([f"take3={clip}", str(clip)])[0].label == "take3"
    assert dm.media_from_args([str(clip)])[0].label == "kick"


def _gemini_env(monkeypatch, opener):
    monkeypatch.setenv("DECISIONS_GEMINI_API_KEY", "k")
    monkeypatch.setattr(dg.urllib.request, "build_opener", lambda *_a: opener)
    monkeypatch.setattr(dg.time, "sleep", lambda _s: None)
    monkeypatch.setattr(dm.time, "sleep", lambda _s: None)
    monkeypatch.setattr(dm, "video_seconds", lambda _p: 10.0)


def test_small_video_goes_inline_with_label(tmp_path, monkeypatch):
    opener = _RouteOpener()
    _gemini_env(monkeypatch, opener)
    clip = _video(tmp_path)
    out = decisions.evaluate(
        {"move": "kick"},
        {"q": {"type": "noul", "instructions": "Does the robe in `kick` pass through the arm?"}},
        timeout=5,
        provider="gemini",
        media=[dm.Media(clip, "kick", resolution="low")],
    )
    body = json.loads(opener.calls[-1][2].data)
    assert body["input"][0]["type"] == "text" and '"move": "kick"' in body["input"][0]["text"]
    assert body["input"][1] == {"type": "text", "text": "\n\n[kick] (video):\n"}
    video = body["input"][2]
    assert video["type"] == "video" and video["mime_type"] == "video/mp4" and video["resolution"] == "low"
    assert video["data"] and "uri" not in video
    assert out["_meta"]["media"] == [{"label": "kick", "kind": "video"}]
    assert out["_meta"]["files_uploaded"] == 0


def test_large_video_uploads_polls_and_deletes(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "INLINE_LIMIT_BYTES", 100)
    opener = _RouteOpener(states=["PROCESSING", "PROCESSING", "ACTIVE"])
    _gemini_env(monkeypatch, opener)
    out = decisions.evaluate(
        "s",
        {"q": {"type": "noul", "instructions": "x?"}},
        timeout=5,
        provider="gemini",
        media=[dm.Media(_video(tmp_path, size=500), "big")],
    )
    methods = [(m, u.rsplit("/", 2)[-1]) for m, u, _ in opener.calls]
    assert methods[0] == ("POST", "files")
    assert ("GET", "abc") in methods
    assert methods[-1] == ("DELETE", "abc")
    decision_call = next(r for m, u, r in opener.calls if u.endswith("/decisions"))
    assert json.loads(decision_call.data)["input"][2]["uri"] == "https://g/v1beta/files/abc"
    assert out["_meta"]["files_uploaded"] == 1


def test_upload_deleted_even_when_decision_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "INLINE_LIMIT_BYTES", 100)
    opener = _RouteOpener(reply={"answers": "broken"})
    _gemini_env(monkeypatch, opener)
    with pytest.raises(decisions.DecisionsError):
        decisions.evaluate(
            "s",
            {"q": {"type": "noul", "instructions": "x?"}},
            timeout=5,
            provider="gemini",
            media=[dm.Media(_video(tmp_path, size=500), "big")],
        )
    assert opener.calls[-1][0] == "DELETE"


def test_failed_processing_is_media_error(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "INLINE_LIMIT_BYTES", 100)
    opener = _RouteOpener(states=["FAILED"])
    _gemini_env(monkeypatch, opener)
    with pytest.raises(decisions.DecisionsError) as err:
        decisions.evaluate(
            "s",
            {"q": {"type": "noul", "instructions": "x?"}},
            timeout=5,
            provider="gemini",
            media=[dm.Media(_video(tmp_path, size=500), "big")],
        )
    assert err.value.source == dg.UNSUPPORTED
    assert not any(u.endswith("/decisions") for _, u, _ in opener.calls)


def test_media_on_jev_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "t")
    with pytest.raises(decisions.DecisionsError) as err:
        decisions.evaluate(
            "s",
            {"q": {"type": "noul", "instructions": "x?"}},
            timeout=5,
            provider="jev",
            media=[dm.Media(_video(tmp_path), "kick")],
        )
    assert err.value.source == "media_unsupported"


def test_duplicate_media_labels_refused(tmp_path, monkeypatch):
    _gemini_env(monkeypatch, _RouteOpener())
    clip = _video(tmp_path)
    with pytest.raises(decisions.DecisionsError):
        decisions.evaluate(
            "s",
            {"q": {"type": "noul", "instructions": "x?"}},
            timeout=5,
            provider="gemini",
            media=[dm.Media(clip, "a"), dm.Media(clip, "a")],
        )


def test_video_tokens_count_toward_run_budget(tmp_path, monkeypatch):
    opener = _RouteOpener()
    _gemini_env(monkeypatch, opener)
    monkeypatch.setenv("JEV_MAX_RUN_TOKENS", "2000")
    with pytest.raises(decisions.DecisionsError) as err:
        decisions.evaluate(
            "s",
            {"q": {"type": "noul", "instructions": "x?"}},
            timeout=5,
            provider="gemini",
            media=[dm.Media(_video(tmp_path), "kick")],
        )
    assert err.value.source == jev_transport.RUN_BUDGET
    assert opener.calls == []


def test_cli_ask_builds_questions(tmp_path, monkeypatch, capsys):
    opener = _RouteOpener(
        reply={
            "answers": {
                "noul_0": {"type": "noul", "noul": 0.9},
                "score_0": {"type": "score", "score": 1.0, "probabilities": {"0": 0.0, "1": 1.0, "2": 0.0}},
            }
        }
    )
    _gemini_env(monkeypatch, opener)
    clip = _video(tmp_path)
    rc = decisions.main(
        [
            "--provider",
            "gemini",
            "--media",
            f"kick={clip}",
            "--noul",
            "Does cloth clip?",
            "--score",
            "How natural is the cloth?|stiff|ok|natural",
        ]
    )
    assert rc == 0
    body = json.loads(opener.calls[-1][2].data)
    assert body["questions"]["score_0"]["criteria"] == ["stiff", "ok", "natural"]
    assert '"noul_0"' in capsys.readouterr().out


# --- parity with the Jev path: split, cache, breaker, dedupe, retries, telemetry ---


class _EchoOpener:
    """Thread-safe: answers every question in the request body; optional scripted failures first."""

    def __init__(self, failures=(), gate=None, usage=10):
        self.failures = list(failures)
        self.bodies = []
        self.gate = gate
        self.usage = usage
        self.lock = threading.Lock()
        self.sleeps = []

    def open(self, request, timeout):
        body = json.loads(request.data)
        with self.lock:
            self.bodies.append(body)
            failure = self.failures.pop(0) if self.failures else None
        if self.gate is not None:
            self.gate.wait(5)
        if failure is not None:
            raise failure
        answers = {k: {"type": "noul", "noul": 0.25} for k in body["questions"]}
        usage = {"total_input_tokens": self.usage, "total_output_tokens": 0}
        return _Resp(json.dumps({"answers": answers, "usage": usage}).encode())


_real_sleep = time.sleep  # tests patch time.sleep (dg.time is the time module)


def _echo(monkeypatch, **kwargs):
    monkeypatch.setenv("DECISIONS_GEMINI_API_KEY", "k")
    opener = _EchoOpener(**kwargs)
    monkeypatch.setattr(dg.urllib.request, "build_opener", lambda *_a: opener)
    monkeypatch.setattr(dg.time, "sleep", opener.sleeps.append)
    return opener


def _nouls(n, prefix="q"):
    return {f"{prefix}{i}": {"type": "noul", "instructions": f"Is item {i} red?"} for i in range(n)}


def _calls(monkeypatch):
    rows = []
    monkeypatch.setattr(jev_router_common, "_count_call", lambda **kw: rows.append(kw))
    return rows


def _retry_error(code, headers):
    err = _http_error(code)
    err.headers = _Headers(headers)
    return err


def test_over_1000_questions_split_into_balanced_parts_and_merge(monkeypatch):
    opener = _echo(monkeypatch)
    out = dg.evaluate({"items": "toy"}, _nouls(1200), timeout=5)
    assert sorted(len(b["questions"]) for b in opener.bodies) == [600, 600]
    assert all(b["input"] == opener.bodies[0]["input"] for b in opener.bodies)
    assert len(out["answers"]) == 1200 and out["answers"]["q1199"]["noul"] == 0.25
    split = out["_meta"]["split"]
    assert split["requests"] == 2 and split["questions"] == [600, 600] and split["cached_parts"] == 0
    assert out["usage"] == {"input_tokens": 20, "output_tokens": 0}
    assert out["_meta"]["provider"] == "gemini" and out["_meta"]["is_jev"] is False


def test_up_to_1000_questions_is_one_request_without_split_meta(monkeypatch):
    opener = _echo(monkeypatch)
    out = dg.evaluate("toy", _nouls(1000), timeout=5)
    assert len(opener.bodies) == 1
    assert "split" not in out["_meta"]


def test_token_cap_splits_into_as_few_requests_as_fit(monkeypatch):
    opener = _echo(monkeypatch)
    monkeypatch.setattr(dg, "MAX_REQUEST_TOKENS", 200)
    out = dg.evaluate("toy", _nouls(30), timeout=5)
    assert len(opener.bodies) == out["_meta"]["split"]["requests"] > 1
    assert all(t <= 200 for t in out["_meta"]["split"]["estimated_tokens"])
    assert len(out["answers"]) == 30


def test_state_too_large_for_one_question_is_refused_unsent(monkeypatch):
    opener = _echo(monkeypatch)
    monkeypatch.setattr(dg, "MAX_REQUEST_TOKENS", 100)
    with pytest.raises(dg.GeminiDecisionsError) as err:
        dg.evaluate("x" * 2000, _nouls(3), timeout=5)
    assert err.value.source == dg.REQUEST_TOO_LARGE
    assert opener.bodies == []


def test_failed_part_fails_the_call_never_partial(monkeypatch):
    opener = _echo(monkeypatch, failures=[_http_error(400, "bad question")])
    rows = _calls(monkeypatch)
    with pytest.raises(dg.GeminiDecisionsError):
        dg.evaluate("toy", _nouls(1200), timeout=5)
    assert 1 <= len(opener.bodies) <= 2
    assert not any(r.get("cached") for r in rows)
    opener.failures.clear()
    out = dg.evaluate("toy", _nouls(1200), timeout=5)  # a retry answers everything; nothing partial was kept
    assert len(out["answers"]) == 1200


def test_split_uploads_media_once_and_reuses_it(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "INLINE_LIMIT_BYTES", 100)
    route = _RouteOpener()
    echo = _EchoOpener()

    class _Both:
        def open(self, request, timeout):
            if request.full_url.endswith("/decisions"):
                return echo.open(request, timeout)
            return route.open(request, timeout)

    _gemini_env(monkeypatch, _Both())
    out = dg.evaluate(
        "toy", _nouls(1200), timeout=5, media=[dm.Media(_video(tmp_path, size=500), "big", resolution="low")]
    )
    uploads = [c for c in route.calls if c[1].endswith("/upload/v1beta/files")]
    assert len(uploads) == 1
    assert len(echo.bodies) == 2
    assert {b["input"][2]["uri"] for b in echo.bodies} == {"https://g/v1beta/files/abc"}
    assert route.calls[-1][0] == "DELETE"
    assert out["_meta"]["files_uploaded"] == 1
    assert out["_meta"]["split"]["media_tokens_resent"] > 0


def test_repeat_call_is_served_from_cache_without_sending(monkeypatch):
    opener = _echo(monkeypatch)
    rows = _calls(monkeypatch)
    first = dg.evaluate("toy", _nouls(1200), timeout=5)
    monkeypatch.setenv("JEV_MAX_RUN_TOKENS", "1")  # a cache hit spends nothing, so the cap is not reached
    second = dg.evaluate("toy", _nouls(1200), timeout=5)
    assert len(opener.bodies) == 2
    assert second["answers"] == first["answers"]
    assert second["_meta"]["cached"] is True and second["_meta"]["split"]["cached_parts"] == 2
    assert second["usage"] == {"input_tokens": 0, "output_tokens": 0}
    assert first["_meta"]["retry"]["attempts"] == 2 and second["_meta"]["retry"]["attempts"] == 0
    assert [r["cached"] for r in rows] == [False, False, True, True]


def test_cache_key_includes_provider_model_and_media_content(monkeypatch, tmp_path):
    opener = _echo(monkeypatch)
    dg.evaluate("toy", _nouls(2), timeout=5)
    monkeypatch.setenv("DECISIONS_GEMINI_MODEL", "gemini-decision-1")
    dg.evaluate("toy", _nouls(2), timeout=5)
    assert len(opener.bodies) == 2
    # The Jev hash of the same state and questions finds nothing: the two providers never share answers.
    jev_hash = jev_router_common._payload_hash(
        {"state": "toy", "model": jev_router_common.JEV_MODEL, "questions": _nouls(2)}
    )
    assert jev_router_common._cache_lookup(jev_hash) is None
    clip = _video(tmp_path)
    monkeypatch.setattr(dm, "video_seconds", lambda _p: 1.0)
    dg.evaluate("toy", _nouls(2), timeout=5, media=[dm.Media(clip, "clip")])
    clip.write_bytes(b"\1" * 1000)  # re-rendered at the same path
    dg.evaluate("toy", _nouls(2), timeout=5, media=[dm.Media(clip, "clip")])
    assert len(opener.bodies) == 4


def test_cache_ttl_zero_disables_cache(monkeypatch):
    monkeypatch.setenv("JEV_CACHE_TTL_S", "0")
    opener = _echo(monkeypatch)
    dg.evaluate("toy", _nouls(2), timeout=5)
    dg.evaluate("toy", _nouls(2), timeout=5)
    assert len(opener.bodies) == 2


@pytest.mark.parametrize(
    ("code", "message"), [(403, "spend cap"), (401, "bad"), (402, "billing"), (400, "API key not valid")]
)
def test_auth_and_spend_failures_trip_a_gemini_only_breaker(monkeypatch, code, message):
    opener = _echo(monkeypatch, failures=[_http_error(code, message)])
    rows = _calls(monkeypatch)
    with pytest.raises(dg.GeminiDecisionsError):
        dg.evaluate("toy", _nouls(1), timeout=5)
    with pytest.raises(dg.GeminiDecisionsError) as err:
        dg.evaluate("other", _nouls(1), timeout=5)
    assert len(opener.bodies) == 1
    assert err.value.status == code and "breaker" in str(err.value)
    assert rows[-1]["error"] == f"HTTP {code} (breaker)"
    assert jev_router_common._check_breaker() is None  # Jev is not tripped
    dg._gemini_down = None  # another process still reads the file
    with pytest.raises(dg.GeminiDecisionsError):
        dg.evaluate("third", _nouls(1), timeout=5)
    assert len(opener.bodies) == 1


def test_breaker_ttl_zero_disables_and_success_clears(monkeypatch):
    monkeypatch.setenv("JEV_BREAKER_TTL_S", "0")
    opener = _echo(monkeypatch, failures=[_http_error(403)])
    with pytest.raises(dg.GeminiDecisionsError):
        dg.evaluate("toy", _nouls(1), timeout=5)
    dg.evaluate("toy", _nouls(1), timeout=5)
    assert len(opener.bodies) == 2
    assert not dg._breaker_path().exists()


def test_400_bad_request_does_not_trip_breaker(monkeypatch):
    opener = _echo(monkeypatch, failures=[_http_error(400, "Invalid question")])
    with pytest.raises(dg.GeminiDecisionsError):
        dg.evaluate("toy", _nouls(1), timeout=5)
    dg.evaluate("toy", _nouls(1), timeout=5)
    assert len(opener.bodies) == 2


def test_jev_breaker_does_not_block_gemini(monkeypatch):
    opener = _echo(monkeypatch)
    jev_router_common._trip_breaker(402)
    dg.evaluate("toy", _nouls(1), timeout=5)
    assert len(opener.bodies) == 1


def test_concurrent_identical_calls_share_one_request(monkeypatch):
    gate = threading.Event()
    opener = _echo(monkeypatch, gate=gate)
    monkeypatch.setenv("JEV_CACHE_TTL_S", "0")  # prove dedupe, not the cache
    rows = _calls(monkeypatch)
    results = []
    threads = [
        threading.Thread(target=lambda: results.append(dg.evaluate("toy", _nouls(3), timeout=5))) for _ in range(3)
    ]
    for t in threads:
        t.start()
    deadline = time.monotonic() + 5
    while not opener.bodies and time.monotonic() < deadline:
        _real_sleep(0.01)
    _real_sleep(0.2)  # let the other two callers reach the in-flight wait
    gate.set()
    for t in threads:
        t.join(5)
    assert len(opener.bodies) == 1
    assert len(results) == 3 and all(r["answers"] == results[0]["answers"] for r in results)
    assert sorted(r["cached"] for r in rows) == [False, True, True]


def test_retry_after_is_a_floor_and_attempts_are_logged(monkeypatch):
    failures = [
        _retry_error(429, {"Retry-After": "7"}),
        _retry_error(503, {"retry-after-ms": "6500"}),
        _http_error(504),
    ]
    opener = _echo(monkeypatch, failures=failures)
    rows = _calls(monkeypatch)
    out = dg.evaluate("toy", _nouls(1), timeout=60)
    assert len(opener.bodies) == 4
    assert opener.sleeps[0] >= 7 and opener.sleeps[1] >= 6.5
    assert out["_meta"]["retry"] == {"attempts": 4, "retries": 3}
    assert [r["error"] for r in rows] == ["HTTP 429 (retrying)", "HTTP 503 (retrying)", "HTTP 504 (retrying)", None]


def test_retry_max_env_and_deadline_stop_retries(monkeypatch):
    monkeypatch.setenv("JEV_RETRY_MAX", "0")
    opener = _echo(monkeypatch, failures=[_http_error(429)])
    with pytest.raises(dg.GeminiDecisionsError):
        dg.evaluate("toy", _nouls(1), timeout=5)
    assert len(opener.bodies) == 1
    monkeypatch.delenv("JEV_RETRY_MAX")
    opener = _echo(monkeypatch, failures=[_retry_error(429, {"Retry-After": "30"})])
    with pytest.raises(dg.GeminiDecisionsError):
        dg.evaluate("toy2", _nouls(1), timeout=2)  # the wait would pass the deadline
    assert len(opener.bodies) == 1 and opener.sleeps == []


def test_telemetry_rows_name_provider_and_caller(monkeypatch):
    _echo(monkeypatch)
    rows = _calls(monkeypatch)
    dg.evaluate("toy", _nouls(1200), timeout=5, script_name="jev-route.py")
    assert [r["script_name"] for r in rows] == ["gemini:jev-route.py"] * 2
    assert {r["n_questions"] for r in rows} == {600}
    assert all(r["payload_hash"] and r["ok"] for r in rows)
    assert rows[0]["data"]["usage"]["input_tokens"] == 10


def test_run_budget_counts_every_uncached_part_before_sending(monkeypatch):
    opener = _echo(monkeypatch)
    monkeypatch.setenv("JEV_MAX_RUN_TOKENS", "100")
    with pytest.raises(jev_router_common.RunBudgetExceeded):
        dg.evaluate("toy", _nouls(1200), timeout=5)
    assert opener.bodies == []


def test_cost_report_prices_each_provider(tmp_path, monkeypatch):
    import importlib.util
    import sqlite3

    spec = importlib.util.spec_from_file_location(
        "jev_cost_report", Path(__file__).resolve().parent.parent / "jev-cost-report.py"
    )
    report = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(report)
    db = tmp_path / "learning.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE jev_calls (id INTEGER PRIMARY KEY, ts TEXT, script TEXT, session_id TEXT, ok INTEGER, "
        "latency_ms REAL, input_tokens INTEGER, output_tokens INTEGER, n_questions INTEGER, n_redacted INTEGER, "
        "error TEXT, payload_hash TEXT, answers_json TEXT, cached INTEGER)"
    )
    for script in ("jev_transport.py", "gemini:jev-route.py", "decisions_gemini.py"):
        conn.execute(
            "INSERT INTO jev_calls (ts, script, session_id, ok, input_tokens, cached) VALUES (?, ?, 's', 1, ?, 0)",
            ("2999-01-01T00:00:00+00:00", script, 1_000_000),
        )
    conn.commit()
    conn.close()
    monkeypatch.setattr(report, "DB", db)
    data = report.report("1d")
    by = {p["provider"]: p for p in data["per_provider"]}
    assert by["jev"]["cost_usd"] == 0.042 and by["jev"]["calls"] == 1
    assert by["gemini"]["cost_usd"] == 0.2 and by["gemini"]["calls"] == 2
    assert data["totals"]["cost_usd"] == 0.242
    assert data["per_session"][0]["cost_usd"] == 0.242


def test_estimate_tracks_measured_gemini_billing():
    """Live 2026-12-07: this toy request billed 549 input tokens (input once, ~50 per question)."""
    state = dg.state_as_input({"note": "A toy shelf holds a red cup."})
    qs = {f"q{i}": {"type": "noul", "instructions": f"Is there a cup of color number {i}?"} for i in range(10)}
    wire = {k: dg.translate_question(k, q) for k, q in qs.items()}
    estimate = dg.jev_limits.estimate_tokens(state) + sum(dg.question_tokens(q) for q in wire.values())
    assert 549 * 0.75 <= estimate <= 549 * 1.25


# --- Gemini first, Jev second (auto-mode fallback) ---------------------------

_Q1 = {"q": {"type": "noul", "instructions": "x?"}}
_JEV_ANSWER = {"answers": {"q": {"type": "noul", "noul": 0.3}}, "_meta": {"transport": "typesafe-jev-api"}}


def _both_keys(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("TYPESAFE_API_KEY", "t")
    dg._clear_breaker()


def _fake_jev(monkeypatch, result=None, exc=None):
    calls = []

    def fake(state, questions, *, timeout, limit, images=None):
        calls.append({"state": state, "questions": questions, "images": images, "limit": limit})
        if exc is not None:
            raise exc
        return json.loads(json.dumps(result or _JEV_ANSWER))

    monkeypatch.setattr(jev_transport, "_evaluate_jev", fake)
    return calls


@pytest.mark.parametrize(
    ("outcome", "reason_part"),
    [
        (_http_error(403, "spend cap"), "403"),
        (_http_error(401), "401"),
        (_http_error(402), "402"),
        (_http_error(503), "503"),
        (_http_error(429), "429"),
        (urllib.error.URLError("down"), "network"),
        (_http_error(400, "API key not valid"), "API key"),
    ],
)
def test_auto_falls_back_to_jev_on_provider_failure(monkeypatch, outcome, reason_part):
    _both_keys(monkeypatch)
    monkeypatch.setenv("JEV_RETRY_MAX", "0")
    _install_opener(monkeypatch, [outcome])
    calls = _fake_jev(monkeypatch)
    out = decisions.evaluate_packed({"note": "n"}, _Q1, timeout=5)
    assert out["answers"]["q"]["noul"] == 0.3
    meta = out["_meta"]
    assert meta["provider"] == "jev" and meta["is_jev"] is True
    assert meta["fallback_from"] == "gemini"
    assert reason_part in meta["fallback_reason"]
    assert calls[0]["state"] == {"note": "n"} and calls[0]["questions"] == _Q1


def test_auto_falls_back_when_breaker_is_open(monkeypatch):
    _both_keys(monkeypatch)
    _install_opener(monkeypatch, [_http_error(403)])
    _fake_jev(monkeypatch)
    decisions.evaluate("s1", _Q1, timeout=5)  # trips the Gemini breaker, falls back
    opener = _install_opener(monkeypatch, [])
    out = decisions.evaluate("s2", _Q1, timeout=5)
    assert opener.requests == []  # breaker refused the send
    assert out["_meta"]["fallback_reason"].startswith("breaker open")
    dg._clear_breaker()


def test_jev_transport_callers_get_the_fallback_too(monkeypatch):
    _both_keys(monkeypatch)
    _install_opener(monkeypatch, [_http_error(500)])
    monkeypatch.setenv("JEV_RETRY_MAX", "0")
    _fake_jev(monkeypatch)
    out = jev_transport.evaluate("s", _Q1, timeout=5)
    assert out["_meta"]["provider"] == "jev" and out["_meta"]["fallback_from"] == "gemini"


@pytest.mark.parametrize("explicit", ["gemini", "jev"])
def test_explicit_provider_never_falls_back(monkeypatch, explicit):
    _both_keys(monkeypatch)
    monkeypatch.setenv("DECISIONS_PROVIDER", explicit)
    _install_opener(monkeypatch, [_http_error(403)])
    if explicit == "gemini":
        _fake_jev(monkeypatch, exc=AssertionError("Jev must not be called"))
        with pytest.raises(decisions.DecisionsError) as err:
            decisions.evaluate("s", _Q1, timeout=5)
        assert err.value.provider == "gemini"
        with pytest.raises(jev_transport.JevTransportError) as terr:
            jev_transport.evaluate("s3", _Q1, timeout=5)
        assert terr.value.source == "gemini:http_error"
    else:
        boom = jev_transport.JevTransportError("jev down", source=jev_transport.DIRECT)
        _fake_jev(monkeypatch, exc=boom)
        with pytest.raises(decisions.DecisionsError) as err:
            decisions.evaluate("s", _Q1, timeout=5)
        assert err.value.provider == "jev" and err.value.source == jev_transport.DIRECT
    dg._clear_breaker()


@pytest.mark.parametrize(
    "outcome",
    [_http_error(400, "bad question"), _http_error(404), {"not": "answers"}],
)
def test_caller_and_validation_errors_never_fall_back(monkeypatch, outcome):
    _both_keys(monkeypatch)
    _install_opener(monkeypatch, [outcome])
    _fake_jev(monkeypatch, exc=AssertionError("Jev must not be called"))
    with pytest.raises(decisions.DecisionsError) as err:
        decisions.evaluate("s", _Q1, timeout=5)
    assert err.value.provider == "gemini"


def test_unsupported_question_and_run_budget_never_fall_back(monkeypatch):
    _both_keys(monkeypatch)
    _fake_jev(monkeypatch, exc=AssertionError("Jev must not be called"))
    with pytest.raises(decisions.DecisionsError) as err:
        decisions.evaluate("s", {"q": {"type": "choice", "instructions": "x?"}}, timeout=5)
    assert err.value.source == dg.UNSUPPORTED
    monkeypatch.setenv("JEV_MAX_RUN_TOKENS", "1")
    with pytest.raises(decisions.DecisionsError) as err:
        decisions.evaluate("s" * 400, _Q1, timeout=5)
    assert err.value.source == jev_transport.RUN_BUDGET


def test_no_fallback_when_jev_is_not_configured(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    dg._clear_breaker()
    _install_opener(monkeypatch, [_http_error(503)])
    monkeypatch.setenv("JEV_RETRY_MAX", "0")
    _fake_jev(monkeypatch, exc=AssertionError("Jev must not be called"))
    with pytest.raises(decisions.DecisionsError) as err:
        decisions.evaluate("s", _Q1, timeout=5)
    assert err.value.provider == "gemini"


def test_images_fall_back_only_with_the_direct_jev_key(monkeypatch, tmp_path):
    png = tmp_path / "a.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 64)
    images = {"shot": jev_images.JevImage(png)}
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("AI_GATEWAY_API_KEY", "g")  # gateway cannot carry images
    dg._clear_breaker()
    monkeypatch.setattr(dg, "_bind_jev_images", lambda s, q, _i: (s, q, []))
    _install_opener(monkeypatch, [_http_error(403)])
    _fake_jev(monkeypatch, exc=AssertionError("Jev must not be called"))
    with pytest.raises(decisions.DecisionsError):
        decisions.evaluate("see {img:shot}", _Q1, timeout=5, images=images)
    dg._clear_breaker()
    monkeypatch.setenv("TYPESAFE_API_KEY", "t")
    _install_opener(monkeypatch, [_http_error(403)])
    calls = _fake_jev(monkeypatch)
    out = decisions.evaluate("see {img:shot}", _Q1, timeout=5, images=images)
    assert out["_meta"]["fallback_from"] == "gemini"
    assert calls[0]["images"] is images
    dg._clear_breaker()


def test_media_never_falls_back(monkeypatch, tmp_path):
    _both_keys(monkeypatch)
    monkeypatch.setenv("JEV_RETRY_MAX", "0")
    clip = _video(tmp_path)
    opener = _Opener([_http_error(503)])
    _gemini_env(monkeypatch, opener)
    _fake_jev(monkeypatch, exc=AssertionError("Jev must not be called"))
    with pytest.raises(decisions.DecisionsError) as err:
        decisions.evaluate(
            "s", {"q": {"type": "noul", "instructions": "x in kick?"}}, timeout=5, media=[dm.Media(clip, "kick")]
        )
    assert err.value.provider == "gemini"


def test_both_failing_reports_both_reasons(monkeypatch):
    _both_keys(monkeypatch)
    _install_opener(monkeypatch, [_http_error(403)])
    _fake_jev(monkeypatch, exc=jev_transport.JevTransportError("jev 502", source=jev_transport.DIRECT))
    with pytest.raises(decisions.DecisionsError) as err:
        decisions.evaluate("s", _Q1, timeout=5)
    exc = err.value
    assert exc.provider == "jev" and exc.source == jev_transport.FALLBACK_FAILED
    assert "403" in str(exc) and "jev 502" in str(exc)
    assert exc.telemetry["gemini_status"] == 403 and exc.telemetry["jev_source"] == jev_transport.DIRECT
    with pytest.raises(jev_transport.JevTransportError) as terr:
        jev_transport.evaluate("s2", _Q1, timeout=5)
    assert terr.value.source == jev_transport.FALLBACK_FAILED
    dg._clear_breaker()


def test_call_seam_returns_data_latency_and_provider(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    dg._clear_breaker()
    _install_opener(monkeypatch, [{"answers": {"q": {"type": "noul", "noul": 0.8}}}])
    data, latency = decisions.call({"model": "ignored", "state": {"a": 1}, "questions": _Q1}, 5)
    assert data["answers"]["q"]["noul"] == 0.8 and latency >= 0
    assert decisions.answered_by(data) == "gemini"
    assert decisions.answered_by({}) == "jev"
    assert decisions.transport_label()[0] == dg.TRANSPORT
