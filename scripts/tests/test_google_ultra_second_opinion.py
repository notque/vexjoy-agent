"""Offline tests for skills/meta/google-ultra/scripts/second_opinion.py. No CLI is run."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "skills" / "meta" / "google-ultra" / "scripts" / "second_opinion.py"
spec = importlib.util.spec_from_file_location("second_opinion", SCRIPT)
so = importlib.util.module_from_spec(spec)
sys.modules["second_opinion"] = so
spec.loader.exec_module(so)

OK = json.dumps({"response": " fine ", "stats": {"models": {"gemini-x": {}}}})


def fake_runs(monkeypatch, results):
    calls = []

    def run(cmd, cwd, env, timeout):
        calls.append({"cmd": cmd, "env": env})
        rc, out = results[len(calls) - 1]
        return subprocess.CompletedProcess(cmd, rc, out, "Error authenticating: login needed\n    at x")

    monkeypatch.setattr(so, "run", run)
    monkeypatch.setattr(so.shutil, "which", lambda _name: "/usr/bin/gemini")
    return calls


def test_uses_cli_login_and_read_only_flags(monkeypatch, capsys):
    calls = fake_runs(monkeypatch, [(0, OK)])
    assert so.main(["check this", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"response": "fine", "models": ["gemini-x"], "auth": "cli-login"}
    cmd = calls[0]["cmd"]
    assert cmd[cmd.index("--approval-mode") + 1] == "default" and "yolo" not in cmd
    assert cmd[cmd.index("-p") + 1].startswith(so.READ_ONLY_NOTE)


def test_login_needed_without_fallback_exits_4(monkeypatch, capsys):
    calls = fake_runs(monkeypatch, [(so.LOGIN_NEEDED, "")])
    assert so.main(["q"]) == 4
    assert len(calls) == 1 and "NO_BROWSER=true" not in capsys.readouterr().out


def test_fallback_needs_a_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    fake_runs(monkeypatch, [(so.LOGIN_NEEDED, "")])
    assert so.main(["q", "--api-key-fallback"]) == 4


def test_fallback_runs_once_in_an_isolated_api_key_home(monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "test-not-a-key")
    calls = fake_runs(monkeypatch, [(so.LOGIN_NEEDED, ""), (0, OK)])
    assert so.main(["q", "--api-key-fallback", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["auth"] == "api-key"
    env = calls[1]["env"]
    assert env["HOME"] == env["USERPROFILE"] and env["HOME"] != calls[0]["env"].get("HOME")


def test_api_key_env_writes_settings(tmp_path):
    env = so.api_key_env({"PATH": "/bin"}, str(tmp_path))
    settings = json.loads((tmp_path / ".gemini" / "settings.json").read_text())
    assert settings["security"]["auth"]["selectedType"] == "gemini-api-key"
    assert env["PATH"] == "/bin" and env["HOME"] == str(tmp_path)


def test_missing_cli_exits_2(monkeypatch):
    monkeypatch.setattr(so.shutil, "which", lambda _name: None)
    assert so.main(["q"]) == 2


def test_cli_error_reports_tail_without_stack(monkeypatch, capsys):
    fake_runs(monkeypatch, [(1, "")])
    assert so.main(["q"]) == 1
    err = capsys.readouterr().err
    assert "login needed" in err and "at x" not in err


def test_plain_text_output_is_kept():
    assert so.parse("not json\n") == {"response": "not json", "models": []}


def test_login_path_never_passes_an_api_key(monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "test-not-a-key")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-not-a-key")
    calls = fake_runs(monkeypatch, [(0, OK)])
    assert so.main(["q"]) == 0
    assert not set(so.KEY_VARS) & set(calls[0]["env"])


def test_defaults_to_neon_and_honors_an_override(monkeypatch, capsys):
    monkeypatch.delenv("GEMINI_CLI_MODEL", raising=False)
    calls = fake_runs(monkeypatch, [(0, OK), (0, OK)])
    assert so.main(["check this"]) == 0
    assert calls[0]["cmd"][calls[0]["cmd"].index("-m") + 1] == "gemini-4-neon"
    assert so.main(["check this", "--model", "other-model"]) == 0
    assert calls[1]["cmd"][calls[1]["cmd"].index("-m") + 1] == "other-model"
