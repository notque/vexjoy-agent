#!/usr/bin/env python3
"""Run Codex, Antigravity, or Claude Code as a worker, and fail when it could not really work.

These CLIs can exit 0 after every command they tried was refused. This script first makes the CLI prove that it
can run a command in the target directory, and passes the task on only then.

  probe  --provider codex|agy|claude     exit 0 when the CLI can run commands here
  run    --provider codex|agy|claude --dir D --prompt-file F --out REPORT [--model M] [--effort E]

Exit codes: 0 the agent ran, 1 the agent failed, 2 wrong use, 3 the CLI cannot run commands on this machine.
Access is never widened: the sandbox stays on, and permission prompts are never skipped.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

DEFAULT_MODEL = {"codex": "gpt-6-sol", "agy": "gemini-4-neon-medium", "claude": "claude-opus-5-6"}
CLAUDE_TOOLS = ("Read", "Write", "Bash")
MARK = "VEXJOY_AGENT_RUN"
_USERNS = Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns")


def _call(cmd: list[str], cwd: Path, timeout: int, data: str = "") -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}}
    env[MARK] = secrets.token_hex(16)
    proc = subprocess.Popen(
        cmd, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="replace", env=env,
    )  # fmt: skip
    try:
        output = proc.communicate(data, timeout=timeout)[0]
        return proc.returncode, output
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout}s"
    finally:
        _stop(proc, f"{MARK}={env[MARK]}")


def _family(root: int) -> list[int]:
    """*root* and every process below it."""
    if os.name == "nt":
        return [root]
    rows = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True, check=False).stdout
    children: dict[int, list[int]] = {}
    for row in rows.splitlines():
        pid, parent = map(int, row.split())
        children.setdefault(parent, []).append(pid)
    found = [root]
    for pid in found:
        found += children.get(pid, [])
    return found


def _marked(mark: str) -> list[int]:
    """Every process that inherited *mark*, also one whose parent is gone."""
    if os.name == "nt":
        return []
    if not Path("/proc/self/environ").exists():
        rows = subprocess.run(
            ["ps", "-A", "-E", "-ww", "-o", "pid=,command="],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )  # planted-bug: ok - macOS only, and CI runs these tests there
        return [int(row.split()[0]) for row in rows.stdout.splitlines() if mark in row.split()]
    found = []
    for path in Path("/proc").glob("[0-9]*/environ"):
        with contextlib.suppress(OSError):
            if mark.encode() in path.read_bytes().split(b"\0"):
                found.append(int(path.parent.name))
    return found


def _stop(proc: subprocess.Popen[str], mark: str) -> None:
    """End the agent and what it started. Its commands can have sessions of their own, so a group is not enough."""
    family = _family(proc.pid) if proc.poll() is None else []
    proc.terminate()  # A polite end lets the CLI stop its own commands first.
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(3)
    for pid in dict.fromkeys([*family, *_family(proc.pid), *_marked(mark)]):
        if pid != proc.pid:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGKILL)
    proc.kill()
    proc.communicate()


def command(
    provider: str, model: str, effort: str, cwd: Path, out: Path, prompt: str, tools: tuple[str, ...] = CLAUDE_TOOLS
) -> tuple[list[str], str]:
    """The CLI call and what goes to its stdin. *tools* is for claude."""
    if provider == "codex":
        args = ["codex", "exec", "-m", model, "-c", f"model_reasoning_effort={effort}", "-s", "workspace-write"]
        return [*args, "--skip-git-repo-check", "-C", str(cwd), "-o", str(out), "-"], prompt
    if provider == "claude":
        # An exact model name: the short ones follow an environment variable. Hooks stay on.
        args = [
            "claude",
            "-p",
            "--model",
            model,
            "--effort",
            effort,
            "--tools",
            ",".join(tools),
            "--allowedTools",
            *tools,
        ]
        return [*args, "--strict-mcp-config", "--no-session-persistence"], prompt
    return ["agy", "-p", prompt, "--model", model, "--sandbox", "--mode", "auto"], ""


def probe(provider: str, model: str, timeout: int = 180) -> tuple[bool, str]:
    """True when the CLI ran a command that left a random token on disk."""
    if shutil.which(provider) is None:
        return False, f"{provider} is not installed"
    with tempfile.TemporaryDirectory(prefix="agent-probe-") as tmp:
        cwd = Path(tmp)
        if provider == "codex":
            # Codex can start its sandbox without a model call.
            code, output = _call(["codex", "sandbox", "--", "true"], cwd, 60)  # planted-bug: ok - a time limit
            if code:
                return False, _explain(output)
        token = secrets.token_hex(8)
        (cwd / "probe.sh").write_text(f"echo {token} | rev > token.txt\n", encoding="utf-8")
        ask = "Run this command once: bash probe.sh"
        cmd, data = command(provider, model, "low", cwd, cwd / "report.txt", ask)
        code, output = _call(cmd, cwd, timeout, data)
        made = cwd / "token.txt"
        if made.is_file() and made.read_text(encoding="utf-8").strip() == token[::-1]:
            return True, "ran a command"
        return False, _explain(f"exit {code}: {output[-600:]}")


def _explain(output: str) -> str:
    text = output.strip()
    blocked = _USERNS.is_file() and _USERNS.read_text(encoding="utf-8").strip() == "1"
    if blocked and re.search("bwrap|userns", text):
        text += "\nCause: AppArmor blocks the user namespaces the sandbox needs. An administrator must allow them for bwrap."
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("probe", "run"))
    parser.add_argument("--provider", required=True, choices=tuple(DEFAULT_MODEL))
    parser.add_argument("--model")
    parser.add_argument("--effort", default="medium")
    parser.add_argument("--dir", type=Path)
    parser.add_argument("--prompt-file", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--timeout", type=int, default=3600)
    args = parser.parse_args(argv)
    model = args.model or DEFAULT_MODEL[args.provider]
    if args.action == "run" and not (args.dir and args.prompt_file and args.out):
        parser.error("run needs --dir, --prompt-file, and --out")
    ok, why = probe(args.provider, model)
    if not ok:
        print(f"CANNOT WORK: {args.provider} cannot run commands here, so its report would be empty.\n{why}")
        return 3
    if args.action == "probe":
        print(f"ok: {args.provider} ({model}) {why}")
        return 0
    prompt = args.prompt_file.read_text(encoding="utf-8")
    args.out.unlink(missing_ok=True)  # An earlier report must not pass for this one.
    cmd, data = command(args.provider, model, args.effort, args.dir.resolve(), args.out.resolve(), prompt)
    code, output = _call(cmd, args.dir, args.timeout, data)
    if args.provider != "codex":
        args.out.write_text(output, encoding="utf-8")
    report = args.out.read_text(encoding="utf-8").strip() if args.out.is_file() else ""
    if code or not report:
        print(f"FAILED: {args.provider} exit {code}, report {'present' if report else 'missing'}\n{output[-1500:]}")
        return 1
    print(f"ok: {args.provider} ({model}) reported to {args.out}. The report is a claim: check the result.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
