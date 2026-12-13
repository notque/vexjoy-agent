"""Tests for scripts/hook-bypass.py: grant, revoke and list session bypasses."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "hook-bypass.py"
SID = "session-cccc3333"
NAME = "PLAN_GATE_BYPASS"


def _run(grant_dir: Path, *args: str, sid: str | None = SID) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
    env["VEXJOY_BYPASS_GRANT_DIR"] = str(grant_dir)
    if sid is not None:
        env["CLAUDE_CODE_SESSION_ID"] = sid
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=30)


def test_grant_writes_a_private_file_with_expiry(tmp_path):
    before = time.time()
    proc = _run(tmp_path, "grant", NAME, "--minutes", "5")
    assert proc.returncode == 0, proc.stderr
    path = tmp_path / SID / f"{NAME}.json"
    expires = json.loads(path.read_text(encoding="utf-8"))["expires"]
    assert before + 299 <= expires <= time.time() + 301
    assert path.stat().st_mode & 0o777 == 0o600
    assert (tmp_path / SID).stat().st_mode & 0o777 == 0o700
    assert tmp_path.stat().st_mode & 0o777 == 0o700
    assert "AUDIT grant" in proc.stderr
    audit = (tmp_path / "audit.log").read_text(encoding="utf-8").splitlines()
    assert json.loads(audit[-1])["action"] == "grant"


def test_list_shows_live_grants_and_revoke_removes_them(tmp_path):
    assert _run(tmp_path, "grant", NAME).returncode == 0
    listed = _run(tmp_path, "list")
    assert listed.returncode == 0 and listed.stdout.startswith(NAME + "\t")
    revoked = _run(tmp_path, "revoke", NAME)
    assert revoked.returncode == 0
    assert not (tmp_path / SID / f"{NAME}.json").exists()
    assert _run(tmp_path, "list").stdout == ""


def test_list_hides_expired_grants(tmp_path):
    path = tmp_path / SID / f"{NAME}.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"expires": time.time() - 1}), encoding="utf-8")
    assert _run(tmp_path, "list").stdout == ""


def test_explicit_session_flag_overrides_env(tmp_path):
    other = "session-dddd4444"
    assert _run(tmp_path, "grant", NAME, "--session", other).returncode == 0
    assert (tmp_path / other / f"{NAME}.json").is_file()
    assert not (tmp_path / SID).exists()


@pytest.mark.parametrize("minutes", ["0", "61", "-5"])
def test_minutes_outside_the_window_are_refused(tmp_path, minutes):
    proc = _run(tmp_path, "grant", NAME, "--minutes", minutes)
    assert proc.returncode != 0
    assert not (tmp_path / SID).exists()


@pytest.mark.parametrize("name", ["plan_gate_bypass", "PLAN_GATE", "../PLAN_GATE_BYPASS"])
def test_bad_names_are_refused(tmp_path, name):
    proc = _run(tmp_path, "grant", name)
    assert proc.returncode != 0
    assert not any(tmp_path.rglob("*.json"))


def test_missing_session_id_is_refused(tmp_path):
    proc = _run(tmp_path, "grant", NAME, sid=None)
    assert proc.returncode != 0
    assert "session id" in proc.stderr
    assert not any(tmp_path.rglob("*.json"))
