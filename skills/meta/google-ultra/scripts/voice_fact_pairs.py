#!/usr/bin/env python3
"""Turn the voice corpus into facts → passage training pairs.

Splits each article into passages of about --words words at paragraph breaks, then
asks the Gemini CLI (google-ultra second_opinion.py, the signed-in quota) to list
each passage's facts in order. Writes one JSON line per passage:
{title, date, article_id, part, parts, facts, text}. Stdlib only.

Usage:
  voice_fact_pairs.py --corpus corpus.jsonl --out pairs.jsonl
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ASK = (
    "For each numbered passage below, list in order what it says: people, events, match results, dates,"
    " places, numbers, and any quotes (copy quotes word for word, in quotation marks, with who said them)."
    " Short plain bullets. Do not describe tone, style, or the writer. Do not add anything the passage does"
    " not say. Reply with only JSON: an object whose keys are the passage numbers as strings and whose values"
    " are lists of bullet strings.\n\n"
)


def passages(text: str, words: int) -> list[str]:
    out, cur, n = [], [], 0
    for para in text.split("\n\n"):
        w = len(para.split())
        if cur and n + w > words:
            out.append("\n\n".join(cur))
            cur, n = [], 0
        cur.append(para)
        n += w
    if cur:
        out.append("\n\n".join(cur))
    return out


def find_script() -> str:
    p = Path(__file__).resolve().parent / "second_opinion.py"
    if not p.is_file():
        raise SystemExit(f"error: {p} not found")
    return str(p)


def facts_for(script: str, parts: list[str], workdir: str) -> dict[str, list[str]]:
    body = "".join(f"### Passage {i}\n{p}\n\n" for i, p in enumerate(parts, 1))
    with tempfile.NamedTemporaryFile("w", suffix=".md", dir=workdir, delete=False) as fh:
        fh.write(ASK + body)
        prompt_file = fh.name
    try:
        for _ in range(2):
            res = subprocess.run([sys.executable, script, "--prompt-file", prompt_file, "--cwd", workdir, "--json"],
                                 capture_output=True, text=True, timeout=900, check=False)  # fmt: skip
            if res.returncode == 0:
                answer = json.loads(res.stdout)["response"]
                m = re.search(r"\{.*\}", answer, re.DOTALL)
                if m:
                    data = json.loads(m.group(0))
                    if all(str(i) in data for i in range(1, len(parts) + 1)):
                        return data
        raise RuntimeError(res.stderr.strip()[-300:] or "no usable JSON")
    finally:
        os.unlink(prompt_file)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--words", type=int, default=800)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args(argv)
    with open(os.path.expanduser(args.corpus), encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    script = find_script()
    out_path = Path(os.path.expanduser(args.out))
    done = {}
    if out_path.is_file():  # resume: keep articles already finished
        with out_path.open(encoding="utf-8") as fh:
            for line in fh:
                r = json.loads(line)
                done.setdefault(r["article_id"], []).append(r)
    todo = [r for r in rows if r["id"] not in done]
    print(
        f"articles: {len(rows)}, already done: {len(done)}, to do: {len(todo)}",
        file=sys.stderr,
    )
    failed = []
    with (
        tempfile.TemporaryDirectory(prefix="facts-") as work,
        ThreadPoolExecutor(args.workers) as pool,
    ):

        def one(r):
            parts = passages(r["text"], args.words)
            try:
                f = facts_for(script, parts, work)
            except Exception as e:
                return r, None, str(e)
            return (
                r,
                [
                    {
                        "title": r["title"],
                        "date": r["date"],
                        "article_id": r["id"],
                        "part": i,
                        "parts": len(parts),
                        "facts": "\n".join(f"- {b}" for b in f[str(i)]),
                        "text": p,
                    }
                    for i, p in enumerate(parts, 1)
                ],
                None,
            )

        with out_path.open("a", encoding="utf-8") as out:
            for r, pairs, err in pool.map(one, todo):
                if err:
                    failed.append(f"{r['title']}: {err}")
                    print(f"FAILED {r['title']}: {err}", file=sys.stderr)
                    continue
                for p in pairs:
                    out.write(json.dumps(p, ensure_ascii=False) + "\n")
                out.flush()
                print(f"ok {r['title'][:60]} ({len(pairs)} passages)", file=sys.stderr)
    with out_path.open(encoding="utf-8") as fh:
        total = [json.loads(line) for line in fh]
    print(
        json.dumps(
            {
                "passages": len(total),
                "articles": len({p["article_id"] for p in total}),
                "failed": failed,
            }
        )
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
