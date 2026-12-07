"""Tests for the provider-generic decisions layer (decisions.py, decisions_gemini.py)."""

from __future__ import annotations

import io
import json
import sys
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
    assert body["model"] == "gemini-decision-1"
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
        decisions.evaluate("s", {"q": {"type": "noul", "instructions": "x?"}}, timeout=5, provider="gemini")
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
        jev_transport.evaluate("s", {"q": {"type": "noul", "instructions": "x?"}}, timeout=5)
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
