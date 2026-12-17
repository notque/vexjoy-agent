"""Unit tests for skills/game/game-trailer/scripts/delivery_check.py frame logic (no ffmpeg needed)."""

import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "delivery_check", REPO_ROOT / "skills/game/game-trailer/scripts/delivery_check.py"
)
dc = importlib.util.module_from_spec(_spec)
sys.modules["delivery_check"] = dc  # dataclasses look the module up by name
_spec.loader.exec_module(dc)

FPS = 24.0


def clip(n=48, key_every=12):
    """A moving clip: every frame differs from the last by 3 grey levels."""
    return [dc.Frame(i, i / FPS, i % key_every == 0, stdev=60.0, diff=3.0 if i else float("inf")) for i in range(n)]


def reasons(report):
    return [p["reason"] for p in report["problems"]]


def test_clean_clip_passes():
    report = dc.check_frames(clip(), FPS, [0.0, 1.0])
    assert report["ok"], report
    assert report["frames"] == 48
    assert report["keyframes"] == 4


def test_empty_decode_fails():
    assert reasons(dc.check_frames([], FPS, [])) == ["no_frames_decoded"]


def test_timestamp_gap_is_reported_once():
    frames = clip()
    del frames[21]
    for f in frames[21:]:
        f.n -= 1
    report = dc.check_frames(frames, FPS, [])
    assert reasons(report) == ["timing"]
    assert report["problems"][0]["frame"] == 21


def test_repeated_frame_inside_motion_is_a_stutter():
    frames = clip()
    frames[21].diff = 0.03  # lossy re-encode of a repeated frame
    report = dc.check_frames(frames, FPS, [])
    assert reasons(report) == ["stutter"]
    assert report["problems"][0]["frame"] == 21


def test_slow_pan_is_not_a_stutter():
    frames = clip()
    for f in frames[1:]:
        f.diff = 0.4  # slow movement stays above --still
    frames[21].diff = 0.2  # neighbours do not exceed --move
    assert dc.check_frames(frames, FPS, [])["ok"]


def test_title_hold_is_reported_not_failed():
    frames = clip()
    for f in frames[10:34]:
        f.diff = 0.0
    report = dc.check_frames(frames, FPS, [])
    assert report["ok"]
    assert report["holds"] == [{"first": 9, "last": 33, "frames": 25}]
    assert reasons(dc.check_frames(frames, FPS, [], strict_dup=True)) == ["still_run"]


def test_single_black_frame_mid_clip_is_a_flash():
    frames = clip()
    frames[30].stdev = 0.0
    report = dc.check_frames(frames, FPS, [])
    assert reasons(report) == ["blank_flash"]


def test_black_open_and_long_fade_are_allowed():
    frames = clip()
    for f in frames[:6] + frames[20:26]:
        f.stdev = 0.1
    assert dc.check_frames(frames, FPS, [])["ok"]


def test_cut_off_keyframe_and_past_end():
    report = dc.check_frames(clip(), FPS, [0.75, 5.0])
    assert reasons(report) == ["cut_not_keyframe", "cut_past_end"]


def test_parse_showinfo_reads_time_key_and_fps():
    text = (
        "  Stream #0:0: Video: h264 (High), yuv420p, 320x180, 263 kb/s, 24 fps, 24 tbr\n"
        "[Parsed_showinfo_2 @ 0] n:   0 pts:      0 pts_time:0       duration: 512 fmt:gray iskey:1 type:I "
        "checksum:90F3CA68 mean:[122] stdev:[65.6]\n"
        "[Parsed_showinfo_2 @ 0] n:   1 pts:    512 pts_time:0.0416667 duration: 512 fmt:gray iskey:0 type:P "
        "checksum:12345678 mean:[121] stdev:[64.0]\n"
    )
    frames, fps = dc.parse_showinfo(text)
    assert fps == 24.0
    assert [(f.n, f.key) for f in frames] == [(0, True), (1, False)]
    assert abs(frames[1].t - 1 / 24) < 1e-6
