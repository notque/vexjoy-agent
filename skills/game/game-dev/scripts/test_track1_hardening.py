"""Targeted regression tests for Track 1 game-dev script hardening (Findings #4 & #11)."""

from __future__ import annotations

import concurrent.futures
import importlib.util
import io
import json
import logging
import os
import re
import subprocess
import sys
import types
import urllib.request
from pathlib import Path
from unittest import mock

import numpy as np
import pytest
from PIL import Image

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _load_module(filename: str, module_name: str):
    path = SCRIPTS_DIR / filename
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _stub_scipy_and_pygltflib(monkeypatch: pytest.MonkeyPatch) -> None:
    """Install lightweight stubs for optional scipy/pygltflib if absent."""
    if importlib.util.find_spec("scipy") is None:

        class _FakeRotation:
            def __init__(self, n: int):
                self._n = n

            @classmethod
            def from_euler(cls, _order, angles, **_kwargs):
                arr = np.asarray(angles)
                n = 1 if arr.ndim == 1 else arr.shape[0]
                return cls(n)

            @classmethod
            def from_matrix(cls, mats):
                arr = np.asarray(mats)
                n = 1 if arr.ndim == 2 else arr.shape[0]
                return cls(n)

            def as_matrix(self):
                return np.broadcast_to(np.eye(3, dtype=np.float32), (self._n, 3, 3)).copy()

            def as_euler(self, _order, **_kwargs):
                return np.zeros((self._n, 3), dtype=np.float32)

        scipy_mod = types.ModuleType("scipy")
        spatial_mod = types.ModuleType("scipy.spatial")
        transform_mod = types.ModuleType("scipy.spatial.transform")
        transform_mod.Rotation = _FakeRotation  # type: ignore[attr-defined]
        spatial_mod.transform = transform_mod  # type: ignore[attr-defined]
        scipy_mod.spatial = spatial_mod  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "scipy", scipy_mod)
        monkeypatch.setitem(sys.modules, "scipy.spatial", spatial_mod)
        monkeypatch.setitem(sys.modules, "scipy.spatial.transform", transform_mod)

    if importlib.util.find_spec("pygltflib") is None:
        pg = types.ModuleType("pygltflib")

        class _Obj:
            def __init__(self, **kw):
                for k, v in kw.items():
                    setattr(self, k, v)

        class _GLTF2:
            def __init__(self, nodes=None, buffers=None):
                self.nodes = list(nodes or [])
                self.buffers = list(buffers or [])
                self.bufferViews: list = []
                self.accessors: list = []
                self.animations: list = []
                self._blob: bytes | None = b""

            def binary_blob(self) -> bytes | None:
                return self._blob

            def set_binary_blob(self, data: bytes) -> None:
                self._blob = data

        pg.GLTF2 = _GLTF2  # type: ignore[attr-defined]
        pg.Node = _Obj  # type: ignore[attr-defined]
        pg.Buffer = _Obj  # type: ignore[attr-defined]
        pg.BufferView = _Obj  # type: ignore[attr-defined]
        pg.Accessor = _Obj  # type: ignore[attr-defined]
        pg.Animation = _Obj  # type: ignore[attr-defined]
        pg.AnimationSampler = _Obj  # type: ignore[attr-defined]
        pg.AnimationChannel = _Obj  # type: ignore[attr-defined]
        pg.AnimationChannelTarget = _Obj  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "pygltflib", pg)


# ---------------------------------------------------------------------------
# Finding #4: optimize-glb.mjs & bake-bvh-to-glb.py
# ---------------------------------------------------------------------------


def test_optimize_glb_uses_exec_file_sync_and_no_shell_interpolation() -> None:
    src = (SCRIPTS_DIR / "optimize-glb.mjs").read_text(encoding="utf-8")
    assert "execFileSync" in src
    assert "execSync" not in src
    assert "rm -f" not in src
    assert "unlinkSync(tmpPath)" in src
    assert "finally" in src


def test_bake_bvh_to_glb_cli_requires_explicit_paths_and_no_personal_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = (SCRIPTS_DIR / "bake-bvh-to-glb.py").read_text(encoding="utf-8")
    assert re.search(r"/home/[A-Za-z0-9_.-]+/", src) is None
    assert "/tmp/mocap" not in src

    _stub_scipy_and_pygltflib(monkeypatch)
    mod = _load_module("bake-bvh-to-glb.py", "bake_bvh_to_glb_test")
    parser = mod._build_parser()
    # Missing required --bvh and --glb must fail with exit 2
    with pytest.raises(SystemExit) as exc:
        parser.parse_args([])
    assert exc.value.code == 2

    args = parser.parse_args(["--bvh", "walk.bvh", "--glb", "char.glb"])
    assert args.bvh == Path("walk.bvh")
    assert args.glb == Path("char.glb")
    assert args.idle_clip == "Idle"
    assert args.walk_clip == "Walk"

    custom = parser.parse_args(
        ["--bvh", "walk.bvh", "--glb", "char.glb", "--idle-clip", "Stand", "--walk-clip", "Stride"]
    )
    assert custom.idle_clip == "Stand"
    assert custom.walk_clip == "Stride"


def test_bake_bvh_to_glb_append_aligned_and_single_blob_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_scipy_and_pygltflib(monkeypatch)
    pygltflib = sys.modules["pygltflib"]
    mod = _load_module("bake-bvh-to-glb.py", "bake_bvh_to_glb_blob_test")

    # Verify 4-byte alignment padding
    buf = bytearray(b"\x01\x02\x03")
    offset = mod._append_aligned(buf, b"\xaa\xbb\xcc\xdd")
    assert offset == 4
    assert bytes(buf) == b"\x01\x02\x03\x00\xaa\xbb\xcc\xdd"

    # Verify _build_animation calls set_binary_blob exactly once and aligns all views
    glb = pygltflib.GLTF2(
        nodes=[pygltflib.Node(name="mixamorig:Hips_0"), pygltflib.Node(name="mixamorig:Spine_1")],
        buffers=[pygltflib.Buffer(byteLength=3)],
    )
    glb.set_binary_blob(b"\x01\x02\x03")

    timestamps = np.array([0.0, 0.5, 1.0], dtype=np.float32)
    quats = {
        "Hips": np.tile(np.array([0.0, 0.0, 0.0, 1.0], dtype=np.float32), (3, 1)),
        "Spine": np.tile(np.array([0.0, 0.0, 0.0, 1.0], dtype=np.float32), (3, 1)),
    }
    root_trans = np.zeros((3, 3), dtype=np.float32)
    bone_map = {"Hips": 0, "Spine": 1}

    orig_set_blob = glb.set_binary_blob
    set_calls = 0

    def counting_set_blob(data: bytes) -> None:
        nonlocal set_calls
        set_calls += 1
        orig_set_blob(data)

    glb.set_binary_blob = counting_set_blob
    anim = mod._build_animation(glb, "Walk", timestamps, quats, root_trans, bone_map)
    assert set_calls == 1
    assert anim.name == "Walk"
    assert len(anim.channels) == 3  # Hips translation + Hips rotation + Spine rotation
    for bv in glb.bufferViews:
        assert bv.byteOffset % 4 == 0


# ---------------------------------------------------------------------------
# Finding #11: with_server.py
# ---------------------------------------------------------------------------


def test_with_server_does_not_chdir_and_closes_cleanly(tmp_path: Path) -> None:
    import with_server

    (tmp_path / "hello.txt").write_text("hi-from-tmp", encoding="utf-8")
    before_cwd = os.getcwd()
    server = with_server.start_server("127.0.0.1", 0, str(tmp_path))
    try:
        actual_port = server.server_port
        assert actual_port > 0
        assert os.getcwd() == before_cwd
        with urllib.request.urlopen(f"http://127.0.0.1:{actual_port}/hello.txt", timeout=5) as resp:
            assert resp.read().decode("utf-8") == "hi-from-tmp"
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# Finding #11: sprite_verify.py HAS_NUMPY fail-closed guards
# ---------------------------------------------------------------------------


def test_sprite_verify_fails_closed_without_numpy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import sprite_verify

    monkeypatch.setattr(sprite_verify, "HAS_NUMPY", False)
    dummy_img = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    dummy_path = tmp_path / "dummy.png"
    dummy_img.save(dummy_path)

    results = [
        sprite_verify.verify_no_magenta(dummy_img),
        sprite_verify.verify_grid_alignment(dummy_img, 2, 2, 16),
        sprite_verify.verify_anchor_consistency(dummy_img, 2, 2, 16),
        sprite_verify.verify_frames_have_content(dummy_img, 2, 2, 16),
        sprite_verify.verify_frames_distinct(dummy_img, 2, 2, 16),
        sprite_verify.verify_pixel_preservation(dummy_path, dummy_path, 2, 2, 16),
        sprite_verify.verify_raw_vs_final_cell_parity(dummy_path, dummy_path, 2, 2, 16),
        sprite_verify.verify_padding(dummy_img, 2, 2, 16),
    ]
    for res in results:
        assert res["passed"] is False, f"Expected passed=False without numpy, got {res}"
        assert "numpy" in str(res.get("error", "")).lower()


# ---------------------------------------------------------------------------
# Finding #11: sprite_pipeline.py (--timing-json in --per-row, --variants warn, no dead mode)
# ---------------------------------------------------------------------------


def test_sprite_pipeline_no_dead_portrait_loop_branch_and_variants_warns(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    import sprite_pipeline

    src = (SCRIPTS_DIR / "sprite_pipeline.py").read_text(encoding="utf-8")
    assert 'getattr(args, "mode", None) == "portrait-loop"' not in src

    # Verify --timing-json override in --per-row mode is loaded and passed to assemble_outputs
    timing_override = {"idle": [150, 200, 150, 200]}
    timing_file = tmp_path / "override_timing.json"
    timing_file.write_text(json.dumps(timing_override), encoding="utf-8")

    captured_timing: dict = {}

    def fake_assemble(**kwargs):
        captured_timing["timing"] = kwargs.get("timing")
        out_dir = Path(kwargs["output_dir"])
        out_dir.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (64, 64), (255, 0, 255, 255)).save(out_dir / f"{kwargs['name']}_sheet.png")

    args = sprite_pipeline.build_parser().parse_args(
        [
            "--description",
            "test knight",
            "--output-dir",
            str(tmp_path / "work"),
            "--per-row",
            "--preset",
            "fighter",
            "--timing-json",
            str(timing_file),
            "--variants",
            "3",
            "--dry-run",
            "--no-verify",
        ]
    )

    with (
        mock.patch("sprite_assemble.assemble_outputs", side_effect=fake_assemble),
        caplog.at_level(logging.WARNING, logger="sprite-pipeline"),
    ):
        rc = sprite_pipeline.run_pipeline(args)

    assert rc == 3  # --no-verify exits 3 per ADR-207 Rule 4
    assert captured_timing["timing"]["idle"] == [150, 200, 150, 200]
    assert any("--variants=3" in rec.message for rec in caplog.records)


# ---------------------------------------------------------------------------
# Finding #11: sprite_slicing.py (scoped neighbor clamping + find_objects)
# ---------------------------------------------------------------------------


def test_sprite_slicing_iter_label_coords_matches_np_where() -> None:
    import sprite_slicing

    mask = np.zeros((40, 50), dtype=bool)
    mask[2:10, 3:12] = True
    mask[20:35, 30:45] = True
    labels, n_labels = sprite_slicing.label_components_numpy(mask)
    assert n_labels == 2

    via_helper = {
        lid: (ys.tolist(), xs.tolist()) for lid, ys, xs in sprite_slicing._iter_label_coords(labels, n_labels)
    }
    assert set(via_helper.keys()) == {1, 2}
    for lid in range(1, n_labels + 1):
        exp_ys, exp_xs = np.where(labels == lid)
        assert via_helper[lid] == (exp_ys.tolist(), exp_xs.tolist())


def test_sprite_slicing_neighbor_clamping_scoped_to_overlapping_band() -> None:
    import sprite_slicing

    # 2x2 grid on a 200x200 magenta sheet (each cell is 100x100).
    # Cell (0,0) owns a sprite extending across x=100 to x=113 (within 20% expansion).
    # Cell (1,1) (DIFFERENT row, y in [100,200)) has a sprite with centroid near x=105.5.
    # Scoped clamping ignores row-1 neighbors for row-0's horizontal expansion.
    sheet = Image.new("RGBA", (200, 200), (255, 0, 255, 255))
    arr = np.array(sheet)
    arr[20:80, 20:113] = (0, 200, 0, 255)
    arr[120:180, 101:111] = (0, 0, 200, 255)
    sheet = Image.fromarray(arr, "RGBA")

    cells = sprite_slicing.slice_with_content_awareness(sheet, cols=2, rows=2, cell_size=100, max_expansion_pct=0.20)
    cell0 = np.array(cells[0])
    green = (cell0[..., 1] > 150) & (cell0[..., 0] < 100)
    ys, xs = np.where(green)
    w_out = int(xs.max() - xs.min() + 1)
    h_out = int(ys.max() - ys.min() + 1)
    aspect = w_out / h_out
    assert aspect > 1.50, f"Cell (0,0) was wrongly clamped by row-1 neighbor: {w_out}x{h_out} (aspect={aspect:.3f})"


# ---------------------------------------------------------------------------
# Finding #11: row_job_status.py (file lock + atomic replace)
# ---------------------------------------------------------------------------


def test_row_job_status_concurrent_marks_preserve_all_updates(tmp_path: Path) -> None:
    import row_job_status

    manifest = row_job_status.init_manifest("fighter", tmp_path)
    total = manifest["total_rows"]
    assert total >= 2

    def _mark(idx: int) -> None:
        row_job_status.mark_row(tmp_path, idx, "done", output_path=f"row_{idx}.png")

    with concurrent.futures.ThreadPoolExecutor(max_workers=total) as pool:
        futures = [pool.submit(_mark, i) for i in range(total)]
        for fut in futures:
            fut.result()

    final = row_job_status.load_manifest(tmp_path)
    for idx in range(total):
        assert final["jobs"][idx]["status"] == "done"
        assert final["jobs"][idx]["output_path"] == f"row_{idx}.png"

    assert not list(tmp_path.glob("*.tmp"))


# ---------------------------------------------------------------------------
# Finding #11: meshy-generate.mjs
# ---------------------------------------------------------------------------


def test_meshy_generate_meta_path_timeout_and_stat_sync() -> None:
    src = (SCRIPTS_DIR / "meshy-generate.mjs").read_text(encoding="utf-8")
    assert "AbortSignal.timeout(" in src
    assert "statSync(outputPath).size" in src
    assert "readFileSync(outputPath).length" not in src
    assert "outputPath.endsWith('.glb')" in src


# ---------------------------------------------------------------------------
# Finding #11: fal_queue_image_run.py
# ---------------------------------------------------------------------------


def test_fal_queue_image_run_help_works_without_fal_key(tmp_path: Path) -> None:
    env = os.environ.copy()
    env.pop("FAL_KEY", None)
    env["HOME"] = str(tmp_path)
    env["USERPROFILE"] = str(tmp_path)
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "fal_queue_image_run.py"), "--help"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "--prompt" in proc.stdout


def test_fal_queue_image_run_passes_timeout_to_urlopen(tmp_path: Path) -> None:
    import fal_queue_image_run as fal

    seen_timeouts: list[object] = []

    class _FakeResp:
        def __init__(self, payload: bytes):
            self.headers = {"Content-Type": "application/json"}
            self._buf = io.BytesIO(payload)

        def read(self, size: int = -1) -> bytes:
            return self._buf.read(size)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def fake_urlopen(req, timeout=None):
        seen_timeouts.append(timeout)
        if req.full_url.endswith(".png"):
            return _FakeResp(b"PNGDATA")
        return _FakeResp(b'{"request_id": "abc"}')

    with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
        fal.FAL_KEY = "test-key"
        body, _ = fal.fal_request("POST", "https://queue.fal.run/model", {"prompt": "hi"})
        assert body == {"request_id": "abc"}
        out = tmp_path / "out.png"
        fal.download_file("https://example.test/img.png", out)
        assert out.read_bytes() == b"PNGDATA"

    assert seen_timeouts == [60, 60]


# ---------------------------------------------------------------------------
# Finding #11: motion-pipeline.py (num_frames < 2 and frame_index >= fnum)
# ---------------------------------------------------------------------------


def _write_minimal_bvh(path: Path, declared_frames: int, actual_rows: int) -> None:
    lines = [
        "HIERARCHY",
        "ROOT Hips",
        "{",
        "  OFFSET 0.0 0.0 0.0",
        "  CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation",
        "  End Site",
        "  {",
        "    OFFSET 0.0 10.0 0.0",
        "  }",
        "}",
        "MOTION",
        f"Frames: {declared_frames}",
        "Frame Time: 0.0333333",
    ]
    for i in range(actual_rows):
        lines.append(f"{float(i)} 0.0 0.0 0.0 0.0 0.0")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_motion_pipeline_single_frame_and_extra_rows_bounds(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _stub_scipy_and_pygltflib(monkeypatch)
    mod = _load_module("motion-pipeline.py", "motion_pipeline_bounds_test")

    # Single-frame BVH: bone_velocities() and decompose() must not IndexError
    one_frame_bvh = tmp_path / "one.bvh"
    _write_minimal_bvh(one_frame_bvh, declared_frames=1, actual_rows=1)
    motion = mod.load_bvh(one_frame_bvh)
    assert motion.num_frames == 1
    assert motion.total_time == 0.0
    vels = motion.bone_velocities()
    assert vels.shape == (1, 1, 3)
    assert np.all(vels == 0.0)
    dec = mod.decompose(motion)
    assert dec["num_frames"] == 1
    assert dec["root_trajectory"]["velocities"] == [[0.0, 0.0, 0.0]]

    # Extra data rows beyond declared Frames: must not raise IndexError
    extra_bvh = tmp_path / "extra.bvh"
    _write_minimal_bvh(extra_bvh, declared_frames=2, actual_rows=5)
    motion2 = mod.load_bvh(extra_bvh)
    assert motion2.num_frames == 2
