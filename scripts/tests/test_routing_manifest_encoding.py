"""The routing manifest prints on a console whose code page lacks its characters (Windows cp1252)."""

import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "routing-manifest.py"


def test_manifest_prints_under_cp1252(tmp_path: Path) -> None:
    """An arrow in one description must not empty the whole manifest."""
    entry = {"description": "Staging \u2192 production.", "triggers": ["ship it"], "category": "process"}
    index = {"skills": {"arrow-skill": {**entry, "file": "skills/process/arrow-skill/SKILL.md"}}}
    (tmp_path / "skills.json").write_text(json.dumps(index), encoding="utf-8")
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0", "VEXJOY_INDEX_DIR": str(tmp_path)}
    out = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, env=env, timeout=60, check=True)
    assert b"FALLBACK" not in out.stderr, out.stderr
    assert "arrow-skill" in out.stdout.decode("utf-8")
    assert "\u2192" in out.stdout.decode("utf-8")
