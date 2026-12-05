"""Offline tests for skills/meta/google-ultra/scripts/gemini.py. Nothing is sent."""

from __future__ import annotations

import base64
import importlib.util
import json
import struct
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "skills" / "meta" / "google-ultra" / "scripts" / "gemini.py"
spec = importlib.util.spec_from_file_location("gemini_ultra", SCRIPT)
gem = importlib.util.module_from_spec(spec)
sys.modules["gemini_ultra"] = gem
spec.loader.exec_module(gem)


def dry(capsys, *argv):
    with pytest.raises(SystemExit) as e:
        gem.main(["--dry-run", *argv])
    assert e.value.code == 0
    return json.loads(capsys.readouterr().out)


def test_dry_run_needs_no_key(monkeypatch, capsys):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    out = dry(capsys, "ask", "hi", "--search", "--urls")
    assert out["body"]["tools"] == [{"google_search": {}}, {"url_context": {}}]
    assert out["POST"].endswith(":generateContent")


def test_text_default_is_neon(monkeypatch, capsys):
    monkeypatch.delenv("GEMINI_TEXT_MODEL", raising=False)
    assert "/models/gemini-4-neon:" in dry(capsys, "ask", "hi")["POST"]


def test_model_override_order(monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_TEXT_MODEL", "env-model")
    assert "/models/env-model:" in dry(capsys, "ask", "hi")["POST"]
    assert "/models/flag-model:" in dry(capsys, "ask", "hi", "--model", "flag-model")["POST"]


def test_ask_inlines_small_file_and_schema(tmp_path, capsys):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"\0" * 10)
    schema = tmp_path / "s.json"
    schema.write_text('{"type": "object"}')
    body = dry(capsys, "ask", "describe", "--file", str(clip), "--schema", str(schema))["body"]
    part = body["contents"][0]["parts"][0]["inline_data"]
    assert part["mime_type"] == "video/mp4" and part["data"] == "<base64 omitted>"
    assert body["generationConfig"]["responseMimeType"] == "application/json"


@pytest.mark.parametrize(
    "name", [".env", ".env.local", "server.pem", "id_ed25519", "aws_credentials.txt", "token.json"]
)
def test_refuses_secret_named_files(tmp_path, capsys, name):
    f = tmp_path / name
    f.write_text("x")
    assert gem.main(["--dry-run", "ask", "hi", "--file", str(f)]) == 1
    assert "refusing" in capsys.readouterr().err


def test_video_music_speech_requests(capsys):
    v = dry(capsys, "video", "a cat", "--out", "x.mp4", "--resolution", "1080p", "--aspect", "9:16")
    assert v["POST"].endswith(":predictLongRunning")
    assert v["body"]["parameters"] == {"resolution": "1080p", "aspectRatio": "9:16"}
    m = dry(capsys, "music", "a loop", "--out", "t.wav", "--clip")
    assert "lyria-3-clip" in m["POST"]
    assert m["body"]["generationConfig"]["responseFormat"]["audio"]["mimeType"] == "AUDIO_WAV"
    s = dry(capsys, "speech", "hello", "--out", "l.wav", "--voice", "Puck", "--style", "tired")
    cfg = s["body"]["generationConfig"]
    assert cfg["responseModalities"] == ["AUDIO"] and cfg["speechConfig"]["voiceConfig"]["voice"] == "Puck"
    assert s["body"]["contents"][0]["parts"][0]["speech_metadata"] == {"style": "tired"}


def test_batch_submit_counts_rows(tmp_path, capsys):
    f = tmp_path / "p.jsonl"
    f.write_text('{"key": "a", "prompt": "one"}\n\n{"prompt": "two"}\n')
    assert dry(capsys, "batch", "submit", str(f))["requests"] == 2


def test_pcm_is_wrapped_as_wav():
    pcm = b"\x01\x00" * 100
    part = {"inlineData": {"mimeType": "audio/L16;codec=pcm;rate=24000", "data": base64.b64encode(pcm).decode()}}
    data, mime = gem.audio_bytes(part)
    assert mime == "audio/wav" and data[:4] == b"RIFF" and data[8:12] == b"WAVE"
    assert struct.unpack("<I", data[24:28])[0] == 24000 and data[44:] == pcm


def test_mp3_passes_through():
    raw = b"ID3fake"
    data, mime = gem.audio_bytes({"inlineData": {"mimeType": "audio/mpeg", "data": base64.b64encode(raw).decode()}})
    assert data == raw and mime == "audio/mpeg"


def test_text_skips_thoughts_and_lists_sources():
    resp = {
        "candidates": [
            {
                "content": {"parts": [{"text": "hidden", "thought": True}, {"text": "answer"}]},
                "groundingMetadata": {"groundingChunks": [{"web": {"uri": "https://example.com"}}]},
            }
        ]
    }
    assert gem.text_of(resp) == "answer"
    assert gem.sources_of(resp) == ["https://example.com"]


def test_no_key_exits_2(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    with pytest.raises(SystemExit) as e:
        gem.main(["models"])
    assert e.value.code == 2


def test_flags_work_after_the_subcommand(capsys):
    out = dry(capsys, "ask", "hi", "--model", "m1")
    assert "/models/m1:" in out["POST"]
    with pytest.raises(SystemExit) as e:
        gem.main(["ask", "hi", "--dry-run"])
    assert e.value.code == 0


def test_text_calls_need_use_api_credits(monkeypatch, capsys):
    monkeypatch.setattr(gem, "request", lambda *_a, **_k: pytest.fail("must not send"))
    assert gem.main(["ask", "hi"]) == 5
    assert gem.main(["batch", "get", "batches/x"]) == 5
    assert "second_opinion.py" in capsys.readouterr().err


def test_paid_call_without_yes_exits_3_and_sends_nothing(monkeypatch, capsys):
    monkeypatch.setattr(gem, "request", lambda *_a, **_k: pytest.fail("must not send"))
    for argv in (["video", "a cat", "--out", "v.mp4"], ["music", "a loop", "--out", "m.mp3"]):
        with pytest.raises(SystemExit) as e:
            gem.main(argv)
        assert e.value.code == 3
    assert "--yes" in capsys.readouterr().err


def test_refuses_credential_dirs_and_allows_plain_names(tmp_path, capsys):
    ssh = tmp_path / ".ssh"
    ssh.mkdir()
    (ssh / "config").write_text("x")
    assert gem.main(["--dry-run", "ask", "hi", "--file", str(ssh / "config")]) == 1
    ok = tmp_path / "tokenizer.md"
    ok.write_text("x")
    assert dry(capsys, "ask", "hi", "--file", str(ok))["body"]["contents"][0]["parts"][0]["inline_data"]


def test_video_image_is_checked_in_dry_run(tmp_path):
    key = tmp_path / "server.key"
    key.write_text("x")
    assert gem.main(["--dry-run", "video", "x", "--out", str(tmp_path / "v.mp4"), "--image", str(key)]) == 1


def test_out_is_not_overwritten_without_force(tmp_path, capsys):
    out = tmp_path / "line.wav"
    out.write_bytes(b"old")
    assert gem.main(["--dry-run", "speech", "hi", "--out", str(out)]) == 1
    assert "--force" in capsys.readouterr().err
    assert dry(capsys, "speech", "hi", "--out", str(out), "--force")["POST"]


def test_resume_polls_the_named_operation(tmp_path, capsys):
    out = dry(capsys, "video", "--resume", "models/veo/operations/abc", "--out", str(tmp_path / "v.mp4"))
    assert out["GET"].endswith("/models/veo/operations/abc")


def test_blocked_answer_raises_with_reason():
    with pytest.raises(gem.ApiError, match="SAFETY"):
        gem.parts_of({"promptFeedback": {"blockReason": "SAFETY"}})
    with pytest.raises(gem.ApiError, match="MAX_TOKENS"):
        gem.parts_of({"candidates": [{"finishReason": "MAX_TOKENS", "content": {}}]})


def test_redirect_to_another_host_drops_the_key():
    import urllib.request

    req = urllib.request.Request(
        "https://generativelanguage.googleapis.com/v1beta/files/x", headers={gem.KEY_HEADER: "k"}
    )
    handler = gem._KeySafeRedirect()
    other = handler.redirect_request(req, None, 302, "Found", {}, "https://storage.example.com/blob")
    assert not any(h.lower() == gem.KEY_HEADER for h in other.headers)
    same = handler.redirect_request(req, None, 302, "Found", {}, "https://generativelanguage.googleapis.com/v1beta/y")
    assert any(h.lower() == gem.KEY_HEADER for h in same.headers)
