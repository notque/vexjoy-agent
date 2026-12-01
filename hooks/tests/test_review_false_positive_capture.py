"""Tests for hooks/review-false-positive-capture.py — redact before slicing."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

HOOK_PATH = Path(__file__).resolve().parent.parent / "review-false-positive-capture.py"


def test_secret_straddling_200_char_boundary_is_redacted_before_slicing(tmp_path: Path) -> None:
    """A secret starting near char 190 must be redacted in full before truncating to 200 chars."""
    prefix = "That finding from reviewer-code in app.py is a false positive: "
    padding = "x" * (189 - len(prefix)) + " "
    # Build a GitHub token dynamically so secret scanners never flag this fixture.
    token = "ghp_" + ("A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6"[:32])
    prompt = f"{prefix}{padding}{token} trailing context"
    assert len(prefix) + len(padding) == 190

    learn_dir = tmp_path / "learn"
    env = dict(os.environ)
    env.pop("REVIEW_FALSE_POSITIVE_CAPTURE_BYPASS", None)
    env["CLAUDE_LEARNING_DIR"] = str(learn_dir)
    env["HOME"] = str(tmp_path)

    proc = subprocess.run(
        [sys.executable, str(HOOK_PATH)],
        input=json.dumps({"prompt": prompt, "cwd": str(tmp_path), "session_id": "fp-redact-test"}),
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    db_path = learn_dir / "learning.db"
    assert db_path.is_file()
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT value FROM learnings WHERE topic = 'review-false-positive'").fetchall()
    assert len(rows) == 1
    stored_value = rows[0][0]
    assert "ghp_" not in stored_value
    assert token[:10] not in stored_value
    assert "<redacted:" in stored_value


def test_redact_secrets_uses_shared_secret_redact() -> None:
    """redact_secrets delegates to hooks/lib/secret_redact.py and covers vendor/header/url secrets."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("review_fp_capture", HOOK_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    gh = "ghp_" + "A" * 36
    slack = "xox" + "b-" + "1234567890-" + "x" * 24
    url = "postgres://alice:hunter2hunter2@db.internal:5432/app"
    auth = "Authorization: ApiKey " + "k" * 24
    text = f"{gh} {slack} {url} {auth}"
    out = mod.redact_secrets(text)
    assert gh not in out
    assert slack not in out
    assert "hunter2hunter2" not in out
    assert "k" * 24 not in out
    assert "<redacted:github:" in out
    assert "<redacted:slack:" in out
    assert "<redacted:url-cred:" in out
    assert "<redacted:authorization:" in out


def test_non_dispute_prompt_does_not_import_learning_db_v2(tmp_path: Path) -> None:
    """Regular prompts must exit without importing heavy learning_db_v2."""
    script = f"""
import importlib.util, io, json, sys
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("review_fp_capture", {str(HOOK_PATH)!r})
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
assert "learning_db_v2" not in sys.modules, "learning_db_v2 imported at module load"

payload = json.dumps({{"prompt": "Please refactor the parser helpers", "cwd": {str(tmp_path)!r}}})
with patch.object(mod, "read_stdin", return_value=payload):
    try:
        mod.main()
    except SystemExit as exc:
        assert exc.code == 0

assert "learning_db_v2" not in sys.modules, "learning_db_v2 imported on non-dispute prompt"
"""
    env = dict(os.environ)
    env.pop("REVIEW_FALSE_POSITIVE_CAPTURE_BYPASS", None)
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_record_learning_wrapper_remains_monkeypatchable(monkeypatch) -> None:
    """Module-level record_learning wrapper can still be monkeypatched in unit tests."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("review_fp_capture_mp", HOOK_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    captured: list[dict] = []

    def _fake_read_stdin(**_kw: object) -> str:
        return json.dumps({"prompt": "That finding in app.py is a false positive", "cwd": "/tmp"})

    monkeypatch.setattr(mod, "record_learning", lambda **kw: captured.append(kw))
    monkeypatch.setattr(mod, "read_stdin", _fake_read_stdin)
    try:
        mod.main()
    except SystemExit as exc:
        assert exc.code == 0
    assert len(captured) == 1
    assert captured[0]["topic"] == "review-false-positive"
