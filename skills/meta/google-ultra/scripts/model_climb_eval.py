#!/usr/bin/env python3
"""Judge one round of a local-model hill climb: candidate against the kept version.

Reads two run reports (JSON with a "samples" list; each sample has "title",
"facts", "real", and one text field per model). For every held-out piece it
measures code numbers (invented names, copied 8-word runs, length) and asks Jev,
blind and in both orders, which text reads more like the writer, which opening
does, and whether each text adds facts. It also places the real text on the same
ladder as a calibration check. Appends one JSON line to --ledger and prints the
keep/revert verdict.

  model_climb_eval.py --kept run1.json --kept-field base \
      --candidate run1.json --cand-field adapter --ledger climb.jsonl --label "facts-in 3 passes"

Bar (references/local-model-climb.md): keep when the candidate's blind voice win
rate is at least --bar (0.6), its mean invented names are no higher than kept's
plus 0.5, its mean adds-facts probability is no higher than kept's plus 0.1, and
real text scores at least as high on the ladder as both (otherwise the ladder,
not the model, is broken and the round is void).
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
for _dir in (HERE.parents[4] / "scripts", HERE.parents[2] / "scripts"):  # repo layout, installed layout
    if (_dir / "jev_transport.py").is_file():
        sys.path.insert(0, str(_dir))
        break

CLIP_WORDS = 350
REF_WORDS = 250
OPENING_WORDS = 90

LADDER = [
    {
        "summary": "Generic assistant prose",
        "signals": [
            "headings, bullet lists, or a sign-off to the reader",
            "stock phrases any model would use",
            "no trace of a particular person",
        ],
    },
    {
        "summary": "Competent generic article",
        "signals": ["clean and readable", "could be any staff writer", "none of the reference writer's habits"],
    },
    {
        "summary": "Some of the writer's habits, unevenly",
        "signals": [
            "a few phrases, rhythms, or attitudes from the reference excerpts",
            "other stretches flat or generic",
            "some habits feel pasted on",
        ],
    },
    {
        "summary": "Reads like the writer through most of it",
        "signals": [
            "the writer's attitude, rhythm, and word choice carry most paragraphs",
            "a reader who knows the writer would pause on only a line or two",
        ],
    },
    {
        "summary": "Indistinguishable from the writer",
        "signals": ["could be dropped into the reference excerpts unnoticed", "no line reads as imitation"],
    },
]

ADDS = (
    "True when `{f}` states a person, event, date, result, or quote that `facts` does not contain. "
    "False when everything it states is in `facts` or is opinion."
)


def clip(text: str, words: int) -> str:
    w = text.split()
    return " ".join(w[:words]) + (f" [… {len(w) - words} more words]" if len(w) > words else "")


def ngrams(text: str, n: int = 8) -> set[tuple[str, ...]]:
    w = re.findall(r"[a-z0-9']+", text.lower())
    return {tuple(w[i : i + n]) for i in range(len(w) - n + 1)}


def copied(text: str, real: str) -> float:
    """Share of the text's 8-word runs that also appear in the real piece."""
    g = ngrams(text)
    return round(len(g & ngrams(real)) / len(g), 3) if g else 0.0


def questions() -> dict:
    pick = {
        "A": {"what": "Text A is closer.", "not_for": "Cases where both are equally close or equally far."},
        "B": {"what": "Text B is closer.", "not_for": "Cases where both are equally close or equally far."},
        "tie": {"what": "Neither is clearly closer."},
    }
    return {
        "voice": {
            "type": "choice",
            "criteria": pick,
            "instructions": "Which of `text_a` and `text_b` reads more like the writer of `reference_excerpts`? "
            "Judge voice only: attitude, rhythm, word choice. Ignore topic and accuracy.",
        },
        "opening": {
            "type": "choice",
            "criteria": pick,
            "instructions": "Which of `opening_a` and `opening_b` opens the way the writer of "
            "`reference_excerpts` opens a piece?",
        },
        "adds_a": {"type": "noul", "instructions": ADDS.format(f="text_a")},
        "adds_b": {"type": "noul", "instructions": ADDS.format(f="text_b")},
        "level_a": {
            "type": "score",
            "criteria": LADDER,
            "instructions": "How close is `text_a` to the voice of `reference_excerpts`?",
        },
        "level_b": {
            "type": "score",
            "criteria": LADDER,
            "instructions": "How close is `text_b` to the voice of `reference_excerpts`?",
        },
    }


def calibration_question() -> dict:
    return {
        "level": {
            "type": "score",
            "criteria": LADDER,
            "instructions": "How close is `text` to the voice of `reference_excerpts`?",
        }
    }


def refs_for(samples: list[dict], title: str, rng: random.Random) -> list[str]:
    """Two real excerpts from other held-out pieces, so no text is judged against itself."""
    others = [s["real"] for s in samples if s["title"] != title]
    rng.shuffle(others)
    return [clip(t, REF_WORDS) for t in others[:2]]


def build_pieces(kept: dict, cand: dict, kept_field: str, cand_field: str) -> list[dict]:
    titles = [t for t in cand if t in kept]
    samples = [cand[t] for t in titles]
    rng = random.Random(0)
    pieces = []
    for t in titles:
        k, c = kept[t][kept_field], cand[t][cand_field]
        real = cand[t]["real"]
        pieces.append(
            {
                "title": t,
                "facts": cand[t]["facts"],
                "real": real,
                "kept": k,
                "cand": c,
                "refs": refs_for(samples, t, rng),
                "measured": {
                    "invented_kept": len(kept[t].get(f"invented_{kept_field}", [])),
                    "invented_cand": len(cand[t].get(f"invented_{cand_field}", [])),
                    "copied_kept": copied(k, real),
                    "copied_cand": copied(c, real),
                    "words_kept": len(k.split()),
                    "words_cand": len(c.split()),
                    "words_real": len(real.split()),
                },
            }
        )
    return pieces


def mean(xs: list[float]) -> float:
    return round(sum(xs) / len(xs), 3) if xs else 0.0


def verdict(summary: dict, bar: float) -> str:
    if summary["level_real"] < max(summary["level_cand"], summary["level_kept"]):
        return "void: real text scored below a model, fix the ladder or references"
    ok = (
        summary["voice_win_cand"] >= bar
        and summary["invented_cand"] <= summary["invented_kept"] + 0.5
        and summary["adds_facts_cand"] <= summary["adds_facts_kept"] + 0.1
    )
    return "keep" if ok else "revert"


def judge(pieces: list[dict], timeout: float, evaluate) -> tuple[list[dict], dict]:
    win, adds_k, adds_c, lvl_k, lvl_c, lvl_real, rows = [], [], [], [], [], [], []
    for p in pieces:
        row = {"title": p["title"], **p["measured"], "orders": []}
        for cand_is_a in (True, False):
            a, b = (p["cand"], p["kept"]) if cand_is_a else (p["kept"], p["cand"])
            state = {
                "reference_excerpts": p["refs"],
                "facts": p["facts"],
                "text_a": clip(a, CLIP_WORDS),
                "text_b": clip(b, CLIP_WORDS),
                "opening_a": clip(a, OPENING_WORDS),
                "opening_b": clip(b, OPENING_WORDS),
            }
            ans = evaluate(state, questions(), timeout=timeout)["answers"]
            mine, theirs = ("a", "b") if cand_is_a else ("b", "a")
            letter = mine.upper()
            pv, po = ans["voice"]["probabilities"], ans["opening"]["probabilities"]
            v = pv.get(letter, 0) + pv.get("tie", 0) / 2
            o = po.get(letter, 0) + po.get("tie", 0) / 2
            win.append(v)
            adds_c.append(ans[f"adds_{mine}"]["noul"])
            adds_k.append(ans[f"adds_{theirs}"]["noul"])
            lvl_c.append(ans[f"level_{mine}"]["score"])
            lvl_k.append(ans[f"level_{theirs}"]["score"])
            row["orders"].append(
                {
                    "cand_is_a": cand_is_a,
                    "voice_cand": round(v, 3),
                    "opening_cand": round(o, 3),
                    "voice_probabilities": pv,
                    "adds_cand": round(adds_c[-1], 3),
                    "adds_kept": round(adds_k[-1], 3),
                    "level_cand": lvl_c[-1],
                    "level_kept": lvl_k[-1],
                }
            )
        cal = evaluate(
            {"reference_excerpts": p["refs"], "text": clip(p["real"], CLIP_WORDS)},
            calibration_question(),
            timeout=timeout,
        )["answers"]["level"]
        lvl_real.append(cal["score"])
        row["level_real"] = cal["score"]
        row["level_real_probabilities"] = cal.get("probabilities")
        rows.append(row)
    summary = {
        "voice_win_cand": mean(win),
        "adds_facts_cand": mean(adds_c),
        "adds_facts_kept": mean(adds_k),
        "invented_cand": mean([p["measured"]["invented_cand"] for p in pieces]),
        "invented_kept": mean([p["measured"]["invented_kept"] for p in pieces]),
        "level_cand": mean(lvl_c),
        "level_kept": mean(lvl_k),
        "level_real": mean(lvl_real),
        "copied_cand": mean([p["measured"]["copied_cand"] for p in pieces]),
    }
    return rows, summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--kept", required=True, help="run report holding the kept version's texts")
    ap.add_argument("--kept-field", default="adapter")
    ap.add_argument("--candidate", required=True, help="run report holding the candidate's texts")
    ap.add_argument("--cand-field", default="adapter")
    ap.add_argument("--ledger", required=True, help="JSON-lines file this round is appended to")
    ap.add_argument("--label", required=True, help="what changed in the candidate, in a few words")
    ap.add_argument("--bar", type=float, default=0.6)
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--dry-run", action="store_true", help="print measured numbers and request count only")
    args = ap.parse_args(argv)

    kept = {s["title"]: s for s in json.loads(Path(args.kept).read_text())["samples"]}
    cand = {s["title"]: s for s in json.loads(Path(args.candidate).read_text())["samples"]}
    pieces = build_pieces(kept, cand, args.kept_field, args.cand_field)
    if not pieces:
        print("error: the two reports share no held-out piece", file=sys.stderr)
        return 2
    print(f"pieces: {len(pieces)}; Jev requests: {len(pieces) * 3}", file=sys.stderr)
    if args.dry_run:
        print(json.dumps([{"title": p["title"], **p["measured"]} for p in pieces], indent=2))
        return 0

    import jev_transport

    rows, summary = judge(pieces, args.timeout, jev_transport.evaluate_packed)
    result = verdict(summary, args.bar)
    entry = {
        "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "label": args.label,
        "kept": f"{args.kept}:{args.kept_field}",
        "candidate": f"{args.candidate}:{args.cand_field}",
        "bar": args.bar,
        "verdict": result,
        "summary": summary,
        "pieces": rows,
    }
    with Path(args.ledger).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    print(json.dumps({"verdict": result, **summary}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
