"""Offline tests for skills/meta/google-ultra/scripts/colab_job.py. No VM is started."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "skills" / "meta" / "google-ultra" / "scripts" / "colab_job.py"
spec = importlib.util.spec_from_file_location("colab_job", SCRIPT)
cj = importlib.util.module_from_spec(spec)
sys.modules["colab_job"] = cj
spec.loader.exec_module(cj)

import pytest


@pytest.fixture(autouse=True)
def _ledger(monkeypatch, tmp_path):
    monkeypatch.setattr(cj, "LEDGER", tmp_path / "ledger-auto")


USAGE = "Current balance: {b} compute units\nUsage rate: {r}/hr\nActive assignments: {a}\n"


def fake_colab(monkeypatch, balances=(100.0, 97.5), exec_rc=0, sessions_after="No active sessions found"):
    calls: list[list[str]] = []
    state = {"usage": 0}

    def run(cmd, timeout=None, capture=True):
        calls.append(cmd)
        sub = cmd[2]
        out = ""
        rc = 0
        if sub == "usage":
            b = balances[min(state["usage"], len(balances) - 1)]
            state["usage"] += 1
            out = USAGE.format(b=b, r="2.00", a=0)
        elif sub == "exec":
            rc = exec_rc
        elif sub == "sessions":
            out = sessions_after
        return subprocess.CompletedProcess(cmd, rc, out, "")

    monkeypatch.setattr(cj, "run", run)
    monkeypatch.setattr(cj.shutil, "which", lambda _n: "/usr/bin/colab")
    monkeypatch.setattr(cj.time, "sleep", lambda _s: None)
    return calls


def job(tmp_path) -> Path:
    p = tmp_path / "job.py"
    p.write_text("print('hi')\n")
    return p


def test_parse_usage():
    assert cj.parse_usage(USAGE.format(b="3078.00", r="1.96", a=1)) == {
        "balance": 3078.0,
        "rate_per_hour": 1.96,
        "active": 1.0,
    }


def test_without_yes_prints_plan_and_starts_nothing(monkeypatch, tmp_path, capsys):
    calls = fake_colab(monkeypatch)
    assert cj.main([str(job(tmp_path)), "--gpu", "l4"]) == 3
    assert json.loads(capsys.readouterr().out)["gpu"] == "L4"
    assert calls == []


def test_unknown_gpu_is_refused_before_any_call(monkeypatch, tmp_path):
    calls = fake_colab(monkeypatch)
    assert cj.main([str(job(tmp_path)), "--gpu", "V100", "--yes"]) == 2
    assert calls == []


def test_full_lifecycle_measures_units_and_always_stops(monkeypatch, tmp_path):
    calls = fake_colab(monkeypatch)
    up = tmp_path / "data.jsonl"
    up.write_text("{}\n")
    rep = tmp_path / "r.json"
    rc = cj.main(
        [str(job(tmp_path)), "--gpu", "L4", "--yes", "--session", "s1", "--upload", f"{up}=/content/d.jsonl",
         "--download", f"/content/o.tgz={tmp_path / 'o.tgz'}", "--report", str(rep)]
    )  # fmt: skip
    assert rc == 0
    subs = [c[2] for c in calls if c[2] != "usage"]
    assert subs == ["new", "upload", "exec", "download", "stop", "sessions"]
    assert all(c[1] == "--auth=adc" for c in calls)
    assert calls[1][5:7] == ["--gpu", "L4"]
    r = json.loads(rep.read_text())
    assert r["units_used"] == 2.5 and r["session_left_running"] is False


def test_job_failure_still_stops_and_returns_1(monkeypatch, tmp_path):
    calls = fake_colab(monkeypatch, exec_rc=7)
    assert cj.main([str(job(tmp_path)), "--yes", "--session", "s2"]) == 1
    assert ["colab", "--auth=adc", "stop", "-s", "s2"] in calls


def test_session_left_running_exits_6(monkeypatch, tmp_path):
    fake_colab(monkeypatch, sessions_after="s3  L4  RUNNING")
    assert cj.main([str(job(tmp_path)), "--yes", "--session", "s3"]) == 6


def test_job_args_follow_double_dash(monkeypatch, tmp_path):
    fake_colab(monkeypatch)
    seen = {}
    real = cj.wrapped_source

    def spy(script, args, joins=None):
        seen["args"] = args
        return real(script, args, joins)

    monkeypatch.setattr(cj, "wrapped_source", spy)
    assert cj.main([str(job(tmp_path)), "--yes", "--", "--holdout", "A title", "--epochs", "3"]) == 0
    assert seen["args"] == ["--holdout", "A title", "--epochs", "3"]


def test_job_source_gets_argv(tmp_path):
    src = cj.wrapped_source(job(tmp_path), ["--epochs", "two words"])
    line = src.splitlines()[1]
    assert line.startswith("_s.argv = ")
    assert json.loads(line.removeprefix("_s.argv = ")) == ["job.py", "--epochs", "two words"]
    assert src.endswith("print('hi')\n")


def test_large_upload_is_split_and_rejoined(monkeypatch, tmp_path):
    monkeypatch.setattr(cj, "CHUNK_BYTES", 10)
    big = tmp_path / "adapter.tgz"
    big.write_bytes(bytes(range(25)))
    pieces = cj.split_file(big, "/content/a.tgz", tmp_path)
    assert [r for _, r in pieces] == ["/content/a.tgz.part000", "/content/a.tgz.part001", "/content/a.tgz.part002"]
    assert b"".join(Path(p).read_bytes() for p, _ in pieces) == big.read_bytes()
    vm = tmp_path / "vm"
    vm.mkdir()
    for p, r in pieces:
        (vm / Path(r).name).write_bytes(Path(p).read_bytes())
    joins = {str(vm / "a.tgz"): [str(vm / Path(r).name) for _, r in pieces]}
    script = tmp_path / "noop.py"
    script.write_text("")
    src = cj.wrapped_source(script, [], joins).replace("import sys as _s\n_s.argv", "_argv")
    exec(src, {})
    assert (vm / "a.tgz").read_bytes() == big.read_bytes()
    assert sorted(x.name for x in vm.iterdir()) == ["a.tgz"]


def test_scrub_removes_urls():
    msg = "Upload failed: 400 Bad Request for url: https://x.colab.dev/api?colab-runtime-proxy-token=abc"
    assert cj.scrub(msg) == "Upload failed: 400 Bad Request for url: <url>"


def test_busy_gpu_is_retried_then_runs(monkeypatch, tmp_path):
    monkeypatch.setattr(cj, "LEDGER", tmp_path / "ledger")
    calls = fake_colab(monkeypatch)
    real = cj.run
    tries = {"n": 0}

    def run(cmd, timeout=None, capture=True):
        if cmd[2] == "new" and tries["n"] < 2:
            tries["n"] += 1
            return subprocess.CompletedProcess(cmd, 1, "", "Backend returned HTTP 503 while allocating L4.")
        return real(cmd, timeout, capture)

    monkeypatch.setattr(cj, "run", run)
    assert cj.main([str(job(tmp_path)), "--gpu", "L4", "--yes", "--session", "s4"]) == 0
    assert tries["n"] == 2 and [c[2] for c in calls].count("new") == 1
    assert not list((tmp_path / "ledger").glob("*.json"))


def test_ledger_and_cleanup_stop_a_leftover(monkeypatch, tmp_path):
    monkeypatch.setattr(cj, "LEDGER", tmp_path / "ledger")
    calls = fake_colab(monkeypatch)
    cj.ledger_add("orphan1", {"gpu": "L4"})
    assert cj.main(["--cleanup"]) == 0
    assert ["colab", "--auth=adc", "stop", "-s", "orphan1"] in calls
    assert not list((tmp_path / "ledger").glob("*.json"))
