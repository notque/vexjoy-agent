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


def sub(cmd: list[str]) -> str:
    """The subcommand, after the global flags (--auth=..., --config PATH)."""
    rest = cmd[2:]
    if rest[:1] == ["--config"]:
        rest = rest[2:]
    return rest[0]


def status_line(exit_code=None, new="", size=None, count=None) -> str:
    size = len(new.encode()) if size is None else size
    st = {"exit": exit_code, "size": size, "read": len(new.encode()), "new": new, "count": count}
    return "COLAB_JOB_STATUS " + json.dumps(st)


def fake_colab(monkeypatch, balances=(100.0, 97.5), exec_rc=0, sessions_after="No active sessions found", polls=()):
    """Mock `colab`. *polls* scripts the detached status replies in order: a str is the
    exec stdout, None is a dropped poll (local timeout)."""
    calls: list[list[str]] = []
    state = {"usage": 0, "poll": 0}

    def run(cmd, timeout=None, capture=True):
        calls.append(cmd)
        name = sub(cmd)
        out = ""
        rc = 0
        if name == "usage":
            b = balances[min(state["usage"], len(balances) - 1)]
            state["usage"] += 1
            out = USAGE.format(b=b, r="2.00", a=0)
        elif name == "exec":
            src = Path(cmd[cmd.index("-f") + 1]).read_text()
            if "COLAB_JOB_LAUNCHED" in src:
                out = "COLAB_JOB_LAUNCHED\n"
            elif "COLAB_JOB_STATUS" in src:
                reply = polls[min(state["poll"], len(polls) - 1)]
                state["poll"] += 1
                if reply is None:
                    raise subprocess.TimeoutExpired(cmd, timeout)
                out = reply
            else:
                rc = exec_rc
        elif name == "sessions":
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
         "--download", f"/content/o.tgz={tmp_path / 'o.tgz'}", "--report", str(rep), "--no-detach"]
    )  # fmt: skip
    assert rc == 0
    subs = [sub(c) for c in calls if sub(c) != "usage"]
    assert subs == ["new", "upload", "exec", "download", "stop", "sessions"]
    assert all(c[1] == "--auth=adc" for c in calls)
    assert calls[1][-2:] == ["--gpu", "L4"]
    r = json.loads(rep.read_text())
    assert r["units_used"] == 2.5 and r["session_left_running"] is False


def test_job_failure_still_stops_and_returns_1(monkeypatch, tmp_path):
    calls = fake_colab(monkeypatch, exec_rc=7)
    assert cj.main([str(job(tmp_path)), "--yes", "--session", "s2", "--no-detach"]) == 1
    assert ["colab", "--auth=adc", "--config", cj.session_config("s2"), "stop", "-s", "s2"] in calls


def test_session_left_running_exits_6(monkeypatch, tmp_path):
    fake_colab(monkeypatch, sessions_after="s3  L4  RUNNING")
    assert cj.main([str(job(tmp_path)), "--yes", "--session", "s3", "--no-detach"]) == 6


def test_job_args_follow_double_dash(monkeypatch, tmp_path):
    fake_colab(monkeypatch)
    seen = {}
    real = cj.wrapped_source

    def spy(script, args, joins=None):
        seen["args"] = args
        return real(script, args, joins)

    monkeypatch.setattr(cj, "wrapped_source", spy)
    assert cj.main([str(job(tmp_path)), "--yes", "--no-detach", "--", "--holdout", "A title", "--epochs", "3"]) == 0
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
        if sub(cmd) == "new" and tries["n"] < 2:
            tries["n"] += 1
            return subprocess.CompletedProcess(cmd, 1, "", "Backend returned HTTP 503 while allocating L4.")
        return real(cmd, timeout, capture)

    monkeypatch.setattr(cj, "run", run)
    assert cj.main([str(job(tmp_path)), "--gpu", "L4", "--yes", "--session", "s4", "--no-detach"]) == 0
    assert tries["n"] == 2 and [sub(c) for c in calls].count("new") == 1
    assert not list((tmp_path / "ledger").glob("*.json"))


def test_ledger_and_cleanup_stop_a_leftover(monkeypatch, tmp_path):
    monkeypatch.setattr(cj, "LEDGER", tmp_path / "ledger")
    calls = fake_colab(monkeypatch)
    cj.ledger_add("orphan1", {"gpu": "L4"})  # an entry from before per-session configs
    cfg = cj.session_config("orphan2")
    cj.ledger_add("orphan2", {"gpu": "L4", "config": cfg})
    assert cj.main(["--cleanup"]) == 0
    assert ["colab", "--auth=adc", "stop", "-s", "orphan1"] in calls
    assert ["colab", "--auth=adc", "--config", cfg, "stop", "-s", "orphan2"] in calls
    assert ["colab", "--auth=adc", "--config", cfg, "sessions"] in calls
    assert not list((tmp_path / "ledger").glob("*.json"))


def test_cleanup_reports_a_session_still_listed(monkeypatch, tmp_path):
    fake_colab(monkeypatch, sessions_after="orphan3  L4  RUNNING")
    cj.ledger_add("orphan3", {"gpu": "L4", "config": cj.session_config("orphan3")})
    assert cj.main(["--cleanup"]) == 6
    assert (cj.LEDGER / "orphan3.json").exists()


# --- per-session CLI state ---


def test_every_session_call_passes_its_own_config(monkeypatch, tmp_path):
    calls = fake_colab(monkeypatch, polls=[status_line("0")])
    assert cj.main([str(job(tmp_path)), "--gpu", "L4", "--yes", "--session", "s5", "--max-minutes", "60"]) == 0
    cfg = cj.session_config("s5")
    assert cfg.startswith(str(cj.LEDGER / "cli"))  # never matched by the ledger's *.json glob
    session_calls = [c for c in calls if sub(c) != "usage"]
    assert session_calls and all(c[2:4] == ["--config", cfg] for c in session_calls)
    assert not Path(cfg).exists() and not list(cj.LEDGER.glob("*.json"))


# --- allocation refused ---


@pytest.mark.parametrize(
    "err",
    [
        "Backend returned HTTP 503 while allocating H100.",
        "Assignment failed (assign failed). This can mean too many active sessions, or a temporary usage or "
        "capacity limit.",
    ],
)
def test_refused_allocation_exits_4_and_still_stops(monkeypatch, tmp_path, err):
    calls = fake_colab(monkeypatch)
    real = cj.run

    def run(cmd, timeout=None, capture=True):
        if sub(cmd) == "new":
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 1, "", err)
        return real(cmd, timeout, capture)

    monkeypatch.setattr(cj, "run", run)
    rep = tmp_path / "r.json"
    assert cj.main([str(job(tmp_path)), "--gpu", "H100", "--yes", "--session", "s6", "--retries", "2",
                    "--report", str(rep)]) == 4  # fmt: skip
    subs = [sub(c) for c in calls if sub(c) != "usage"]
    assert subs == ["new", "new", "new", "stop", "sessions"]
    assert json.loads(rep.read_text())["job_exit"] == "allocation_refused"


def test_other_new_failure_exits_1_without_retry(monkeypatch, tmp_path):
    calls = fake_colab(monkeypatch)
    real = cj.run

    def run(cmd, timeout=None, capture=True):
        if sub(cmd) == "new":
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 1, "", "HTTP 401 Unauthorized")
        return real(cmd, timeout, capture)

    monkeypatch.setattr(cj, "run", run)
    assert cj.main([str(job(tmp_path)), "--gpu", "L4", "--yes", "--session", "s7"]) == 1
    assert [sub(c) for c in calls].count("new") == 1


# --- detached mode ---


def test_long_jobs_detach_by_default_and_short_ones_attach(monkeypatch, tmp_path, capsys):
    fake_colab(monkeypatch)
    assert cj.main([str(job(tmp_path)), "--gpu", "L4"]) == 3  # default --max-minutes 90
    assert json.loads(capsys.readouterr().out)["mode"] == "detach"
    assert cj.main([str(job(tmp_path)), "--gpu", "L4", "--max-minutes", "15"]) == 3
    assert json.loads(capsys.readouterr().out)["mode"] == "attach"
    assert cj.main([str(job(tmp_path)), "--gpu", "L4", "--no-detach"]) == 3
    assert json.loads(capsys.readouterr().out)["mode"] == "attach"


def test_detached_job_uploads_launches_polls_and_downloads(monkeypatch, tmp_path, capsys):
    polls = [status_line(None, "loading model\n", count=0), status_line(None, "item 1\n", size=21, count=1),
             status_line("0", "done\n", size=26, count=2)]  # fmt: skip
    calls = fake_colab(monkeypatch, polls=polls)
    rep = tmp_path / "r.json"
    rc = cj.main([str(job(tmp_path)), "--gpu", "A100", "--yes", "--session", "d1", "--report", str(rep),
                  "--download", f"/content/out.tgz={tmp_path / 'out.tgz'}", "--progress-glob", "/content/out/*"])  # fmt: skip
    assert rc == 0
    subs = [sub(c) for c in calls if sub(c) != "usage"]
    assert subs == ["new", "upload", "exec", "exec", "exec", "exec", "download", "stop", "sessions"]
    assert next(c for c in calls if sub(c) == "upload")[-1] == cj.VM_JOB
    assert all("--timeout" in c and c[c.index("--timeout") + 1] != "0" for c in calls if sub(c) == "exec")
    assert capsys.readouterr().out == "loading model\nitem 1\ndone\n"
    r = json.loads(rep.read_text())
    assert r["mode"] == "detach" and r["job_exit"] == 0 and r["progress_count"] == 2


def test_detached_poll_offsets_advance(monkeypatch, tmp_path):
    fake_colab(monkeypatch, polls=[status_line(None, "abc"), status_line("0", "de", size=5)])
    srcs = []
    real = cj.status_source
    monkeypatch.setattr(cj, "status_source", lambda off, g="": srcs.append(off) or real(off, g))
    assert cj.main([str(job(tmp_path)), "--yes", "--session", "d2"]) == 0
    assert srcs == [0, 3]


def test_missed_polls_are_tolerated_then_recover(monkeypatch, tmp_path):
    calls = fake_colab(monkeypatch, polls=[None, "", None, status_line("0")])
    assert cj.main([str(job(tmp_path)), "--yes", "--session", "d3"]) == 0
    assert [sub(c) for c in calls].count("exec") == 5  # launch + 4 polls


def test_vm_lost_after_max_misses_returns_1_skips_downloads_and_stops(monkeypatch, tmp_path):
    calls = fake_colab(monkeypatch, polls=[None])
    rep = tmp_path / "r.json"
    rc = cj.main([str(job(tmp_path)), "--yes", "--session", "d4", "--max-misses", "3", "--report", str(rep),
                  "--download", f"/content/out.tgz={tmp_path / 'out.tgz'}"])  # fmt: skip
    assert rc == 1
    subs = [sub(c) for c in calls if sub(c) != "usage"]
    assert subs.count("exec") == 4 and "download" not in subs and subs[-2:] == ["stop", "sessions"]
    assert json.loads(rep.read_text())["job_exit"] == "lost"


def test_detached_job_failure_returns_1(monkeypatch, tmp_path):
    fake_colab(monkeypatch, polls=[status_line("3", "Traceback\n")])
    rep = tmp_path / "r.json"
    assert cj.main([str(job(tmp_path)), "--yes", "--session", "d5", "--report", str(rep)]) == 1
    assert json.loads(rep.read_text())["job_exit"] == 3


def test_launch_failure_returns_1_and_stops(monkeypatch, tmp_path):
    calls = fake_colab(monkeypatch)
    real = cj.run

    def run(cmd, timeout=None, capture=True):
        if sub(cmd) == "exec":
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 1, "", "Connection was lost.")
        return real(cmd, timeout, capture)

    monkeypatch.setattr(cj, "run", run)
    assert cj.main([str(job(tmp_path)), "--yes", "--session", "d6"]) == 1
    assert [sub(c) for c in calls if sub(c) != "usage"][-2:] == ["stop", "sessions"]


def test_launcher_and_status_scripts_work_locally(monkeypatch, tmp_path):
    """Run the real VM-side sources against a local folder: the job outlives the launcher."""
    monkeypatch.setattr(cj, "VM_JOB", (tmp_path / "colab_job.py").as_posix())  # VM paths are POSIX
    monkeypatch.setattr(cj, "VM_LOG", (tmp_path / "colab_job.log").as_posix())
    monkeypatch.setattr(cj, "VM_EXIT", (tmp_path / "colab_job.exit").as_posix())
    (tmp_path / "out").mkdir()
    Path(cj.VM_JOB).write_text("import sys, pathlib\nprint('hello')\npathlib.Path(sys.argv[0]).with_name('out')"
                               ".joinpath('a.png').write_text('x')\nsys.exit(5)\n")  # fmt: skip
    launched = subprocess.run([sys.executable, "-c", cj.launch_source()], capture_output=True, text=True, timeout=30)
    assert "COLAB_JOB_LAUNCHED" in launched.stdout
    import time as _t

    for _ in range(100):
        if Path(cj.VM_EXIT).exists() and Path(cj.VM_EXIT).read_text().strip():
            break
        _t.sleep(0.1)
    src = cj.status_source(0, (tmp_path / "out" / "*.png").as_posix())
    out = subprocess.run([sys.executable, "-c", src], capture_output=True, text=True, timeout=30).stdout
    st = json.loads(out.removeprefix("COLAB_JOB_STATUS "))
    assert st["exit"] == "5" and st["new"].replace("\r\n", "\n") == "hello\n" and st["count"] == 1


def test_launcher_cds_into_the_posix_vm_folder_on_any_os():
    """Path(VM_JOB).parent on Windows gave "\\content", so `cd` failed and every detached job died at once."""
    assert f"cd {cj.VM_JOB.rsplit('/', 1)[0]} &&" in cj.launch_source()
    assert cj.VM_JOB.startswith("/content/") and "\\" not in cj.launch_source().split("_cmd", 1)[1].split("\n")[0]


def test_git_bash_rewritten_vm_paths_are_repaired(capsys):
    ups = cj.pairs(["a.tgz=C:/Program Files/Git/content/a.tgz", "b=/content/b"], "--upload")
    downs = cj.pairs([r"C:\Program Files\Git\content\out\p.tgz=p.tgz"], "--download")
    assert ups == [("a.tgz", "/content/a.tgz"), ("b", "/content/b")]
    assert downs == [("/content/out/p.tgz", "p.tgz")]
    assert "MSYS_NO_PATHCONV" in capsys.readouterr().err


def test_other_windows_vm_paths_are_refused():
    with pytest.raises(ValueError, match="Windows path"):
        cj.pairs(["a=D:/data/a"], "--upload")


def test_upload_server_error_is_retried(monkeypatch, tmp_path):
    calls = fake_colab(monkeypatch)
    real = cj.run
    fails = {"n": 2}

    def run(cmd, timeout=None, capture=True):
        if sub(cmd) == "upload" and fails["n"]:
            fails["n"] -= 1
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 1, "", "Upload failed: 500 Server Error")
        return real(cmd, timeout, capture)

    monkeypatch.setattr(cj, "run", run)
    data = tmp_path / "d.bin"
    data.write_bytes(b"x")
    assert cj.main([str(job(tmp_path)), "--yes", "--no-detach", "--upload", f"{data}=/content/d.bin"]) == 0
    assert [sub(c) for c in calls].count("upload") == 3


def test_upload_gives_up_after_four_attempts_and_stops(monkeypatch, tmp_path):
    calls = fake_colab(monkeypatch)
    real = cj.run

    def run(cmd, timeout=None, capture=True):
        if sub(cmd) == "upload":
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 1, "", "Upload failed: 500 Server Error")
        return real(cmd, timeout, capture)

    monkeypatch.setattr(cj, "run", run)
    data = tmp_path / "d.bin"
    data.write_bytes(b"x")
    assert cj.main([str(job(tmp_path)), "--yes", "--no-detach", "--upload", f"{data}=/content/d.bin"]) == 1
    subs = [sub(c) for c in calls if sub(c) != "usage"]
    assert subs.count("upload") == 4 and subs[-2:] == ["stop", "sessions"]


def test_child_output_with_emoji_decodes_as_utf8():
    """Ultralytics logs emoji; on a cp1252 console the CLI and this script crashed on them."""
    res = cj.run([sys.executable, "-c", "print('\\U0001f680 ok')"])
    assert res.returncode == 0 and res.stdout.strip() == "\U0001f680 ok"
