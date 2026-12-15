"""Tests for scripts/pr_body_region.py and the scripts/receipts.py CLI."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


region = _load("pr_body_region", "pr_body_region.py")


def test_merge_keeps_human_text():
    current = "Reviewer note: see ticket.\n\n" + region.wrap("old summary") + "\nHuman footer.\n"
    out = region.merge(current, "new summary")
    assert out.startswith("Reviewer note: see ticket.\n\n")
    assert out.endswith("\nHuman footer.\n")
    assert "new summary" in out and "old summary" not in out


def test_merge_accepts_wrapped_new_text():
    out = region.merge(region.wrap("a"), region.wrap("b"))
    assert out.count(region.END) == 1 and "\nb\n" in out


@pytest.mark.parametrize("current", ["no markers here", region.wrap("a") + region.wrap("b"), region.END + region.BEGIN])
def test_merge_refuses_unsafe_bodies(current):
    with pytest.raises(ValueError):
        region.merge(current, "x")


def test_receipts_cli_run_and_status(tmp_path):
    repo = tmp_path / "proj"
    repo.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True)
    (repo / "a.py").write_text("x = 1\n")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "commit.gpgsign=false", "commit", "-qm", "i"], check=True)
    env = {
        **os.environ,
        "HOME": str(tmp_path / "home"),
        "USERPROFILE": str(tmp_path / "home"),
        "VEXJOY_SESSION_ID": "cli1",
    }
    cli = [sys.executable, str(REPO / "scripts" / "receipts.py")]
    run = subprocess.run(
        [*cli, "run", "--", sys.executable, "-c", "print('3 passed in 0.1s')", "pytest"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0
    # the argv above is not a pytest invocation, so nothing is recorded
    assert "recorded" not in run.stderr
    status = subprocess.run([*cli, "status"], cwd=repo, env=env, capture_output=True, text=True)
    assert status.stdout.strip() == "no receipts for this session and repo"
    (tmp_path / "body.md").write_text(f"Moved {tmp_path}/home/x into place.")
    check = subprocess.run(
        [*cli, "check-text", str(tmp_path / "body.md")], cwd=repo, env=env, capture_output=True, text=True
    )
    assert check.returncode == 1 and "leak:" in check.stdout
