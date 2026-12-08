#!/usr/bin/env python3
"""Judge a visual before/after with the decisions layer, using the four-way protocol.

One call answers "should this visual change be kept?" from screenshots. It runs:

1. A hash guard: identical kept and candidate pixels are refused (nothing to judge).
2. A neutral-state guard: state keys that describe the change are refused, because a
   description of the change sways the verdict on subtle changes (a real regression
   read 0.68 "better" with a flattering note).
3. An identical-image control (kept vs kept, both orders): the noise floor for the
   `better` and `worse` Nouls on this screen and provider.
4. Four comparison asks: both image orders, with the roles as given (forward) and
   with the roles swapped (the candidate presented as kept). A change the judge
   really sees reads high forward and low swapped.
5. One Score request per version on the polish ladder, one version per request, so
   no other image contaminates it.

The verdict (`keep`, `revert`, `undetectable`, `undecided`) comes from a pure policy
function with named thresholds. Thresholds are the Gemini calibration of 2026-12-07
(`references/images.md`, "Judge calibration"); re-measure with `judge_calibration.py`
after a model or provider change.

Usage:
    visual_compare.py --kept k1.png [--kept k2.png] --cand c1.png [--cand c2.png] \
        --trait "overall polish" [--context ctx.json] [--provider gemini] \
        [--resolution medium] [--log run.jsonl] [--out result.json]

Image tiles pair up by position: the n-th --kept with the n-th --cand.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parents[4] / "scripts"

LADDER = [
    {
        "summary": "Broken",
        "signals": [
            "something on screen is visibly wrong: overlapping or cut-off text, content spilling off the side, "
            "an empty panel where content belongs, an error"
        ],
    },
    {
        "summary": "Rough",
        "signals": [
            "nothing broken, but it reads unfinished: cramped or uneven spacing, misaligned edges, inconsistent "
            "type sizes, tiny low-contrast text, controls that look like plain text, no clear first thing to look at"
        ],
    },
    {
        "summary": "Clean",
        "signals": ["aligned and consistent, one clear focal point, readable text, but generic: flat hierarchy"],
    },
    {
        "summary": "Polished",
        "signals": [
            "clean plus deliberate hierarchy and rhythm, confident type scale, nothing a user would call unfinished"
        ],
    },
]

EDGES = "Image edges are viewport edges; content past them scrolls."

# State keys that describe the change. Any of these (case-insensitive, as a key at any depth) is refused.
CHANGE_KEYS = (
    "change",
    "changes",
    "changed",
    "what_changed",
    "what_changed_in_candidate",
    "change_note",
    "change_notes",
    "diff",
    "patch",
    "fix",
    "fixes",
    "improvement",
    "improvements",
    "expected",
    "hypothesis",
)


@dataclass(frozen=True)
class Policy:
    """Keep/revert thresholds (Gemini, 2026-12-07 calibration)."""

    keep_forward_min: float = 0.60  # mean forward `better` must reach this
    keep_margin_min: float = 0.35  # forward mean minus swapped mean
    revert_margin_min: float = 0.35  # swapped mean minus forward mean
    worse_over_floor_max: float = 0.15  # forward `worse` may exceed the identical-image floor by this much
    worse_revert_over_floor: float = 0.30  # forward `worse` this far over the floor reverts
    detect_band: float = 0.10  # forward and swapped both within this of the floor: the judge cannot see it
    detect_margin_max: float = 0.15  # ... and within this of each other


DEFAULT_POLICY = Policy()


class CompareError(ValueError):
    """Raised for an invalid comparison request (identical tiles, change-describing state, bad tiles)."""


@dataclass
class Result:
    verdict: str
    reason: str
    forward: list[float]
    swapped: list[float]
    forward_mean: float
    swapped_mean: float
    margin: float
    order_swing: float
    worse_forward: list[float]
    worse_forward_mean: float
    floor_better: float
    floor_worse: float
    ladder_kept: dict[str, Any] | None
    ladder_cand: dict[str, Any] | None
    providers: list[str] = field(default_factory=list)
    input_tokens: int = 0
    requests: int = 0


AskFn = Callable[[dict[str, Any], dict[str, Any], dict[str, str]], dict[str, Any]]


def sha1(path: str | Path) -> str:
    return hashlib.sha1(Path(path).read_bytes()).hexdigest()


def check_tiles(kept: list[str], cand: list[str]) -> list[bool]:
    """Return per-tile `changed` flags; raise when the lists mismatch or nothing changed."""
    if not kept or len(kept) != len(cand):
        raise CompareError(f"need the same number of kept and candidate tiles (got {len(kept)} and {len(cand)})")
    changed = [sha1(k) != sha1(c) for k, c in zip(kept, cand, strict=True)]
    if not any(changed):
        raise CompareError("kept and candidate tiles are byte-identical: the change did not render, nothing to judge")
    return changed


def check_neutral(context: Any, path: str = "context") -> None:
    """Refuse state that describes the change: the judge must see pixels, not a claim."""
    if isinstance(context, dict):
        for key, value in context.items():
            if str(key).lower() in CHANGE_KEYS:
                raise CompareError(
                    f"`{path}.{key}` describes the change; remove it (a change note sways verdicts on subtle changes)"
                )
            check_neutral(value, f"{path}.{key}")
    elif isinstance(context, list):
        for i, value in enumerate(context):
            check_neutral(value, f"{path}[{i}]")


def default_ask(provider: str = "gemini", resolution: str = "medium", timeout: float = 180) -> AskFn:
    """Build an ask function on the decisions layer. Images go as `Media` on Gemini, `JevImage` on Jev."""
    sys.path.insert(0, str(SCRIPTS))
    import decisions

    def ask(state: dict[str, Any], questions: dict[str, Any], images: dict[str, str]) -> dict[str, Any]:
        st = dict(state)
        media = None
        if provider == "jev":
            from jev_images import JevImage

            st["images"] = {label: JevImage(path) for label, path in images.items()}
        else:
            media = [decisions.Media(path, label, resolution=resolution) for label, path in images.items()]
        return decisions.evaluate_packed(st, questions, timeout=timeout, provider=provider, media=media)

    return ask


def _noul(resp: dict[str, Any], key: str) -> float:
    return float(resp["answers"][key]["noul"])


def _score(resp: dict[str, Any], key: str) -> dict[str, Any]:
    a = resp["answers"][key]
    return {
        "score": round(float(a["score"]), 3),
        "p": {str(k): round(float(v), 3) for k, v in (a.get("probabilities") or {}).items()},
    }


def _legend(images: dict[str, str], viewport: str) -> dict[str, str]:
    return {label: f"{label.split('_')[1]} {label.split('_')[2]}, {viewport}" for label in images}


def pair_request(
    kept: list[str],
    cand: list[str],
    *,
    cand_first: bool,
    trait: str,
    context: dict[str, Any],
    viewport: str,
    tag: str,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, str]]:
    """Build one neutral A/B request asking whether the candidate reads better and whether anything got worse."""
    first, second = (cand, kept) if cand_first else (kept, cand)
    cl, kl = ("A", "B") if cand_first else ("B", "A")
    images: dict[str, str] = {}
    for letter, tiles in (("A", first), ("B", second)):
        for i, path in enumerate(tiles, 1):
            images[f"image_{letter}_tile{i}"] = path
    state = {
        **context,
        "image_edges": EDGES,
        "image_legend": _legend(images, viewport),
        "versions": {f"version {kl}": "the kept version", f"version {cl}": "the candidate"},
        "run_id": tag,
    }
    questions = {
        "better": {
            "type": "noul",
            "instructions": f"True when version {cl} (the candidate) reads better than version {kl} (the kept "
            f"version) on {trait}. False when it is the same or worse.",
        },
        "worse": {
            "type": "noul",
            "instructions": f"True when anything in version {cl} (the candidate) got worse than version {kl} or "
            "would block shipping. False otherwise.",
        },
    }
    return state, questions, images


def ladder_request(
    tiles: list[str], *, context: dict[str, Any], viewport: str, tag: str, ladder: list[dict[str, Any]]
) -> tuple[dict[str, Any], dict[str, Any], dict[str, str]]:
    """One version alone on the ladder: no other version's image in the request."""
    images = {f"screen_tile{i}": p for i, p in enumerate(tiles, 1)}
    state = {
        **context,
        "image_edges": EDGES,
        "image_legend": {k: viewport for k in images},
        "run_id": tag,
    }
    questions = {
        "ladder": {
            "type": "score",
            "instructions": {"question": "Where do these screen images sit on this polish ladder?"},
            "criteria": ladder,
        }
    }
    return state, questions, images


def decide(
    forward: list[float],
    swapped: list[float],
    worse_forward: list[float],
    floor_better: float,
    floor_worse: float,
    policy: Policy = DEFAULT_POLICY,
) -> tuple[str, str]:
    """Pure keep/revert policy over the four-way asks and the identical-image floor."""
    fm, sm = statistics.mean(forward), statistics.mean(swapped)
    wm = statistics.mean(worse_forward)
    margin = fm - sm
    if (
        abs(fm - floor_better) <= policy.detect_band
        and abs(sm - floor_better) <= policy.detect_band
        and abs(margin) <= policy.detect_margin_max
    ):
        return "undetectable", (
            f"forward {fm:.2f} and swapped {sm:.2f} sit at the identical-image floor {floor_better:.2f}: the judge "
            "cannot see this change; decide from measurements and the owner's eye"
        )
    if -margin >= policy.revert_margin_min or wm >= floor_worse + policy.worse_revert_over_floor:
        return (
            "revert",
            f"swapped {sm:.2f} beats forward {fm:.2f}, or worse {wm:.2f} is far over floor {floor_worse:.2f}",
        )
    if (
        fm >= policy.keep_forward_min
        and margin >= policy.keep_margin_min
        and wm <= floor_worse + policy.worse_over_floor_max
    ):
        return (
            "keep",
            f"forward {fm:.2f}, swapped {sm:.2f} (margin {margin:.2f}), worse {wm:.2f} vs floor {floor_worse:.2f}",
        )
    return "undecided", (
        f"forward {fm:.2f}, swapped {sm:.2f} (margin {margin:.2f}), worse {wm:.2f} vs floor {floor_worse:.2f}: "
        "below the keep bar; sharpen the trait, crop to the changed region, or decide from measurements"
    )


def compare(
    kept: list[str],
    cand: list[str],
    *,
    trait: str = "overall polish",
    context: dict[str, Any] | None = None,
    ask: AskFn | None = None,
    viewport: str = "360x640 phone (rendered at 2x)",
    ladder: list[dict[str, Any]] | None = None,
    policy: Policy = DEFAULT_POLICY,
    floor: tuple[float, float] | None = None,
    log: Path | None = None,
) -> Result:
    """Run the four-way protocol. `floor` reuses a measured (better, worse) floor and skips the control asks."""
    context = dict(context or {})
    check_neutral(context)
    check_tiles(kept, cand)
    ask = ask or default_ask()
    ladder = ladder or LADDER
    rows: list[tuple[str, dict[str, Any]]] = []

    def run(tag: str, req: tuple[dict[str, Any], dict[str, Any], dict[str, str]]) -> dict[str, Any]:
        t0 = time.time()
        resp = ask(*req)
        rows.append((tag, resp))
        if log:
            entry = {
                "tag": tag,
                "secs": round(time.time() - t0, 2),
                "images": {k: Path(v).name for k, v in req[2].items()},
                "answers": resp.get("answers"),
                "usage": resp.get("usage"),
                "provider": (resp.get("_meta") or {}).get("provider"),
            }
            with log.open("a") as f:
                f.write(json.dumps(entry) + "\n")
        return resp

    kw = {"trait": trait, "context": context, "viewport": viewport}
    if floor is None:
        ctl = [
            run(f"floor:{int(o)}", pair_request(kept, kept, cand_first=o, tag=f"floor{int(o)}", **kw))
            for o in (False, True)
        ]
        floor = (statistics.mean(_noul(r, "better") for r in ctl), statistics.mean(_noul(r, "worse") for r in ctl))
    fwd = [
        run(f"forward:{int(o)}", pair_request(kept, cand, cand_first=o, tag=f"fwd{int(o)}", **kw))
        for o in (False, True)
    ]
    swp = [
        run(f"swapped:{int(o)}", pair_request(cand, kept, cand_first=o, tag=f"swp{int(o)}", **kw))
        for o in (False, True)
    ]
    lk = run("ladder:kept", ladder_request(kept, context=context, viewport=viewport, tag="ladder-kept", ladder=ladder))
    lc = run("ladder:cand", ladder_request(cand, context=context, viewport=viewport, tag="ladder-cand", ladder=ladder))

    forward = [round(_noul(r, "better"), 3) for r in fwd]
    swapped = [round(_noul(r, "better"), 3) for r in swp]
    worse = [round(_noul(r, "worse"), 3) for r in fwd]
    verdict, reason = decide(forward, swapped, worse, floor[0], floor[1], policy)
    fm, sm = statistics.mean(forward), statistics.mean(swapped)
    return Result(
        verdict=verdict,
        reason=reason,
        forward=forward,
        swapped=swapped,
        forward_mean=round(fm, 3),
        swapped_mean=round(sm, 3),
        margin=round(fm - sm, 3),
        order_swing=round(abs(forward[0] - forward[1]), 3),
        worse_forward=worse,
        worse_forward_mean=round(statistics.mean(worse), 3),
        floor_better=round(floor[0], 3),
        floor_worse=round(floor[1], 3),
        ladder_kept=_score(lk, "ladder"),
        ladder_cand=_score(lc, "ladder"),
        providers=sorted({str((r.get("_meta") or {}).get("provider")) for _, r in rows}),
        input_tokens=sum(int((r.get("usage") or {}).get("input_tokens") or 0) for _, r in rows),
        requests=len(rows),
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--kept", action="append", required=True, help="kept-version tile (repeat for more tiles)")
    ap.add_argument("--cand", action="append", required=True, help="candidate tile, paired by position with --kept")
    ap.add_argument("--trait", default="overall polish", help="the one trait judged by `better`")
    ap.add_argument("--context", help="JSON file: owner request, product, screen purpose, measured numbers")
    ap.add_argument("--viewport", default="360x640 phone (rendered at 2x)")
    ap.add_argument("--provider", default="gemini", choices=["gemini", "jev"])
    ap.add_argument("--resolution", default="medium", choices=["low", "medium", "high"])
    ap.add_argument("--floor", help="reuse a measured floor as BETTER,WORSE (skips the 2 control asks)")
    ap.add_argument("--log", help="append every request's answers to this JSONL file")
    ap.add_argument("--out", help="write the result JSON here")
    args = ap.parse_args(argv)
    context = json.loads(Path(args.context).read_text()) if args.context else {}
    floor = tuple(float(x) for x in args.floor.split(",")) if args.floor else None
    try:
        res = compare(
            args.kept,
            args.cand,
            trait=args.trait,
            context=context,
            ask=default_ask(args.provider, args.resolution),
            viewport=args.viewport,
            floor=floor,  # type: ignore[arg-type]
            log=Path(args.log) if args.log else None,
        )
    except CompareError as exc:
        print(json.dumps({"verdict": "refused", "reason": str(exc)}))
        return 2
    out = json.dumps(asdict(res), indent=1)
    if args.out:
        Path(args.out).write_text(out + "\n")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
