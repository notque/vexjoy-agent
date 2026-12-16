"""Tests for skills/game/game-dev/scripts/frame-probe.js under a simulated frame clock."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

PROBE = Path(__file__).resolve().parents[2] / "skills" / "game" / "game-dev" / "scripts" / "frame-probe.js"

SIM = """
let t = 0, n = 0;
globalThis.performance = { now: () => t };
globalThis.document = { createElement: () => ({ getContext: () => null }) };
globalThis.requestAnimationFrame = (cb) => {
  n++;
  t += (n === 30 || n === 90) ? 100 : 16.67;
  setImmediate(() => cb(t));
};
console.log = () => {};
const { framePacingProbe } = require(process.argv[1]);
framePacingProbe(2).then((r) => process.stdout.write(JSON.stringify(r)));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_probe_counts_hitches_and_percentiles():
    out = subprocess.run(["node", "-e", SIM, str(PROBE)], capture_output=True, text=True, timeout=30, check=True)
    r = json.loads(out.stdout)
    assert r["medianMs"] == 16.67
    assert r["worstMs"] == 100
    assert r["hitchesPerMin"] == 60  # two hitches in two seconds
    assert r["frames"] > 100
    assert r["heapMB"] is None and r["renderer"] is None
