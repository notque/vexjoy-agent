"""Offline contracts for the game-dev engine handoffs."""

import hashlib
import importlib.util
import itertools
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
REFS = HERE.parent / "references"


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestNebula(unittest.TestCase):
    def test_both_plans_connect_named_parts(self):
        for name in ("gate", "assembly"):
            plan = json.loads((REFS / f"{name}-plan.json").read_text(encoding="utf-8"))
            products = plan["products"]
            self.assertTrue(set(plan["goals"]) <= products.keys())
            self.assertEqual(products["shape"]["engine"], "sculta")
            self.assertEqual(products["motion"]["engine"], "bonedry")
            stages = ["shape", "hulls", "motion", "studio"] if name == "assembly" else ["shape", "motion"]
            for src, dest in itertools.pairwise(stages):
                self.assertIn("$" + "{" + src + "}", products[dest]["code"])

    def test_guides_link_back_to_selection(self):
        hub = (REFS / "nebula.md").read_text(encoding="utf-8")
        for ref in ("mesh-and-render", "world-tools", "vector-and-materials", "sprite-stacking", "bonedry", "forma"):
            self.assertIn(f"({ref}.md)", hub)
            self.assertIn("(nebula.md)", (REFS / f"{ref}.md").read_text(encoding="utf-8"))

    def test_receipts_reject_missing_changed_or_outside_outputs(self):
        verify = load("nebula").verify
        with TemporaryDirectory() as folder:
            root = Path(folder)
            output = root / "render"
            output.mkdir()
            asset = output / "asset.glb"
            asset.write_bytes(b"mesh")
            product = {"files": {"file": str(asset)}, "sha256": {"file": hashlib.sha256(b"mesh").hexdigest()}}
            receipt = {"products": {"asset": product}}
            verify(receipt, output, ["asset"])
            with self.assertRaisesRegex(ValueError, "missing goal"):
                verify(receipt, output, ["missing"])
            asset.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                verify(receipt, output, ["asset"])
            outside = root / "asset.glb"
            outside.write_bytes(b"mesh")
            product["files"]["file"] = str(outside)
            with self.assertRaisesRegex(ValueError, "unexpected"):
                verify(receipt, output, ["asset"])

    def test_scanline_keeps_a_hole(self):
        spans = load("sprite_stack").spans
        edges = [((x, 0, 0), (x, 0, 4)) for x in (8, 3, 0, 6)]
        self.assertEqual(list(spans(edges, 2)), [(0, 3), (6, 8)])
        self.assertEqual(list(spans(edges, 4)), [])
        with self.assertRaisesRegex(ValueError, "open slice"):
            spans(edges[:-1], 1)
