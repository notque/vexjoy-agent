"""Contract for the error-wrapping examples in the Go guidance."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = ROOT / "skills" / "programming" / "programming"
GENERIC_ERROR_WRAP_RE = re.compile(r'fmt\.Errorf\("(?:operation|request|call|processing) failed: %w"')


def test_prescriptive_go_guidance_has_no_generic_error_wraps() -> None:
    """Scan instructional examples while preserving explicit bad examples."""
    roots = (ROOT / "agents", SKILL_DIR / "references")
    violations = []
    scanned = 0
    for root in roots:
        for path in root.rglob("*.md"):
            scanned += 1
            lines = path.read_text(encoding="utf-8").splitlines()
            mode = None
            for number, line in enumerate(lines, start=1):
                heading = line.strip().lower()
                if re.match(r"^(?:#{1,6}\s*)?(?:\*\*)?(fix|solution|good)\b", heading):
                    mode = "prescriptive"
                elif re.match(r"^(?:#{1,6}\s*)?(?:\*\*)?(bad|before|anti-pattern)\b", heading):
                    mode = "negative"
                elif line.startswith("#") and mode is not None:
                    mode = None
                if mode == "prescriptive" and GENERIC_ERROR_WRAP_RE.search(line):
                    violations.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()}")
    assert scanned > 0
    assert violations == []
