"""Offline regressions for project-local tool detection and provisioning."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

LAUNCHER = Path(__file__).with_name("forma.mjs")
NODE = shutil.which("node")
CACHE_NAME = "forma-d9683800e7ff"


@unittest.skipUnless(NODE, "requires Node.js")
class TestFormaLauncher(unittest.TestCase):
    def setUp(self):
        project = tempfile.TemporaryDirectory(prefix="forma project ")
        self.addCleanup(project.cleanup)
        self.root = Path(project.name)
        self.env = {**os.environ, "PATH": str(self.root / "empty path"), "FORMA_HOME": ""}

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
