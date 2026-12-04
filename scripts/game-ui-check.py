#!/usr/bin/env python3
"""Flag web-page idioms in a game's UI source (skills/shared-patterns/console-game-ui.md).

Static and stdlib only. Scans .html .css .scss .js .jsx .ts .tsx .vue .svelte
under the given paths, skipping vendored, built, and test files.

Errors (exit 1):
  footer      a <footer>, role="contentinfo", or <Footer> component (rule 2)
  silent-ui   buttons exist but no audio code anywhere in the scan (rule 4)
Warnings (exit 1 only with --strict):
  root-scroll html/body/#root/#app set to overflow auto or scroll (rule 1)
  link-cta    underline-on-hover styling, a web link idiom (rule 3)
  no-gamepad  no Gamepad API use anywhere in the scan (rule 7)
  selectable  no user-select:none or select-none anywhere in the scan (rule 9)

Suppress one line with a trailing `game-ui-ok: <rule>` comment and a reason.

Usage: game-ui-check.py PATH [PATH ...] [--strict] [--json]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

EXTS = {".html", ".css", ".scss", ".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte"}
SKIP_DIRS = {"node_modules", "dist", "build", ".git", "coverage", "vendor", ".next", "out", "__pycache__"}
TEST_NAME = re.compile(r"(\.test\.|\.spec\.|^test_|_test\.)")

FOOTER = re.compile(r"<footer\b|role\s*=\s*[\"']contentinfo[\"']|<Footer\b")
ROOT_SCROLL = re.compile(
    r"(?:^|[\s,}])(?:html|body|#root|#app|:root)\s*(?:,[^{]*)?\{[^}]*overflow(?:-y)?\s*:\s*(?:auto|scroll)",
    re.S,
)
LINK_CTA = re.compile(r"hover:underline|:hover[^{]*\{[^}]*text-decoration\s*:\s*underline", re.S)
BUTTON = re.compile(r"<button\b|<Button\b|role\s*=\s*[\"']button[\"']")
AUDIO = re.compile(
    r"AudioContext|new\s+Audio\s*\(|\bHowl\b|useSound|playSfx|play_sfx|\bsfx\b|AudioManager|\.playSound\(|<audio\b",
    re.I,
)
GAMEPAD = re.compile(r"getGamepads|gamepadconnected")
NO_SELECT = re.compile(r"user-select\s*:\s*none|\bselect-none\b")
SUPPRESS = re.compile(r"game-ui-ok:\s*([\w-]+)")


@dataclass
class Finding:
    rule: str
    level: str
    path: str
    line: int
    text: str


def iter_files(paths: list[Path]):
    for root in paths:
        if root.is_file():
            if root.suffix in EXTS:
                yield root
            continue
        for p in sorted(root.rglob("*")):
            if p.suffix not in EXTS or not p.is_file():
                continue
            if any(part in SKIP_DIRS for part in p.relative_to(root).parts[:-1]):
                continue
            if TEST_NAME.search(p.name):
                continue
            yield p


def line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def suppressed(lines: list[str], lineno: int, rule: str) -> bool:
    m = SUPPRESS.search(lines[lineno - 1]) if 0 < lineno <= len(lines) else None
    return bool(m and m.group(1) == rule)


def scan(paths: list[Path]) -> list[Finding]:
    findings: list[Finding] = []
    first_button: tuple[str, int] | None = None
    has_audio = has_gamepad = has_no_select = False
    scanned = 0

    for p in iter_files(paths):
        scanned += 1
        text = p.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()

        def add(rule: str, level: str, pos: int, _p: Path = p, _text: str = text, _lines: list[str] = lines) -> None:
            n = line_of(_text, pos)
            if not suppressed(_lines, n, rule):
                snippet = _lines[n - 1].strip()[:120] if n <= len(_lines) else ""
                findings.append(Finding(rule, level, str(_p), n, snippet))

        for m in FOOTER.finditer(text):
            add("footer", "error", m.start())
        if p.suffix in {".css", ".scss", ".html", ".vue", ".svelte"}:
            for m in ROOT_SCROLL.finditer(text):
                add("root-scroll", "warning", m.start())
        for m in LINK_CTA.finditer(text):
            add("link-cta", "warning", m.start())

        if first_button is None and (m := BUTTON.search(text)):
            first_button = (str(p), line_of(text, m.start()))
        has_audio = has_audio or bool(AUDIO.search(text))
        has_gamepad = has_gamepad or bool(GAMEPAD.search(text))
        has_no_select = has_no_select or bool(NO_SELECT.search(text))

    if scanned and first_button:
        path, n = first_button
        if not has_audio:
            findings.append(Finding("silent-ui", "error", path, n, "buttons but no UI sound anywhere in the scan"))
        if not has_gamepad:
            findings.append(Finding("no-gamepad", "warning", path, n, "no Gamepad API use anywhere in the scan"))
        if not has_no_select:
            findings.append(Finding("selectable", "warning", path, n, "UI text is selectable: no user-select:none"))
    return findings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Flag web-page idioms in game UI source.")
    ap.add_argument("paths", nargs="+", type=Path)
    ap.add_argument("--strict", action="store_true", help="fail on warnings too")
    ap.add_argument("--json", action="store_true", help="print findings as JSON")
    args = ap.parse_args(argv)

    missing = [p for p in args.paths if not p.exists()]
    if missing:
        print(f"error: not found: {', '.join(map(str, missing))}", file=sys.stderr)
        return 2

    findings = scan(args.paths)
    errors = [f for f in findings if f.level == "error"]
    if args.json:
        print(json.dumps([asdict(f) for f in findings], indent=2))
    else:
        for f in findings:
            print(f"{f.path}:{f.line}: {f.level}: {f.rule}: {f.text}")
        warns = len(findings) - len(errors)
        print(
            f"game-ui-check: {len(errors)} error(s), {warns} warning(s); standard: skills/shared-patterns/console-game-ui.md"
        )
    if errors or (args.strict and findings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
