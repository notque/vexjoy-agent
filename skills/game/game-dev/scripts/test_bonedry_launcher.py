"""Run offline setup checks and optional real Sculta to BoneDry exports."""

import json
import math
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).parent
NODE = shutil.which("node")
GUIDE = (SCRIPTS.parent / "references" / "bonedry.md").read_text(encoding="utf-8")


@unittest.skipUnless(NODE, "requires Node.js")
class TestBoneDry(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="game motion ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def run_cli(self, tool, *args, **options):
        return subprocess.run(
            [NODE, str(SCRIPTS / f"{tool}.mjs"), *args],
            cwd=self.root,
            capture_output=True,
            text=True,
            **options,
        )

    def test_reject_wrong_override_before_fetch(self):
        env = {**os.environ, "BONEDRY_HOME": str(self.root)}
        result = self.run_cli("bonedry", "spec", env=env, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("BONEDRY_HOME", result.stderr)
        self.assertFalse((self.root / ".tools").exists())

    def example(self, name, heading, *args):
        recipe = GUIDE.split(heading, 1)[1].split("```bd\n", 1)[1].split("```", 1)[0]
        result = self.run_cli(
            "bonedry", "eval", "--strict", "--deny-warnings", "--out", name + ".glb", *args, input=recipe, check=True
        )
        data = (self.root / (name + ".glb")).read_bytes()
        self.assertEqual(data[:4], b"glTF")
        size = struct.unpack_from("<I", data, 12)[0]
        return json.loads(result.stdout), json.loads(data[20 : 20 + size]), data[28 + size :]

    @unittest.skipUnless(os.getenv("BONEDRY_HOME") and os.getenv("SCULTA_HOME"), "requires both pinned engines")
    def test_hinge_clip(self):
        source = GUIDE.split("```sculta\n", 1)[1].split("```", 1)[0]
        self.run_cli("forma", "eval", "--strict", "--scene", "--out", "gate.glb", input=source, check=True)
        info, scene, binary = self.example("open", "## Animate", "--in", "gate.glb")
        self.assertEqual((info["links"], info["joints"], info["clip_frames"]), (2, 1, 31))
        clip = scene["animations"][0]
        self.assertEqual(clip["name"], "open")
        rotations = {}
        for channel in clip["channels"]:
            target = channel["target"]
            if target["path"] != "rotation":
                continue
            accessor = scene["accessors"][clip["samplers"][channel["sampler"]]["output"]]
            view = scene["bufferViews"][accessor["bufferView"]]
            start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
            end = start + (accessor["count"] - 1) * view.get("byteStride", 16)
            rotations[scene["nodes"][target["node"]]["name"]] = struct.unpack_from("<4f", binary, end)
        self.assertAlmostEqual(abs(rotations["post"][3]), 1)
        self.assertAlmostEqual(rotations["panel"][1], math.sin(math.radians(75 / 2)), places=5)

    @unittest.skipUnless(os.getenv("BONEDRY_HOME"), "requires pinned BoneDry")
    def test_cape_has_animated_morphs(self):
        info, scene, _ = self.example("cape", "## Preview a cape", "--out", "cape.usda")
        self.assertEqual(info["clip_frames"], 24)
        weights = [c["target"] for c in scene["animations"][0]["channels"] if c["target"]["path"] == "weights"]
        mesh = scene["meshes"][scene["nodes"][weights[0]["node"]]["mesh"]]
        self.assertEqual(len(mesh["primitives"][0]["targets"]), 8)
        self.assertIn("points.timeSamples", (self.root / "cape.usda").read_text(encoding="utf-8"))
