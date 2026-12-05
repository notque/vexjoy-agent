#!/usr/bin/env python3
"""Ask the Gemini CLI (`gemini -p`) for a read-only second opinion and print its answer.

Runs the CLI with API keys removed from its environment, so only the Google sign-in
quota (the Ultra plan's Gemini CLI limit) pays. When
the CLI needs an interactive login (exit 41) and --api-key-fallback is set, it
re-runs once with an isolated config that uses GEMINI_API_KEY (API credits pay).
Stdlib only; works on Linux, macOS, and Windows.

Usage:
  second_opinion.py "Review review.patch for correctness bugs" [--cwd REPO] [--model M (default gemini-4-neon)]
  second_opinion.py --prompt-file ask.md [--api-key-fallback] [--timeout 600] [--json]
Exit codes: 0 ok, 1 CLI error, 2 gemini not installed, 4 login needed (no fallback).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

LOGIN_NEEDED = 41
DEFAULT_MODEL = "gemini-4-neon"  # owner, 2026-12-04: "Gemini always requests neon"
READ_ONLY_NOTE = (
    "You are giving a second opinion. Read files as needed but do not edit, create, or delete "
    "anything, and do not run commands that change state.\n\n"
)


def build_cmd(exe: str, prompt: str, model: str | None) -> list[str]:
    cmd = [exe, "--skip-trust", "-p", READ_ONLY_NOTE + prompt, "-o", "json", "--approval-mode", "default"]
    return cmd + (["-m", model] if model else [])


KEY_VARS = ("GEMINI_API_KEY", "GOOGLE_API_KEY")


def login_env(base: dict) -> dict:
    """Environment without API keys, so the CLI can only use its Google sign-in quota."""
    return {k: v for k, v in base.items() if k not in KEY_VARS}


def api_key_env(base: dict, home: str) -> dict:
    """Environment whose home dir holds a settings file that selects API-key auth."""
    cfg = Path(home) / ".gemini"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "settings.json").write_text(json.dumps({"security": {"auth": {"selectedType": "gemini-api-key"}}}))
    return {**base, "HOME": home, "USERPROFILE": home}


def parse(stdout: str) -> dict:
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        return {"response": stdout.strip(), "models": []}
    models = list(((data.get("stats") or {}).get("models") or {}).keys())
    return {"response": (data.get("response") or "").strip(), "models": models}


def run(cmd: list[str], cwd: str, env: dict, timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout, check=False)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("prompt", nargs="?")
    ap.add_argument("--prompt-file")
    ap.add_argument("--cwd", default=".", help="workspace the CLI may read (default: current dir)")
    ap.add_argument(
        "--model",
        default=os.environ.get("GEMINI_CLI_MODEL", DEFAULT_MODEL),
        help="default: %(default)s (owner: Gemini always runs on Neon)",
    )
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--api-key-fallback", action="store_true", help="on login-needed, retry once on GEMINI_API_KEY")
    ap.add_argument("--json", action="store_true", help="print {response, models, auth} as JSON")
    args = ap.parse_args(argv)
    prompt = Path(args.prompt_file).read_text(encoding="utf-8") if args.prompt_file else args.prompt
    if not prompt:
        ap.error("give a prompt or --prompt-file")
    exe = shutil.which("gemini")
    if not exe:
        print("error: gemini CLI not found; install with `npm install -g @google/gemini-cli`", file=sys.stderr)
        return 2
    cmd = build_cmd(exe, prompt, args.model)
    auth = "cli-login"
    try:
        res = run(cmd, args.cwd, login_env(dict(os.environ)), args.timeout)
        if res.returncode == LOGIN_NEEDED:
            if not (args.api_key_fallback and (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))):
                print("error: the Gemini CLI needs a one-time interactive login: run `gemini` in a terminal and "
                      "choose Login with Google (or pass --api-key-fallback with GEMINI_API_KEY set)", file=sys.stderr)  # fmt: skip
                return 4
            auth = "api-key"
            with tempfile.TemporaryDirectory(prefix="gemini-lane-") as home:
                res = run(cmd, args.cwd, api_key_env(dict(os.environ), home), args.timeout)
    except subprocess.TimeoutExpired:
        print(f"error: gemini timed out after {args.timeout}s", file=sys.stderr)
        return 1
    if res.returncode != 0:
        tail = [ln for ln in res.stderr.splitlines() if ln.strip() and not ln.lstrip().startswith("at ")][-3:]
        print(f"error: gemini exited {res.returncode}: {' | '.join(tail)[:400]}", file=sys.stderr)
        return 1
    out = {**parse(res.stdout), "auth": auth}
    if args.json:
        print(json.dumps(out, indent=2))
    else:
        print(out["response"])
        print(f"\n[gemini {', '.join(out['models']) or '?'} via {auth}]", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
