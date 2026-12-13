"""Create silent phone playback and evenly sampled review frames from a final encode."""

import argparse
import json
import math
import subprocess
from pathlib import Path


def samples(seconds: float, proof: float, last: float) -> list[float]:
    """Include the first frame, a half-second cadence, the proof and the final frame."""
    if not math.isfinite(seconds) or not 0 <= proof < seconds:
        raise ValueError("Proof time must fall inside the video")
    step = max(0.5, seconds / 100)
    times = {i * step for i in range(math.ceil(seconds / step))}
    return sorted({min(t, last) for t in times | {proof, last}})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--proof", required=True, type=float)
    args = parser.parse_args()
    src = str(args.video.resolve(strict=True))
    probe = subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", src])
    data = json.loads(probe)
    video = next(stream for stream in data["streams"] if stream["codec_type"] == "video")
    duration = float(video.get("duration") or data["format"]["duration"])
    # Use the final displayed timestamp even for variable-rate captures.
    stamps = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "frame=best_effort_timestamp_time",
                "-of",
                "json",
                src,
            ]
        )
    )["frames"]
    last = float(stamps[-1]["best_effort_timestamp_time"]) - float(stamps[0]["best_effort_timestamp_time"])
    # Seek slightly before the last timestamp to account for timebase rounding.
    last = max(0.0, last - 0.00001)
    times = samples(duration, args.proof, last)
    out = args.output
    out.mkdir(parents=True, exist_ok=False)
    (out / "metadata.json").write_bytes(probe)
    (out / "times.json").write_text(json.dumps(times), encoding="utf-8")
    base = ["ffmpeg", "-loglevel", "error", "-nostdin", "-n"]

    def render(*options: str) -> None:
        subprocess.run([*base, *options], check=True)

    render("-i", src, "-map", "0:v:0", "-an", "-vf", "scale=360:-2", "-pix_fmt", "yuv420p", str(out / "muted.mp4"))
    for i, t in enumerate(times):
        frame = out / f"frame-{i:03d}.jpg"
        render("-ss", str(t), "-i", src, "-frames:v", "1", "-vf", "scale=240:-2", str(frame))
        if not frame.is_file():
            raise ValueError(f"No decoded frame at {t} seconds")
    render(
        "-i",
        str(out / "frame-%03d.jpg"),
        "-vf",
        f"tile=5x{math.ceil(len(times) / 5)}",
        "-frames:v",
        "1",
        str(out / "sheet.jpg"),
    )
    render("-ss", str(min(last, args.proof)), "-i", src, "-frames:v", "1", str(out / "proof.png"))
    for name in ("muted.mp4", "sheet.jpg", "proof.png"):
        if not (out / name).stat().st_size:
            raise ValueError(f"Empty output: {name}")


if __name__ == "__main__":
    main()
