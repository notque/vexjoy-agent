"""Tests for scripts/game-ui-check.py (console game UI standard)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "game-ui-check.py"
_spec = importlib.util.spec_from_file_location("game_ui_check", SCRIPT)
assert _spec and _spec.loader
gui = importlib.util.module_from_spec(_spec)
sys.modules["game_ui_check"] = gui
_spec.loader.exec_module(gui)

CONSOLE_MENU = """\
import { sfx } from './audio';
export function Menu() {
  window.addEventListener('gamepadconnected', () => navigator.getGamepads());
  return <div className="select-none"><button onClick={() => sfx.confirm()}>Play</button></div>;
}
"""


def write(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def rules(findings) -> set[str]:
    return {f.rule for f in findings}


def test_clean_console_menu_passes(tmp_path):
    write(tmp_path, "src/Menu.tsx", CONSOLE_MENU)
    assert gui.scan([tmp_path]) == []
    assert gui.main([str(tmp_path), "--strict"]) == 0


def test_footer_is_an_error_with_line(tmp_path, capsys):
    write(tmp_path, "src/Menu.tsx", CONSOLE_MENU)
    write(tmp_path, "src/Reveal.tsx", "const a = 1;\n<footer className='x'>STUDIO · BROADCAST</footer>\n")
    findings = gui.scan([tmp_path])
    (f,) = findings
    assert (f.rule, f.level, f.line) == ("footer", "error", 2)
    assert gui.main([str(tmp_path)]) == 1
    assert "1 error(s)" in capsys.readouterr().out


def test_footer_variants(tmp_path):
    write(tmp_path, "a.html", '<div role="contentinfo">x</div>')
    write(tmp_path, "b.jsx", "<Footer />")
    assert [f.rule for f in gui.scan([tmp_path])].count("footer") == 2


def test_silent_ui_error_when_no_audio(tmp_path):
    write(tmp_path, "Menu.tsx", "<button>Play</button>")
    found = rules(gui.scan([tmp_path]))
    assert {"silent-ui", "no-gamepad", "selectable"} <= found


def test_no_buttons_means_no_global_findings(tmp_path):
    write(tmp_path, "util.ts", "export const x = 1;")
    assert gui.scan([tmp_path]) == []


def test_root_scroll_and_link_cta_are_warnings(tmp_path):
    write(tmp_path, "src/Menu.tsx", CONSOLE_MENU)
    write(tmp_path, "src/app.css", "body {\n  margin: 0;\n  overflow-y: auto;\n}\n.list { overflow-y: auto; }\n")
    write(tmp_path, "src/Link.tsx", '<a className="hover:underline">Start</a>')
    findings = gui.scan([tmp_path])
    assert sorted(f.rule for f in findings) == ["link-cta", "root-scroll"]
    assert all(f.level == "warning" for f in findings)
    assert gui.main([str(tmp_path)]) == 0
    assert gui.main([str(tmp_path), "--strict"]) == 1


def test_skips_tests_vendored_and_built(tmp_path):
    write(tmp_path, "src/Menu.tsx", CONSOLE_MENU)
    write(tmp_path, "src/Menu.test.tsx", "<footer/>")
    write(tmp_path, "node_modules/lib/x.js", "<footer/>")
    write(tmp_path, "dist/app.js", "<footer/>")
    assert gui.scan([tmp_path]) == []


def test_suppression_comment(tmp_path):
    write(tmp_path, "src/Menu.tsx", CONSOLE_MENU)
    write(tmp_path, "src/Credits.tsx", "<footer>credits roll</footer> {/* game-ui-ok: footer end-credits scene */}")
    assert gui.scan([tmp_path]) == []


def test_json_output_and_missing_path(tmp_path, capsys):
    write(tmp_path, "x.html", "<footer></footer><button>Go</button>")
    assert gui.main([str(tmp_path), "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert {"footer", "silent-ui"} <= {d["rule"] for d in data}
    assert gui.main([str(tmp_path / "nope")]) == 2
