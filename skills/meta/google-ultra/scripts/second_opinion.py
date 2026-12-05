#!/usr/bin/env python3
"""Ask the Gemini CLI (`gemini -p`) a read-only question on the Google sign-in and print its answer.

The default lane for every Gemini text task: second opinions, reviews, web search,
and reading files, images, and short videos. API keys are removed from the CLI's
environment, so only the signed-in Ultra quota pays; this script never uses API
credits. Stdlib only; works on Linux, macOS, and Windows.

Usage:
  second_opinion.py "Review review.patch for correctness bugs" [--cwd REPO] [--model M (default gemini-4-neon)]
  second_opinion.py "What happens in this clip?" --file clip.mp4 [--file notes.pdf]
  second_opinion.py --prompt-file ask.md [--timeout 600] [--json]
Exit codes: 0 ok, 1 CLI error, 2 gemini not installed, 4 sign-in needed.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

LOGIN_NEEDED = 41
DEFAULT_MODEL = "gemini-4-neon"  # owner, 2026-12-04: "Gemini always requests neon"
READ_ONLY_NOTE = (
    "Answer the request below. Read files as needed but do not edit, create, or delete "
    "anything, and do not run commands that change state.\n\n"
)


def build_cmd(exe: str, prompt: str, model: str | None, files: list[str] | None = None) -> list[str]:
    paths = [str(Path(f).resolve()) for f in files or []]
    if paths:
        prompt += "\n\nFiles to read:\n" + "\n".join(f"- {p}" for p in paths)
    cmd = [exe, "--skip-trust", "-p", READ_ONLY_NOTE + prompt, "-o", "json", "--approval-mode", "default"]
    for d in sorted({str(Path(p).parent) for p in paths}):
        cmd += ["--include-directories", d]
    return cmd + (["-m", model] if model else [])


KEY_VARS = ("GEMINI_API_KEY", "GOOGLE_API_KEY")


def login_env(base: dict) -> dict:
    """Environment without API keys, so the CLI can only use its Google sign-in quota."""
    return {k: v for k, v in base.items() if k not in KEY_VARS}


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
    ap.add_argument(
        "--file", action="append", default=[], help="file the model should read (image, video, PDF, text); repeatable"
    )
    ap.add_argument("--json", action="store_true", help="print {response, models, auth} as JSON")
    args = ap.parse_args(argv)
    prompt = Path(args.prompt_file).read_text(encoding="utf-8") if args.prompt_file else args.prompt
    if not prompt:
        ap.error("give a prompt or --prompt-file")
    exe = shutil.which("gemini")
    if not exe:
        print("error: gemini CLI not found; install with `npm install -g @google/gemini-cli`", file=sys.stderr)
        return 2
    missing = [f for f in args.file if not Path(f).is_file()]
    if missing:
        ap.error(f"no such file: {missing[0]}")
    cmd = build_cmd(exe, prompt, args.model, args.file)
    auth = "cli-login"
    try:
        res = run(cmd, args.cwd, login_env(dict(os.environ)), args.timeout)
        if res.returncode == LOGIN_NEEDED:
            print("error: the Gemini CLI needs a one-time sign-in: run `env -u GEMINI_API_KEY NO_BROWSER=true gemini` "
                  "in a terminal and choose Login with Google", file=sys.stderr)  # fmt: skip
            return 4
    except subprocess.TimeoutExpired:
        print(f"error: gemini timed out after {args.timeout}s", file=sys.stderr)
        return 1
    if res.returncode != 0:
        tail = [ln for ln in res.stderr.splitlines() if ln.strip() and not ln.lstrip().startswith("at ")][-3:]
        print(f"error: gemini exited {res.returncode}: {' | '.join(tail)[:400]}", file=sys.stderr)
        if "Base64 decoding failed" in res.stdout + res.stderr:
            print("hint: the CLI cannot upload a file this large; shrink it (for video: "
                  "`ffmpeg -i in.mp4 -t 10 -vf scale=320:-2 -an small.mp4`) and retry", file=sys.stderr)  # fmt: skip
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
