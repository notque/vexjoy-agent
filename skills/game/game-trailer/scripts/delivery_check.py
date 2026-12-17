#!/usr/bin/env python3
"""Machine checks on a finished video before it is sent or uploaded.

Three subcommands, each printing one JSON report and exiting 1 when a check fails:

  frames FILE [--fps N] [--cuts 0,4.5,12] [--strict-dup]
      Decodes every frame at 160x90 greyscale with ffmpeg's showinfo filter. Checks:
      - timing: frame i is presented at i/fps (within half a frame), so nothing was dropped,
        doubled or retimed;
      - blank flashes: a run of near-uniform frames (stdev < --blank-stdev) shorter than
        --min-blank-run that is not at the start or end; a deliberate fade or black card is longer;
      - stutters: a frame that barely differs from the previous one (mean absolute difference
        below --still, in 0-255 grey levels) while the frames on both sides move by more than
        --move, the signature of a stalled capture or a dropped-and-repeated frame; lossy encoding
        keeps a repeated frame near 0.01-0.06 levels, so exact hashes would miss it. Long still runs
        (title cards, holds) are reported, not failed, unless --strict-dup;
      - cuts on keyframes: each time in --cuts lands on a keyframe, so stream-copy edits and
        seeking start clean.
  packets A B
      Hashes every encoded video packet of both files (ffmpeg framemd5, stream copy, no decode)
      and compares them in order. Use after a sound-only remux or a container change to prove
      the picture is byte-identical.
  stems MIX STEM [STEM ...] [--tolerance 2e-4]
      Decodes the mix and the stems to 32-bit float and checks that the stems add up to the mix
      sample for sample (largest difference at or below --tolerance, in full-scale units).

ffmpeg comes from --ffmpeg, the FFMPEG environment variable, PATH, or the imageio-ffmpeg package.
Thresholds are warning levels: a pass locates no suspects, it does not prove the cut looks right.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass

SHOWINFO = re.compile(r"n:\s*(?P<n>\d+)\s+pts:\s*(?P<pts>-?\d+)\s+pts_time:(?P<t>-?[\d.]+).*?iskey:(?P<key>[01])")
W, H = 160, 90
FPS = re.compile(r"Video:.*?,\s*([\d.]+)\s*fps")


@dataclass
class Frame:
    n: int
    t: float
    key: bool
    stdev: float = 0.0
    diff: float = float("inf")  # mean absolute difference from the previous frame, grey levels


def find_ffmpeg(explicit: str | None) -> str:
    for cand in (explicit, os.environ.get("FFMPEG"), shutil.which("ffmpeg")):
        if cand:
            return cand
    try:
        import imageio_ffmpeg  # type: ignore[import-not-found]

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        sys.exit(json.dumps({"ok": False, "reason": "ffmpeg_not_found"}))


def parse_showinfo(text: str) -> tuple[list[Frame], float | None]:
    frames = [Frame(int(m["n"]), float(m["t"]), m["key"] == "1") for m in SHOWINFO.finditer(text)]
    fps_match = FPS.search(text)
    return frames, float(fps_match.group(1)) if fps_match else None


def check_frames(
    frames: list[Frame],
    fps: float,
    cuts: list[float],
    blank_stdev: float = 0.5,
    min_blank_run: int = 3,
    still: float = 0.25,
    move: float = 1.0,
    strict_dup: bool = False,
) -> dict:
    problems: list[dict] = []
    if not frames:
        return {"ok": False, "frames": 0, "problems": [{"reason": "no_frames_decoded"}]}

    half = 0.5 / fps
    for i, f in enumerate(frames):
        if abs(f.t - frames[0].t - i / fps) > half:
            problems.append({"reason": "timing", "frame": i, "pts_time": f.t, "expected": round(i / fps, 6)})
            break  # one offset shifts every later frame; report the first

    last = len(frames) - 1
    i = 0
    while i <= last:
        if frames[i].stdev < blank_stdev:
            j = i
            while j + 1 <= last and frames[j + 1].stdev < blank_stdev:
                j += 1
            run = j - i + 1
            if i > 0 and j < last and run < min_blank_run:
                problems.append({"reason": "blank_flash", "first": i, "last": j, "frames": run})
            i = j + 1
        else:
            i += 1

    holds: list[dict] = []
    i = 1
    while i <= last:
        if frames[i].diff < still:
            j = i
            while j + 1 <= last and frames[j + 1].diff < still:
                j += 1
            run = j - i + 2  # frames in the still run, including the first
            moving_around = i - 1 > 0 and j < last and frames[i - 1].diff > move and frames[j + 1].diff > move
            if run == 2 and moving_around:
                problems.append({"reason": "stutter", "frame": i, "time": round(frames[i].t, 4)})
            else:
                holds.append({"first": i - 1, "last": j, "frames": run})
                if strict_dup:
                    problems.append({"reason": "still_run", "first": i - 1, "last": j, "frames": run})
            i = j + 1
        else:
            i += 1

    for cut in cuts:
        idx = round(cut * fps)
        if idx > last:
            problems.append({"reason": "cut_past_end", "cut": cut})
        elif not frames[idx].key:
            problems.append({"reason": "cut_not_keyframe", "cut": cut, "frame": idx})

    return {
        "ok": not problems,
        "frames": len(frames),
        "fps": fps,
        "keyframes": sum(f.key for f in frames),
        "holds": holds[:20],
        "problems": problems,
    }


def run_frames(args: argparse.Namespace) -> dict:
    ff = find_ffmpeg(args.ffmpeg)
    import numpy as np

    proc = subprocess.run(
        [
            ff,
            "-hide_banner",
            "-i",
            args.file,
            "-map",
            "0:v:0",
            "-vf",
            f"scale={W}:{H},format=gray,showinfo",
            "-fps_mode",
            "passthrough",
            "-f",
            "rawvideo",
            "-",
        ],
        capture_output=True,
    )
    frames, probed = parse_showinfo(proc.stderr.decode("utf-8", "replace"))
    pix = np.frombuffer(proc.stdout, np.uint8)
    if pix.size != len(frames) * W * H:
        return {"ok": False, "reason": "decode_mismatch", "frames": len(frames), "bytes": int(pix.size)}
    pix = pix.reshape(-1, H, W).astype(np.float32)
    for i, f in enumerate(frames):
        f.stdev = float(pix[i].std())
        if i:
            f.diff = float(np.abs(pix[i] - pix[i - 1]).mean())
    fps = args.fps or probed
    if not fps:
        return {"ok": False, "reason": "fps_unknown_pass_--fps"}
    cuts = [float(c) for c in args.cuts.split(",") if c.strip()] if args.cuts else []
    report = check_frames(
        frames, fps, cuts, args.blank_stdev, args.min_blank_run, args.still, args.move, args.strict_dup
    )
    report["file"] = args.file
    return report


def packet_hashes(ff: str, path: str) -> list[str]:
    out = subprocess.run(
        [ff, "-v", "error", "-i", path, "-map", "0:v:0", "-c", "copy", "-f", "framemd5", "-"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [line.rsplit(",", 1)[1].strip() for line in out.splitlines() if line and not line.startswith("#")]


def run_packets(args: argparse.Namespace) -> dict:
    ff = find_ffmpeg(args.ffmpeg)
    a, b = packet_hashes(ff, args.a), packet_hashes(ff, args.b)
    first = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), None)
    ok = first is None and len(a) == len(b) and len(a) > 0
    report = {"ok": ok, "packets_a": len(a), "packets_b": len(b)}
    if first is not None:
        report["first_mismatch"] = first
    if len(a) != len(b):
        report["reason"] = "packet_count_differs"
    return report


def decode_f32(ff: str, path: str, channels: int, rate: int):
    import numpy as np

    raw = subprocess.run(
        [ff, "-v", "error", "-i", path, "-f", "f32le", "-ac", str(channels), "-ar", str(rate), "-"],
        capture_output=True,
        check=True,
    ).stdout
    return np.frombuffer(raw, dtype="<f4")


def run_stems(args: argparse.Namespace) -> dict:
    import numpy as np

    ff = find_ffmpeg(args.ffmpeg)
    mix = decode_f32(ff, args.mix, args.channels, args.rate)
    total = np.zeros_like(mix, dtype=np.float64)
    lengths = {}
    for stem in args.stems:
        s = decode_f32(ff, stem, args.channels, args.rate)
        lengths[stem] = len(s)
        n = min(len(s), len(total))
        total[:n] += s[:n]
    diff = float(np.max(np.abs(total - mix))) if len(mix) else float("inf")
    ok = diff <= args.tolerance and all(v == len(mix) for v in lengths.values())
    return {
        "ok": ok,
        "max_abs_diff": diff,
        "tolerance": args.tolerance,
        "mix_samples": len(mix),
        "stem_samples": lengths,
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--ffmpeg")
    sub = p.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("frames")
    f.add_argument("file")
    f.add_argument("--fps", type=float)
    f.add_argument("--cuts", help="comma-separated cut times in seconds")
    f.add_argument("--blank-stdev", type=float, default=0.5)
    f.add_argument("--min-blank-run", type=int, default=3)
    f.add_argument("--still", type=float, default=0.25)
    f.add_argument("--move", type=float, default=1.0)
    f.add_argument("--strict-dup", action="store_true")

    k = sub.add_parser("packets")
    k.add_argument("a")
    k.add_argument("b")

    s = sub.add_parser("stems")
    s.add_argument("mix")
    s.add_argument("stems", nargs="+")
    s.add_argument("--tolerance", type=float, default=2e-4)
    s.add_argument("--channels", type=int, default=2)
    s.add_argument("--rate", type=int, default=48000)

    args = p.parse_args(argv)
    report = {"frames": run_frames, "packets": run_packets, "stems": run_stems}[args.cmd](args)
    print(json.dumps(report, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
