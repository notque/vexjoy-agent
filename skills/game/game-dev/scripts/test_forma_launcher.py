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
CACHE_NAME = "sculta-ab4ce566e700"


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
