#!/usr/bin/env python3
"""Calibrate the visual judge on your own screenshots; rerun after any model or provider change.

Subcommands:
    plant --image clean.png --out-dir DIR
        Write planted-defect variants of one clean screenshot: overlap, cutoff, empty, small, wiped
        (wiped is the no-defect control for the variants that clear the lower screen).
    run --config cal.json --out-dir DIR [--provider gemini] [--resolution medium] [--workers 4]
        Run the battery and write summary.json, summary.md, and results.jsonl under
        DIR/<provider>-<model>-<date>/.

Config (paths absolute, ~-prefixed, or relative to the config file):
    {
      "context": {"user_request": "...", "product": "..."},
      "identical": ["a.png", "b.png"],
      "pairs": [{"name": "board", "before": "b0.png", "after": "b1.png", "kind": "obvious"}],
      "planted": [{"image": "x-overlap.png", "truth": {"overlap": 1, "cutoff": 0}}],
      "stability": ["x-clean.png"], "repeats": 3
    }

What it measures, and what each number feeds:
    floor        `better`/`worse` on identical images, both orders -> visual_compare floor and Policy
    direction    forward and swapped means per pair, verdict, order swing -> is the keep bar reachable
    detection    hit rate and false flags at 0.5 per defect question -> which Nouls to trust vs measure in code
    stability    single-image ladder range over repeats -> how much a ladder move means
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import visual_compare as vc

DEFECTS = {
    "overlap": "True when, in the image, letters of two different pieces of text (or a control and text) collide or "
    "sit on top of each other so that either one is harder to read. A badge, tooltip, coach note or toast that sits "
    "cleanly beside or above other text without letters colliding does not count. False otherwise.",
    "cutoff": "True when, in the image, text or a control is cut off where the content is not meant to scroll. "
    "Ignore content cut by the image edges. False otherwise.",
    "empty_panel": "True when the image shows a panel, chart or card that is visibly empty or still loading where "
    "content should be. False otherwise.",
    "small_text": "True when the image shows text a phone user would have to zoom to read. False otherwise.",
}


# ---------------------------------------------------------------- plant


def plant(image: str | Path, out_dir: str | Path) -> dict[str, str]:
    """Write planted-defect variants of a clean screenshot. Returns {variant: path}."""
    from PIL import Image, ImageDraw, ImageFont

    def font(bold: bool, size: int) -> Any:
        name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
        for base in ("/usr/share/fonts/truetype/dejavu", "/Library/Fonts", "C:/Windows/Fonts"):
            p = Path(base) / name
            if p.exists():
                return ImageFont.truetype(str(p), size)
        return ImageFont.load_default(size)

    src = Path(image)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    im = Image.open(src).convert("RGB")
    w, h = im.size
    bg = im.getpixel((min(8, w - 1), h // 2))
    gray = im.convert("L")

    def quiet_row(y0: int, y1: int) -> int:
        best = (float("inf"), y0)
        for y in range(y0, y1, 2):
            v = [gray.getpixel((x, y)) for x in range(0, w, max(1, w // 120))]
            m = sum(v) / len(v)
            best = min(best, (sum((a - m) ** 2 for a in v), y))
        return best[1]

    def text_row(y0: int, y1: int) -> int:
        best = (-1, y0)
        for y in range(y0, y1, 4):
            n = sum(1 for x in range(w // 18, w - w // 18, 3) if gray.getpixel((x, y)) > 170)
            best = max(best, (n, y))
        return best[1]

    s = w / 720  # scale planted sizes to the capture width
    q = quiet_row(int(h * 0.45), int(h * 0.62))
    paths: dict[str, str] = {}

    def save(name: str, img: Any) -> None:
        p = out / f"{src.stem}-{name}.png"
        img.save(p)
        paths[name] = str(p)

    def wiped() -> Any:
        a = im.copy()
        ImageDraw.Draw(a).rectangle((0, q, w, h), fill=bg)
        return a

    a = im.copy()
    y = text_row(int(h * 0.3), int(h * 0.6))
    ImageDraw.Draw(a).text(
        (60 * s, y - 14 * s), "Top scorers this season", font=font(True, int(34 * s)), fill=(235, 235, 235)
    )
    save("overlap", a)

    a = wiped()
    pill = Image.new("RGB", (int(330 * s), int(64 * s)), (40, 44, 56))
    ImageDraw.Draw(pill).text(
        (18 * s, 12 * s), "Season leaderboard highlights", font=font(True, int(32 * s)), fill=(245, 200, 80)
    )
    a.paste(pill, (int(40 * s), q + int(40 * s)))
    save("cutoff", a)

    a = wiped()
    d = ImageDraw.Draw(a)
    d.text((44 * s, q + 20 * s), "SEASON LEADERS", font=font(True, int(34 * s)), fill=(245, 200, 80))
    d.rectangle((40 * s, q + 80 * s, w - 40 * s, q + 380 * s), outline=(90, 95, 110), width=3, fill=(28, 31, 40))
    save("empty", a)

    a = wiped()
    d = ImageDraw.Draw(a)
    d.rectangle((24 * s, q + 10 * s, w - 24 * s, q + 190 * s), fill=(28, 31, 40))
    lines = [
        "Recorded rating snapshots. Contributions use recorded snapshot changes.",
        "They are never assigned to single rounds. Population: everyone whose rating moved.",
        "Ranks are against every player in the database. Updated after each match.",
    ]
    for i, line in enumerate(lines):
        d.text((44 * s, q + (30 + i * 18) * s), line, font=font(False, max(8, int(11 * s))), fill=(170, 175, 185))
    save("small", a)

    save("wiped", wiped())
    return paths


# ---------------------------------------------------------------- battery


def _resolve(base: Path, p: str) -> str:
    q = Path(p).expanduser()
    return str(q if q.is_absolute() else (base / q).resolve())


def single_request(path: str, context: dict[str, Any], questions: dict[str, Any], tag: str) -> tuple[dict, dict, dict]:
    state = {**context, "image_edges": vc.EDGES, "image_legend": {"screen": "one screenshot"}, "run_id": tag}
    return state, questions, {"screen": path}


def run_battery(
    config: dict[str, Any], base: Path, ask: vc.AskFn, workers: int = 4
) -> tuple[dict[str, Any], list[dict]]:
    """Run every configured test. Returns (summary, raw rows)."""
    ctx = dict(config.get("context") or {})
    vc.check_neutral(ctx)
    jobs: list[tuple[str, dict[str, Any], tuple[dict, dict, dict]]] = []
    kw = {
        "trait": config.get("trait", "overall polish"),
        "context": ctx,
        "viewport": config.get("viewport", "screenshot"),
    }

    for p in config.get("identical", []):
        p = _resolve(base, p)
        for o in (False, True):
            jobs.append(
                (
                    "floor",
                    {"image": Path(p).name, "cand_first": o},
                    vc.pair_request([p], [p], cand_first=o, tag=f"id:{p}:{o}", **kw),
                )
            )
    for pair in config.get("pairs", []):
        b, a = _resolve(base, pair["before"]), _resolve(base, pair["after"])
        for role, kept, cand in (("forward", b, a), ("swapped", a, b)):
            for o in (False, True):
                meta = {"name": pair["name"], "kind": pair.get("kind", ""), "role": role, "cand_first": o}
                jobs.append(
                    (
                        "pair",
                        meta,
                        vc.pair_request([kept], [cand], cand_first=o, tag=f"{pair['name']}:{role}:{o}", **kw),
                    )
                )
    dq = {k: {"type": "noul", "instructions": v} for k, v in (config.get("defects") or DEFECTS).items()}
    dq["ladder"] = {
        "type": "score",
        "instructions": {"question": "Where does the screen image sit on this polish ladder?"},
        "criteria": vc.LADDER,
    }
    for item in config.get("planted", []):
        p = _resolve(base, item["image"])
        jobs.append(
            ("planted", {"image": Path(p).name, "truth": item.get("truth", {})}, single_request(p, ctx, dq, f"pl:{p}"))
        )
    for p in config.get("stability", []):
        p = _resolve(base, p)
        for r in range(int(config.get("repeats", 3))):
            jobs.append(("stability", {"image": Path(p).name, "rep": r}, single_request(p, ctx, dq, f"st:{p}:{r}")))

    def one(job: tuple[str, dict[str, Any], tuple[dict, dict, dict]]) -> dict[str, Any]:
        test, meta, req = job
        try:
            resp = ask(*req)
            return {
                "test": test,
                "meta": meta,
                "answers": resp.get("answers"),
                "usage": resp.get("usage"),
                "_meta": resp.get("_meta"),
                "model": resp.get("model"),
            }
        except Exception as exc:  # a failed request is reported, never silently dropped
            return {"test": test, "meta": meta, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}

    with ThreadPoolExecutor(max_workers=max(1, min(workers, 4))) as ex:
        rows = list(ex.map(one, jobs))
    return summarize(rows), rows


def _n(row: dict[str, Any], key: str) -> float:
    return float(row["answers"][key]["noul"])


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok = [r for r in rows if r.get("answers")]
    out: dict[str, Any] = {"requests": len(rows), "errors": len(rows) - len(ok)}
    out["input_tokens"] = sum(int((r.get("usage") or {}).get("input_tokens") or 0) for r in ok)
    out["providers"] = sorted({str((r.get("_meta") or {}).get("provider")) for r in ok})
    out["models"] = sorted({str(r.get("model")) for r in ok if r.get("model")})

    fl = [r for r in ok if r["test"] == "floor"]
    if fl:
        b, w = [_n(r, "better") for r in fl], [_n(r, "worse") for r in fl]
        out["floor"] = {
            "better_mean": round(statistics.mean(b), 3),
            "better_range": [round(min(b), 3), round(max(b), 3)],
            "worse_mean": round(statistics.mean(w), 3),
            "worse_range": [round(min(w), 3), round(max(w), 3)],
            "n": len(fl),
        }
    fb = out.get("floor", {}).get("better_mean", 0.31)
    fw = out.get("floor", {}).get("worse_mean", 0.31)

    pairs: dict[str, dict[str, Any]] = {}
    for r in (r for r in ok if r["test"] == "pair"):
        p = pairs.setdefault(
            r["meta"]["name"], {"kind": r["meta"]["kind"], "forward": [], "swapped": [], "worse_forward": []}
        )
        p[r["meta"]["role"]].append(round(_n(r, "better"), 3))
        if r["meta"]["role"] == "forward":
            p["worse_forward"].append(round(_n(r, "worse"), 3))
    for p in pairs.values():
        if p["forward"] and p["swapped"]:
            p["verdict"], p["reason"] = vc.decide(p["forward"], p["swapped"], p["worse_forward"], fb, fw)
            p["margin"] = round(statistics.mean(p["forward"]) - statistics.mean(p["swapped"]), 3)
            p["order_swing"] = round(max(p["forward"]) - min(p["forward"]), 3)
    out["direction"] = pairs

    det: dict[str, dict[str, int]] = {}
    for r in (r for r in ok if r["test"] == "planted"):
        for q, truth in r["meta"]["truth"].items():
            if q not in r["answers"]:
                continue
            d = det.setdefault(q, {"hits": 0, "positives": 0, "false_flags": 0, "negatives": 0})
            fired = _n(r, q) >= 0.5
            if truth:
                d["positives"] += 1
                d["hits"] += int(fired)
            else:
                d["negatives"] += 1
                d["false_flags"] += int(fired)
    out["detection"] = det

    stab: dict[str, list[float]] = {}
    for r in (r for r in ok if r["test"] == "stability"):
        stab.setdefault(r["meta"]["image"], []).append(float(r["answers"]["ladder"]["score"]))
    if stab:
        ranges = {k: round(max(v) - min(v), 3) for k, v in stab.items()}
        out["stability"] = {
            "ladder_range": ranges,
            "mean_range": round(statistics.mean(ranges.values()), 3),
            "max_range": max(ranges.values()),
        }
    return out


def to_markdown(s: dict[str, Any]) -> str:
    lines = [
        f"# Judge calibration ({', '.join(s.get('providers', []))}; {', '.join(s.get('models', [])) or 'model n/a'})",
        "",
        f"{s['requests']} requests, {s['errors']} errors, {s['input_tokens']} input tokens.",
        "",
    ]
    if "floor" in s:
        f = s["floor"]
        lines += [
            f"Identical-image floor (n={f['n']}): better {f['better_mean']} {f['better_range']}, worse {f['worse_mean']} {f['worse_range']}.",
            "",
        ]
    if s.get("direction"):
        lines += [
            "| Pair | Kind | Forward | Swapped | Margin | Order swing | Verdict |",
            "|---|---|---|---|---|---|---|",
        ]
        for n, p in s["direction"].items():
            lines.append(
                f"| {n} | {p['kind']} | {p['forward']} | {p['swapped']} | {p.get('margin')} | {p.get('order_swing')} | {p.get('verdict')} |"
            )
        lines.append("")
    if s.get("detection"):
        lines += ["| Defect question | Hits | False flags |", "|---|---|---|"]
        for q, d in s["detection"].items():
            lines.append(f"| {q} | {d['hits']}/{d['positives']} | {d['false_flags']}/{d['negatives']} |")
        lines.append("")
    if "stability" in s:
        lines.append(
            f"Single-image ladder range over repeats: mean {s['stability']['mean_range']}, max {s['stability']['max_range']}."
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("plant", help="write planted-defect variants of a clean screenshot")
    p1.add_argument("--image", required=True)
    p1.add_argument("--out-dir", required=True)
    p2 = sub.add_parser("run", help="run the calibration battery from a config file")
    p2.add_argument("--config", required=True)
    p2.add_argument("--out-dir", required=True)
    p2.add_argument("--provider", default="gemini", choices=["gemini", "jev"])
    p2.add_argument("--resolution", default="medium", choices=["low", "medium", "high"])
    p2.add_argument("--workers", type=int, default=4)
    args = ap.parse_args(argv)
    if args.cmd == "plant":
        print(json.dumps(plant(args.image, args.out_dir), indent=1))
        return 0
    cfg_path = Path(args.config).expanduser()
    cfg = json.loads(cfg_path.read_text())
    summary, rows = run_battery(cfg, cfg_path.parent, vc.default_ask(args.provider, args.resolution), args.workers)
    model = (summary.get("models") or ["unknown"])[0].replace("/", "_")
    out = Path(args.out_dir) / f"{args.provider}-{model}-{dt.date.today().isoformat()}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    (out / "summary.md").write_text(to_markdown(summary))
    with (out / "results.jsonl").open("w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    print(to_markdown(summary))
    print(f"written: {out}")
    return 0 if summary["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
