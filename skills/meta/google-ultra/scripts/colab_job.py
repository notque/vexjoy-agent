#!/usr/bin/env python3
"""Run one Python job on a Colab GPU and report the compute units it used.

Uses the Colab CLI (`colab`, Google's google-colab-cli) on the Ultra plan's
compute units. Lifecycle: check balance, `new`, `upload`, `exec`, `download`,
and `stop` in a finally block, then confirm no session is left running and
measure units spent. Stdlib only; Linux and macOS (the Colab CLI has no Windows
build).

Usage:
  colab_job.py job.py --gpu L4 --yes [--upload LOCAL=REMOTE ...]
               [--download REMOTE=LOCAL ...] [--max-minutes 90] [--report r.json] [-- JOB ARGS ...]
  colab_job.py job.py --gpu L4            # plan only: prints what would run, exits 3
  colab_job.py --cleanup                  # stop sessions a killed run left behind
Exit codes: 0 ok, 1 job or CLI error, 2 colab missing or bad input, 3 needs --yes,
6 a session was still active after stop (check `colab sessions`).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

CHUNK_BYTES = 40 * 1024 * 1024  # Colab's upload API rejects files somewhere between 50 and 100 MB
GPUS = ("T4", "L4", "G4", "A100", "H100")
LEDGER = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "colab-jobs"
BUSY = "HTTP 503 while allocating"  # the CLI turns an unknown value into A100: validate here
_NUM = r"([0-9]+(?:\.[0-9]+)?)"


def colab_cmd(auth: str, *args: str) -> list[str]:
    return ["colab", f"--auth={auth}", *args]


def run(cmd: list[str], timeout: float | None = None, capture: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=capture, text=True, timeout=timeout, check=False)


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


def pairs(items: list[str], flag: str) -> list[tuple[str, str]]:
    out = []
    for item in items:
        a, sep, b = item.partition("=")
        if not sep or not a or not b:
            raise ValueError(f"{flag} takes SRC=DEST, got {item!r}")
        out.append((a, b))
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


def cleanup(auth: str) -> int:
    """Stop every session a run recorded and did not clear; 0 when none remain."""
    names = sorted(p.stem for p in LEDGER.glob("*.json")) if LEDGER.is_dir() else []
    for name in names:
        run(colab_cmd(auth, "stop", "-s", name), timeout=300)
        print(f"stopped {name}", file=sys.stderr)
    left = run(colab_cmd(auth, "sessions"), timeout=120).stdout
    still = [n for n in names if n in left]
    for name in names:
        if name not in still:
            ledger_remove(name)
    print(json.dumps({"stopped": [n for n in names if n not in still], "still_running": still}))
    return 6 if still else 0


def sample_rates(auth: str, stop: threading.Event, rates: list[float], every: float) -> None:
    while not stop.wait(every):
        rate = usage(auth).get("rate_per_hour")
        if rate is not None:
            rates.append(rate)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("script", nargs="?", help="local Python file to run on the VM; its arguments go after --")
    ap.add_argument("--cleanup", action="store_true", help="stop sessions left by a killed run, then exit")
    ap.add_argument("--retries", type=int, default=6, help="retries when no GPU of that type is free (default 6)")
    ap.add_argument("--retry-wait", type=float, default=120, help="seconds between those retries (default 120)")
    ap.add_argument("--gpu", default="", help=f"one of {', '.join(GPUS)}; omit for CPU")
    ap.add_argument("--upload", action="append", default=[], help="LOCAL=REMOTE before the job; repeatable")
    ap.add_argument("--download", action="append", default=[], help="REMOTE=LOCAL after the job; repeatable")
    ap.add_argument("--max-minutes", type=float, default=90, help="stop the VM after this long (default 90)")
    ap.add_argument("--session", help="session name (default: random)")
    ap.add_argument("--auth", default="adc", choices=["adc", "oauth2"], help="Colab CLI auth (default adc: gcloud)")
    ap.add_argument("--report", help="write the run report as JSON here")
    ap.add_argument("--sample-seconds", type=float, default=120, help=argparse.SUPPRESS)
    ap.add_argument("--yes", action="store_true", help="confirm spending compute units")
    argv = list(sys.argv[1:] if argv is None else argv)
    job_args = argv[argv.index("--") + 1 :] if "--" in argv else []
    args = ap.parse_args(argv[: argv.index("--")] if "--" in argv else argv)
    args.arg = job_args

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
        if gpu and gpu not in GPUS:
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
    plan = {"session": session, "gpu": gpu or "CPU", "script": str(script), "args": args.arg,
            "upload": ups, "download": downs, "max_minutes": args.max_minutes}  # fmt: skip
    if not args.yes:
        print(json.dumps(plan, indent=2))
        print("plan only: re-run with --yes to start the VM and spend compute units", file=sys.stderr)
        return 3

    before = usage(args.auth)
    report: dict = {**plan, "balance_before": before.get("balance")}
    rates: list[float] = []
    stop_sampling = threading.Event()
    sampler = threading.Thread(target=sample_rates, args=(args.auth, stop_sampling, rates, args.sample_seconds))
    started = time.monotonic()
    code = 1
    try:
        for attempt in range(args.retries + 1):
            res = run(colab_cmd(args.auth, "new", "-s", session, *(["--gpu", gpu] if gpu else [])), timeout=900)
            if res.returncode == 0 or BUSY not in (res.stderr or "") + (res.stdout or "") or attempt == args.retries:
                break
            print(f"no {gpu} free; retry {attempt + 1}/{args.retries} in {args.retry_wait:.0f}s", file=sys.stderr)
            time.sleep(args.retry_wait)
        report["new_attempts"] = attempt + 1
        if res.returncode == 0:
            ledger_add(session, plan)
        if res.returncode != 0:
            print(f"error: colab new failed: {scrub(res.stderr or res.stdout)[-400:]}", file=sys.stderr)
            return 1
        sampler.start()
        with tempfile.TemporaryDirectory(prefix="colab-job-") as tmp:
            joins: dict[str, list[str]] = {}
            for local, remote in ups:
                pieces = split_file(Path(local), remote, Path(tmp))
                if len(pieces) > 1:
                    joins[remote] = [r for _, r in pieces]
                for piece, rpiece in pieces:
                    res = run(colab_cmd(args.auth, "upload", "-s", session, piece, rpiece), timeout=1800)
                    if res.returncode != 0:
                        why = scrub(res.stderr or res.stdout)[-300:]
                        print(f"error: upload {local} failed: {why}", file=sys.stderr)
                        return 1
            job = Path(tmp) / script.name
            job.write_text(wrapped_source(script, args.arg, joins), encoding="utf-8")
            remaining = args.max_minutes * 60 - (time.monotonic() - started)
            try:  # output streams straight through; the job should print progress
                res = run(colab_cmd(args.auth, "exec", "-s", session, "-f", str(job), "--timeout", "0"),
                          timeout=max(remaining, 60), capture=False)  # fmt: skip
                report["job_exit"] = res.returncode
            except subprocess.TimeoutExpired:
                print(f"error: job passed --max-minutes {args.max_minutes}; stopping the VM", file=sys.stderr)
                report["job_exit"] = "timeout"
        dl_failed = []
        for remote, local in downs:
            Path(local).parent.mkdir(parents=True, exist_ok=True)
            if run(colab_cmd(args.auth, "download", "-s", session, remote, local), timeout=1800).returncode != 0:
                dl_failed.append(remote)
        report["downloads_failed"] = dl_failed
        code = 0 if report.get("job_exit") == 0 and not dl_failed else 1
    finally:
        stop_sampling.set()
        run(colab_cmd(args.auth, "stop", "-s", session), timeout=300)
        report["wall_minutes"] = round((time.monotonic() - started) / 60, 2)
        left = run(colab_cmd(args.auth, "sessions"), timeout=120).stdout
        report["session_left_running"] = session in left
        time.sleep(5)  # the balance can lag the stop by a few seconds
        after = usage(args.auth)
        report["balance_after"] = after.get("balance")
        report["active_after"] = after.get("active")
        report["rate_samples_per_hour"] = rates
        if report["balance_before"] is not None and after.get("balance") is not None:
            report["units_used"] = round(report["balance_before"] - after["balance"], 2)
        if rates:
            report["units_estimated_from_rate"] = round(max(rates) * report["wall_minutes"] / 60, 2)
        if args.report:
            Path(args.report).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({k: report.get(k) for k in (
            "session", "gpu", "job_exit", "wall_minutes", "balance_before", "balance_after", "units_used",
            "units_estimated_from_rate", "session_left_running")}), file=sys.stderr)  # fmt: skip
    if not report.get("session_left_running"):
        ledger_remove(session)
    if report.get("session_left_running"):
        print(f"error: session {session} still listed after stop; run `colab stop -s {session}`", file=sys.stderr)
        return 6
    return code


if __name__ == "__main__":
    sys.exit(main())
