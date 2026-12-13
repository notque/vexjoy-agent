"""Offline regressions for project-local tool detection and provisioning."""

import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

LAUNCHER = Path(__file__).with_name("forma.mjs")
NODE = shutil.which("node")
CACHE_NAME = "sculta-ad920b892b0e"


@unittest.skipUnless(NODE, "requires Node.js")
class TestFormaLauncher(unittest.TestCase):
    def setUp(self):
        project = tempfile.TemporaryDirectory(prefix="forma project ")
        self.addCleanup(project.cleanup)
        self.root = Path(project.name)
        self.env = {**os.environ, "PATH": str(self.root / "empty path"), "FORMA_HOME": "", "SCULTA_HOME": ""}

    def probe(self):
        return subprocess.run(
            [NODE, str(LAUNCHER), "spec"], cwd=self.root, env=self.env, capture_output=True, text=True, check=False
        )

    def test_invalid_explicit_install_reports_error_without_installing(self):
        self.env["FORMA_HOME"] = str(self.root / "wrong package")
        result = self.probe()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FORMA_HOME", result.stderr)
        self.assertFalse((self.root / ".tools").exists())

    def test_sculta_override_takes_priority_over_legacy_setting(self):
        self.env["SCULTA_HOME"] = str(self.root / "wrong sculta")
        self.env["FORMA_HOME"] = str(self.root / "old forma")
        result = self.probe()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SCULTA_HOME must point", result.stderr)
        self.assertFalse((self.root / ".tools").exists())

    def test_existing_incompatible_cache_is_preserved(self):
        cache = self.root / ".tools" / CACHE_NAME
        cache.mkdir(parents=True)
        marker = cache / "existing"
        marker.write_text("preserve")
        result = self.probe()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("failed verification", result.stderr)
        self.assertEqual(marker.read_text(), "preserve")

    def test_failed_install_leaves_no_partial_checkout(self):
        result = self.probe()  # Git is absent from the isolated PATH, so no network call is possible.
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("git", result.stderr.lower())
        self.assertEqual(list((self.root / ".tools").iterdir()), [])

    @unittest.skipUnless(os.getenv("SCULTA_HOME"), "set SCULTA_HOME to run the pinned offline GLB check")
    def test_documented_plate_keeps_its_hinge_and_shading_when_resized(self):
        self.env["SCULTA_HOME"] = os.environ["SCULTA_HOME"]
        guide = (LAUNCHER.parents[1] / "references" / "forma.md").read_text(encoding="utf-8")
        recipe = guide.split("```sculta\n", 1)[1].split("```", 1)[0]
        for width in (80, 100):
            with self.subTest(width=width):
                result = subprocess.run(
                    [NODE, str(LAUNCHER), "eval", "--strict", "--scene", "--critique", "--json", "--out", "plate.glb"],
                    input=recipe.replace("width = 80", f"width = {width}"),
                    cwd=self.root,
                    env=self.env,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                report = json.loads(result.stdout)
                self.assertTrue(report["ok"])
                self.assertIs(report["boolean_approximate"], False)
                self.assertEqual(report["lint"]["findings"], [])
                glb = (self.root / "plate.glb").read_bytes()
                self.assertEqual(glb[:4], b"glTF")
                size = struct.unpack_from("<I", glb, 12)[0]
                scene = json.loads(glb[20 : 20 + size])
                node = scene["nodes"][0]
                self.assertAlmostEqual(node["translation"][0], -width / 2000)
                self.assertAlmostEqual(node["extras"]["sculta"]["size"][0], width)
                attributes = scene["meshes"][node["mesh"]]["primitives"][0]["attributes"]
                self.assertTrue({"NORMAL", "TANGENT", "TEXCOORD_0", "COLOR_0"} <= attributes.keys())
                self.assertEqual(scene["asset"]["extras"]["sculta_decals"][0]["name"], "badge")

    @unittest.skipUnless(os.getenv("SCULTA_HOME"), "requires pinned Sculta")
    def test_strict_export_rejects_a_shifted_boolean_tool(self):
        self.env["SCULTA_HOME"] = os.environ["SCULTA_HOME"]
        # Near-coincident faces from Sculta's boolean_nudge_policy regression.
        result = subprocess.run(
            [NODE, str(LAUNCHER), "eval", "--strict", "--json", "--out", "bad.glb"],
            input="p=box(2,2,2)|add(box(1,1,1)|rot(0,0,0.0000001),at=(1.499999,1,1.5))",
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SCULTA_BOOLEAN_APPROXIMATE", json.loads(result.stdout)["error"])
        self.assertFalse((self.root / "bad.glb").exists())

    @unittest.skipUnless(os.getenv("SCULTA_HOME"), "requires pinned Sculta")
    def test_simplified_thin_pipe_keeps_vertex_colors(self):
        self.env["SCULTA_HOME"] = os.environ["SCULTA_HOME"]
        result = subprocess.run(
            [NODE, str(LAUNCHER), "eval", "--strict", "--json", "--out", "low.glb"],
            input="base=pipe(1,0.99,1,segs=24)|vcolor(low=(1,0,0),high=(0,0,1))\nlow=base|decimate(0.5)",
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            check=True,
        )
        report = json.loads(result.stdout)
        parts = report["parts"]
        self.assertTrue(parts["low"]["watertight"])
        self.assertLess(parts["low"]["tris"], parts["base"]["tris"])
        self.assertTrue(any("--scene" in warning for warning in report["warnings"]))
        glb = (self.root / "low.glb").read_bytes()
        size = struct.unpack_from("<I", glb, 12)[0]
        scene = json.loads(glb[20 : 20 + size])
        self.assertIn("COLOR_0", scene["meshes"][0]["primitives"][0]["attributes"])

    @unittest.skipUnless(os.getenv("SCULTA_HOME"), "requires pinned Sculta")
    def test_group_hinge_keeps_both_parts_in_place(self):
        self.env["SCULTA_HOME"] = os.environ["SCULTA_HOME"]
        guide = (LAUNCHER.parents[1] / "references" / "forma.md").read_text(encoding="utf-8")
        recipe = guide.split("## Hinge a group", 1)[1].split("```sculta\n", 1)[1].split("```", 1)[0]
        result = subprocess.run(
            [NODE, str(LAUNCHER), "eval", "--scene", "--strict", "--critique", "--json", "--out", "gate.glb"],
            input=recipe,
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            check=True,
        )
        report = json.loads(result.stdout)
        self.assertEqual(report["parts"]["knob"]["tris"], 80)
        self.assertEqual(report["lint"]["contacts"][0]["kind"], "FlushContact")
        glb = (self.root / "gate.glb").read_bytes()
        size = struct.unpack_from("<I", glb, 12)[0]
        scene = json.loads(glb[20 : 20 + size])
        gate = scene["nodes"][scene["scenes"][scene.get("scene", 0)]["nodes"][0]]
        self.assertEqual(gate["name"], "gate")
        self.assertAlmostEqual(gate["translation"][0], -0.1)
        children = [scene["nodes"][i] for i in gate["children"]]
        self.assertCountEqual([child["name"] for child in children], ["panel", "knob"])
        for child in children:
            attrs = scene["meshes"][child["mesh"]]["primitives"][0]["attributes"]
            bounds = scene["accessors"][attrs["POSITION"]]
            center = (bounds["min"][0] + bounds["max"][0]) / 2
            world_x = gate["translation"][0] + child["translation"][0] + center
            self.assertAlmostEqual(world_x, {"panel": 0, "knob": 0.08}[child["name"]])

    @unittest.skipUnless(os.getenv("SCULTA_HOME"), "requires pinned Sculta")
    def test_invalid_batch_extension_preserves_existing_asset(self):
        self.env["SCULTA_HOME"] = os.environ["SCULTA_HOME"]
        asset = self.root / "prop.glb"
        asset.write_bytes(b"existing")
        result = subprocess.run(
            [NODE, str(LAUNCHER), "eval", "--json", "--out", "prop.glb", "--out", "prop.fbx"],
            input="p=box(1,1,1)",
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(".glb", json.loads(result.stdout)["error"])
        self.assertEqual(asset.read_bytes(), b"existing")
