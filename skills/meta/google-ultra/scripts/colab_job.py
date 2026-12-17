#!/usr/bin/env python3
"""Run one Python job on a Colab GPU and report the compute units it used.

Uses the Colab CLI (`colab`, Google's google-colab-cli) on the Ultra plan's
compute units. Lifecycle: check balance, `new`, `upload`, run the job, `download`,
and `stop` in a finally block, then confirm no session is left running and
measure units spent. Stdlib only; Linux, macOS, and Windows (the `colab` CLI
installs with pip there too; under Git Bash, VM paths rewritten to
C:/Program Files/Git/... are repaired).

Jobs with --max-minutes over 20 run detached by default: the job starts in its own
process on the VM, writing /content/colab_job.txt and /content/colab_job.exit, and
short `colab exec` polls stream the log and read the exit code. A dropped exec
connection then no longer stops the job. --no-detach runs one blocking exec instead.
Every session call passes its own `--config` state file, so parallel runs never
share ~/.config/colab-cli/sessions.json.

Usage:
  colab_job.py job.py --gpu L4 --yes [--upload LOCAL=REMOTE ...]
               [--download REMOTE=LOCAL ...] [--max-minutes 90] [--report r.json] [-- JOB ARGS ...]
  colab_job.py job.py --gpu L4            # plan only: prints what would run, exits 3
  colab_job.py --cleanup                  # stop sessions a killed run left behind
Exit codes: 0 ok, 1 job or CLI error (or the VM stopped answering polls), 2 colab
missing or bad input, 3 needs --yes, 4 allocation refused (no capacity or a session
limit; nothing spent), 6 a session was still active after stop (check `colab sessions`).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path, PurePosixPath

CHUNK_BYTES = 40 * 1024 * 1024  # Colab's upload API rejects files somewhere between 50 and 100 MB
GPUS = ("T4", "L4", "G4", "A100", "H100")
LEDGER = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "colab-jobs"
# `colab new` failures that mean no capacity or a session limit, not a bad job; about 0 units spent
REFUSED = ("HTTP 503 while allocating", "too many active sessions", "temporary usage or capacity limit")
DETACH_OVER_MINUTES = 20  # jobs longer than this run detached unless --no-detach
# Non-.py names: `colab download` hands a .py file back as notebook JSON, so a job copied off the
# VM for debugging was unreadable. python runs the .src file all the same.
VM_JOB, VM_LOG, VM_EXIT = "/content/colab_job.src", "/content/colab_job.txt", "/content/colab_job.exit"
LOG_CHUNK = 256 * 1024  # most log bytes one poll returns
_NUM = r"([0-9]+(?:\.[0-9]+)?)"


def colab_cmd(auth: str, *args: str, config: str | None = None) -> list[str]:
    """A `colab` argv; *config* is the session's own state file (global `--config`)."""
    return ["colab", f"--auth={auth}", *(["--config", config] if config else []), *args]


def run(cmd: list[str], timeout: float | None = None, capture: bool = True) -> subprocess.CompletedProcess:
    # UTF-8 both ways: job logs carry emoji (Ultralytics prints them), and on Windows the default
    # code page made the colab CLI and this script die with UnicodeEncodeError mid-job.
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    return subprocess.run(cmd, capture_output=capture, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, check=False, env=env)  # fmt: skip


def try_run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess:
    """run(), with a local timeout reported as exit 124 instead of raised."""
    try:
        return run(cmd, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", "local timeout")


def refused(res: subprocess.CompletedProcess) -> bool:
    text = (res.stderr or "") + (res.stdout or "")
    return any(r in text for r in REFUSED)


def session_config(session: str) -> str:
    """Per-session CLI state file. A subfolder, so cleanup's LEDGER/*.json glob never sees it."""
    return str(LEDGER / "cli" / f"{session}.json")


def parse_usage(text: str) -> dict:
    def grab(pattern: str) -> float | None:
        m = re.search(pattern, text)
        return float(m.group(1)) if m else None

    return {
        "balance": grab(r"Current balance:\s*" + _NUM),
        "rate_per_hour": grab(r"Usage rate:\s*" + _NUM),
        "active": grab(r"Active assignments:\s*" + _NUM),
    }


def usage(auth: str) -> dict:
    return parse_usage(run(colab_cmd(auth, "usage"), timeout=120).stdout)


def msys_roots() -> list[str]:
    """Folders Git Bash maps `/` to (lowercase, forward slashes), for undoing its path rewrite."""
    roots = {"c:/program files/git"}
    sh = shutil.which("sh")
    if sh and Path(sh).parent.name.lower() == "bin" and Path(sh).parent.parent.name.lower() == "usr":
        roots.add(str(Path(sh).parents[2]).replace("\\", "/").lower())
    return sorted(roots, key=len, reverse=True)


def vm_path(path: str, flag: str) -> str:
    """A VM-side path, undoing Git Bash's rewrite of /content/x into C:/Program Files/Git/content/x.

    Git Bash converts POSIX-looking arguments for Windows programs, including the part after `=`,
    so `--upload a=/content/a` reached the VM as a Windows path and the job never found its data.
    """
    if not re.match(r"^[A-Za-z]:", path):
        return path
    norm = path.replace("\\", "/")
    for root in msys_roots():
        if norm.lower().startswith(root + "/"):
            fixed = norm[len(root) :]
            print(f"note: {flag} path {path!r} was rewritten by Git Bash; using {fixed!r} "
                  "(set MSYS_NO_PATHCONV=1 to stop the rewrite)", file=sys.stderr)  # fmt: skip
            return fixed
    raise ValueError(f"{flag} VM path {path!r} is a Windows path; VM paths look like /content/x "
                     "(under Git Bash, set MSYS_NO_PATHCONV=1)")  # fmt: skip


def pairs(items: list[str], flag: str) -> list[tuple[str, str]]:
    """SRC=DEST pairs; the VM side (DEST of --upload, SRC of --download) must be a POSIX path."""
    out = []
    for item in items:
        a, sep, b = item.partition("=")
        if not sep or not a or not b:
            raise ValueError(f"{flag} takes SRC=DEST, got {item!r}")
        out.append((a, vm_path(b, flag)) if flag == "--upload" else (vm_path(a, flag), b))
    return out


def wrapped_source(script: Path, args: list[str], joins: dict[str, list[str]] | None = None) -> str:
    """The job's source with sys.argv set, since `colab exec` passes no arguments.

    *joins* maps a remote path to the chunk paths uploaded for it; the header rebuilds
    each file on the VM and deletes its chunks before the job starts.
    """
    header = f"import sys as _s\n_s.argv = {json.dumps([script.name, *args])}\n"
    if joins:
        header += (
            f"import os as _o\nfor _dst, _parts in {json.dumps(joins)}.items():\n"
            "    with open(_dst, 'wb') as _w:\n"
            "        for _p in _parts:\n"
            "            with open(_p, 'rb') as _r:\n"
            "                _w.write(_r.read())\n"
            "            _o.remove(_p)\n"
        )
    return header + script.read_text(encoding="utf-8")


def split_file(local: Path, remote: str, tmp: Path) -> list[tuple[str, str]]:
    """(local chunk, remote chunk) pairs for a file over CHUNK_BYTES; [(local, remote)] otherwise."""
    if local.stat().st_size <= CHUNK_BYTES:
        return [(str(local), remote)]
    pairs_out = []
    with local.open("rb") as fh:
        n = 0
        while chunk := fh.read(CHUNK_BYTES):
            part = tmp / f"{local.name}.part{n:03d}"
            part.write_bytes(chunk)
            pairs_out.append((str(part), f"{remote}.part{n:03d}"))
            n += 1
    return pairs_out


def scrub(text: str) -> str:
    """CLI error text without URLs, which can carry a runtime proxy token."""
    return re.sub(r"https?://\S+", "<url>", text).strip()


def ledger_add(session: str, plan: dict) -> None:
    """Record a live session, so --cleanup can stop it if this process is killed."""
    LEDGER.mkdir(parents=True, exist_ok=True)
    (LEDGER / f"{session}.json").write_text(json.dumps({**plan, "started": time.time()}))


def ledger_remove(session: str) -> None:
    (LEDGER / f"{session}.json").unlink(missing_ok=True)


def still_listed(auth: str, session: str, config: str | None) -> bool:
    """True when `colab sessions` still names *session*. Pass the session's config: sessions
    with no local record are listed as `[?]`, not by name."""
    return session in (try_run(colab_cmd(auth, "sessions", config=config), timeout=120).stdout or "")


def cleanup(auth: str) -> int:
    """Stop every session a run recorded and did not clear; 0 when none remain."""
    entries = sorted(LEDGER.glob("*.json")) if LEDGER.is_dir() else []
    still = []
    for path in entries:
        name = path.stem
        try:
            config = json.loads(path.read_text()).get("config")
        except (OSError, ValueError):
            config = None  # entries from older runs used the default state file
        try_run(colab_cmd(auth, "stop", "-s", name, config=config), timeout=300)
        print(f"stopped {name}", file=sys.stderr)
        if still_listed(auth, name, config):
            still.append(name)
        else:
            ledger_remove(name)
            if config:
                Path(config).unlink(missing_ok=True)
    names = [p.stem for p in entries]
    print(json.dumps({"stopped": [n for n in names if n not in still], "still_running": still}))
    return 6 if still else 0


def sample_rates(auth: str, stop: threading.Event, rates: list[float], every: float) -> None:
    while not stop.wait(every):
        rate = usage(auth).get("rate_per_hour")
        if rate is not None:
            rates.append(rate)


def launch_source() -> str:
    """VM-side launcher: start the job in its own session, so it outlives the exec connection."""
    # PurePosixPath: Path() on Windows gave "\\content", so cd failed and every detached job died.
    workdir = str(PurePosixPath(VM_JOB).parent)
    return f"""import shlex, subprocess, sys
_cmd = ("cd {workdir} && rm -f {VM_EXIT} && " + shlex.quote(sys.executable)
        + " -u {VM_JOB} > {VM_LOG} 2>&1; echo $? > {VM_EXIT}")
subprocess.Popen(["bash", "-c", _cmd], start_new_session=True,
                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print("COLAB_JOB_LAUNCHED")
"""


def status_source(offset: int, progress_glob: str = "") -> str:
    """VM-side poll: exit code (None while running), log size, new log bytes from *offset*, progress count."""
    return f"""import glob, json, os
_e = (open({VM_EXIT!r}).read().strip() or None) if os.path.exists({VM_EXIT!r}) else None
_size = os.path.getsize({VM_LOG!r}) if os.path.exists({VM_LOG!r}) else 0
_new = b""
if _size > {offset}:
    with open({VM_LOG!r}, "rb") as _f:
        _f.seek({offset})
        _new = _f.read({LOG_CHUNK})
_pat = {progress_glob!r}
print("COLAB_JOB_STATUS " + json.dumps({{"exit": _e, "size": _size, "read": len(_new),
      "new": _new.decode("utf-8", "replace"), "count": len(glob.glob(_pat)) if _pat else None}}))
"""


def exec_source(auth: str, session: str, config: str, src: str, tmp: Path, timeout: float = 120):
    """One short `colab exec` of *src*; a local timeout comes back as exit 124."""
    f = tmp / f"exec-{secrets.token_hex(4)}.py"
    f.write_text(src, encoding="utf-8")
    try:
        cmd = colab_cmd(auth, "exec", "-s", session, "-f", str(f), "--timeout", str(int(timeout)), config=config)
        return try_run(cmd, timeout=timeout + 60)
    finally:
        f.unlink(missing_ok=True)


def follow(
    auth: str,
    session: str,
    config: str,
    tmp: Path,
    deadline: float,
    poll: float,
    max_misses: int,
    progress_glob: str = "",
) -> tuple[int | str, dict | None]:
    """Poll a detached job until it writes its exit code.

    Returns (job_exit, last_status). job_exit is the job's exit code, "timeout" at the
    deadline, or "lost" after *max_misses* polls in a row got no answer. Exec timeouts
    happen while the VM is busy loading models, so single misses are normal.
    """
    misses, offset, last = 0, 0, None
    while True:
        now = time.monotonic()
        if now >= deadline:
            return "timeout", last
        if not (last and last["exit"] is not None):  # read the rest of the log without waiting
            time.sleep(min(poll, deadline - now))
        res = exec_source(auth, session, config, status_source(offset, progress_glob), tmp)
        m = re.search(r"COLAB_JOB_STATUS (\{.*\})", res.stdout or "")
        if not m:
            misses += 1
            why = scrub(res.stderr or res.stdout or "")[-160:]
            print(f"poll miss {misses}/{max_misses}: {why}", file=sys.stderr)
            if misses >= max_misses:
                return "lost", last
            continue
        misses, last = 0, json.loads(m.group(1))
        if last["new"]:
            sys.stdout.write(last["new"])
            sys.stdout.flush()
        offset += last["read"]
        if progress_glob:
            print(f"{time.strftime('%H:%M')} progress {last['count']}", file=sys.stderr)
        if last["exit"] is not None and (offset >= last["size"] or not last["read"]):
            e = str(last["exit"])
            return (int(e) if e.lstrip("-").isdigit() else e), last


def run_job(
    args,
    session: str,
    config: str,
    ups,
    downs,
    script: Path,
    gpu: str,
    started: float,
    report: dict,
    sampler: threading.Thread,
) -> int:
    """new, upload, run (detached or attached), download. The caller stops the VM."""
    for attempt in range(args.retries + 1):
        res = try_run(colab_cmd(args.auth, "new", "-s", session, *(["--gpu", gpu] if gpu else []), config=config),
                      timeout=900)  # fmt: skip
        if res.returncode == 0 or not refused(res) or attempt == args.retries:
            break
        print(f"no {gpu or 'CPU'} allocated (capacity or session limit); retry {attempt + 1}/{args.retries} "
              f"in {args.retry_wait:.0f}s", file=sys.stderr)  # fmt: skip
        time.sleep(args.retry_wait)
    report["new_attempts"] = attempt + 1
    if res.returncode != 0:
        print(f"error: colab new failed: {scrub(res.stderr or res.stdout)[-400:]}", file=sys.stderr)
        if refused(res):
            report["job_exit"] = "allocation_refused"
            return 4
        return 1
    ledger_add(session, {"session": session, "gpu": gpu or "CPU", "config": config})
    sampler.start()
    with tempfile.TemporaryDirectory(prefix="colab-job-") as tmpname:
        tmp = Path(tmpname)
        joins: dict[str, list[str]] = {}
        for local, remote in ups:
            pieces = split_file(Path(local), remote, tmp)
            if len(pieces) > 1:
                joins[remote] = [r for _, r in pieces]
            for piece, rpiece in pieces:
                for attempt in range(4):  # the upload API returns occasional 500s; one should not kill the run
                    res = try_run(colab_cmd(args.auth, "upload", "-s", session, piece, rpiece, config=config), 1800)
                    if res.returncode == 0:
                        break
                    print(f"upload {rpiece} failed (attempt {attempt + 1}/4); retrying in 20s", file=sys.stderr)
                    time.sleep(20)
                if res.returncode != 0:
                    print(f"error: upload {local} failed: {scrub(res.stderr or res.stdout)[-300:]}", file=sys.stderr)
                    return 1
        job = tmp / script.name
        job.write_text(wrapped_source(script, args.arg, joins), encoding="utf-8")
        deadline = started + args.max_minutes * 60
        if args.detach:
            res = try_run(colab_cmd(args.auth, "upload", "-s", session, str(job), VM_JOB, config=config), 1800)
            if res.returncode != 0:
                print(f"error: job upload failed: {scrub(res.stderr or res.stdout)[-300:]}", file=sys.stderr)
                return 1
            res = exec_source(args.auth, session, config, launch_source(), tmp)
            if "COLAB_JOB_LAUNCHED" not in (res.stdout or ""):
                print(f"error: launch failed: {scrub(res.stderr or res.stdout or '')[-300:]}", file=sys.stderr)
                report["job_exit"] = "launch_failed"
                return 1
            print(f"launched {session} detached; polling every {args.poll_seconds:.0f}s", file=sys.stderr)
            report["job_exit"], last = follow(args.auth, session, config, tmp, deadline, args.poll_seconds,
                                              args.max_misses, args.progress_glob)  # fmt: skip
            if last and last.get("count") is not None:
                report["progress_count"] = last["count"]
        else:
            try:  # output streams straight through; the job should print progress
                res = run(colab_cmd(args.auth, "exec", "-s", session, "-f", str(job), "--timeout", "0", config=config),
                          timeout=max(deadline - time.monotonic(), 60), capture=False)  # fmt: skip
                report["job_exit"] = res.returncode
            except subprocess.TimeoutExpired:
                report["job_exit"] = "timeout"
    if report["job_exit"] == "timeout":
        print(f"error: job passed --max-minutes {args.max_minutes}; stopping the VM", file=sys.stderr)
    if report["job_exit"] == "lost":
        print(f"error: no answer to {args.max_misses} polls in a row; stopping the VM", file=sys.stderr)
        report["downloads_failed"] = [r for r, _ in downs]  # skip downloads from an unreachable VM
        return 1
    dl_failed = []
    for remote, local in downs:
        Path(local).parent.mkdir(parents=True, exist_ok=True)
        if try_run(colab_cmd(args.auth, "download", "-s", session, remote, local, config=config), 1800).returncode:
            dl_failed.append(remote)
    report["downloads_failed"] = dl_failed
    return 0 if report.get("job_exit") == 0 and not dl_failed else 1


def _terminate(_sig, _frame):
    raise SystemExit(1)  # run the finally block, which stops the VM


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("script", nargs="?", help="local Python file to run on the VM; its arguments go after --")
    ap.add_argument("--cleanup", action="store_true", help="stop sessions left by a killed run, then exit")
    ap.add_argument("--retries", type=int, default=6, help="retries when allocation is refused (default 6)")
    ap.add_argument("--retry-wait", type=float, default=120, help="seconds between those retries (default 120)")
    ap.add_argument("--gpu", default="", help=f"one of {', '.join(GPUS)}; omit for CPU")
    ap.add_argument("--upload", action="append", default=[], help="LOCAL=REMOTE before the job; repeatable")
    ap.add_argument("--download", action="append", default=[], help="REMOTE=LOCAL after the job; repeatable")
    ap.add_argument("--max-minutes", type=float, default=90, help="stop the VM after this long (default 90)")
    ap.add_argument("--detach", action=argparse.BooleanOptionalAction, default=None,
                    help=f"run the job in its own VM process and poll it (default: on when --max-minutes "
                         f"is over {DETACH_OVER_MINUTES})")  # fmt: skip
    ap.add_argument("--poll-seconds", type=float, default=120, help="seconds between detached polls (default 120)")
    ap.add_argument("--max-misses", type=int, default=8, help="unanswered polls in a row before giving up (default 8)")
    ap.add_argument("--progress-glob", default="", help="VM glob to count at each poll, e.g. '/content/out/*.png'")
    ap.add_argument("--session", help="session name (default: random)")
    ap.add_argument("--auth", default="adc", choices=["adc", "oauth2"], help="Colab CLI auth (default adc: gcloud)")
    ap.add_argument("--report", help="write the run report as JSON here")
    ap.add_argument("--sample-seconds", type=float, default=120, help=argparse.SUPPRESS)
    ap.add_argument("--yes", action="store_true", help="confirm spending compute units")
    for stream in (sys.stdout, sys.stderr):  # a job log's emoji must not crash a cp1252 console
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    argv = list(sys.argv[1:] if argv is None else argv)
    job_args = argv[argv.index("--") + 1 :] if "--" in argv else []
    args = ap.parse_args(argv[: argv.index("--")] if "--" in argv else argv)
    args.arg = job_args
    if args.detach is None:
        args.detach = args.max_minutes > DETACH_OVER_MINUTES

    if args.cleanup:
        if not shutil.which("colab"):
            print("error: colab CLI not found", file=sys.stderr)
            return 2
        return cleanup(args.auth)
    if not args.script:
        ap.error("give a job script, or --cleanup")
    script = Path(args.script)
    gpu = args.gpu.upper()
    try:
        if not script.is_file():
            raise ValueError(f"no such script: {script}")
        if gpu and gpu not in GPUS:  # the CLI turns an unknown value into A100: validate here
            raise ValueError(f"--gpu must be one of {', '.join(GPUS)}, got {args.gpu!r}")
        ups, downs = pairs(args.upload, "--upload"), pairs(args.download, "--download")
        missing = [a for a, _ in ups if not Path(a).is_file()]
        if missing:
            raise ValueError(f"no such upload file: {missing[0]}")
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if not shutil.which("colab"):
        print("error: colab CLI not found; install google-colab-cli and sign in with gcloud ADC", file=sys.stderr)
        return 2

    session = args.session or f"job-{secrets.token_hex(3)}"
    config = session_config(session)
    plan = {"session": session, "gpu": gpu or "CPU", "script": str(script), "args": args.arg,
            "upload": ups, "download": downs, "max_minutes": args.max_minutes,
            "mode": "detach" if args.detach else "attach"}  # fmt: skip
    if not args.yes:
        print(json.dumps(plan, indent=2))
        print("plan only: re-run with --yes to start the VM and spend compute units", file=sys.stderr)
        return 3

    Path(config).parent.mkdir(parents=True, exist_ok=True)
    before = usage(args.auth)
    report: dict = {**plan, "balance_before": before.get("balance")}
    rates: list[float] = []
    stop_sampling = threading.Event()
    sampler = threading.Thread(target=sample_rates, args=(args.auth, stop_sampling, rates, args.sample_seconds))
    started = time.monotonic()
    code = 1
    old_term = (
        signal.signal(signal.SIGTERM, _terminate) if threading.current_thread() is threading.main_thread() else None
    )
    try:
        code = run_job(args, session, config, ups, downs, script, gpu, started, report, sampler)
    finally:
        stop_sampling.set()
        # a refused allocation can still leave a half-made session, so always stop
        try_run(colab_cmd(args.auth, "stop", "-s", session, config=config), timeout=300)
        report["wall_minutes"] = round((time.monotonic() - started) / 60, 2)
        report["session_left_running"] = still_listed(args.auth, session, config)
        time.sleep(5)  # the balance can lag the stop by a few seconds
        after = usage(args.auth)
        report["balance_after"] = after.get("balance")
        report["active_after"] = after.get("active")
        report["rate_samples_per_hour"] = rates
        if report["balance_before"] is not None and after.get("balance") is not None:
            report["units_used"] = round(report["balance_before"] - after["balance"], 2)
        if rates:
            report["units_estimated_from_rate"] = round(max(rates) * report["wall_minutes"] / 60, 2)
        report["exit"] = 6 if report["session_left_running"] else code
        if args.report:
            Path(args.report).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({k: report.get(k) for k in (
            "session", "gpu", "mode", "job_exit", "wall_minutes", "balance_before", "balance_after", "units_used",
            "units_estimated_from_rate", "session_left_running")}), file=sys.stderr)  # fmt: skip
        if not report["session_left_running"]:
            ledger_remove(session)
            Path(config).unlink(missing_ok=True)
        if old_term is not None:
            signal.signal(signal.SIGTERM, old_term)
    if report["session_left_running"]:
        print(f"error: session {session} still listed after stop; run `colab_job.py --cleanup`", file=sys.stderr)
        return 6
    return code


if __name__ == "__main__":
    sys.exit(main())
