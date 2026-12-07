#!/usr/bin/env python3
"""claude-link-gate: no claude.ai links or Claude attribution in published text.

Owner, 2026-12-07: "never. ever." Link literals are split so this file carries none.

Run with: python3 -m pytest hooks/tests/test_pretool_unified_gate_claude_links.py -v
"""

import importlib.util
import io
import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

HOOK_PATH = Path(__file__).parent.parent / "pretool-unified-gate.py"
spec = importlib.util.spec_from_file_location("pretool_unified_gate_claude_links", HOOK_PATH)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

LINK = "https://claude" + ".ai/code/session_01Abc"
ARTIFACT = "https://claude" + ".ai/public/artifacts/abc"
TRAILER = "Claude" + "-Session: " + LINK


def _denied(command: str, env: dict | None = None) -> bool:
    base = {k: v for k, v in os.environ.items() if not k.endswith("_BYPASS")}
    base["CLAUDE_OPERATOR_PROFILE"] = "personal"
    base.update(env or {})
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    out = io.StringIO()
    with (
        patch.dict(os.environ, base, clear=True),
        patch.object(mod, "read_stdin", return_value=payload),
        patch("sys.stdout", out),
        patch("sys.stderr", io.StringIO()),
    ):
        try:
            mod.main()
        except SystemExit:
            pass
    text = out.getvalue().strip()
    return bool(text) and json.loads(text)["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.parametrize(
    "command",
    [
        f'git commit -m "fixed it" -m "{TRAILER}"',
        f'git -C /tmp/r commit -qm "see {ARTIFACT}"',
        'git commit -m "x" -m "Co-Authored-By: Claude <noreply@anthropic.com>"',
        f'gh pr create --title t --body "notes {ARTIFACT}"',
        f'gh pr comment 12 --body "{LINK}"',
        f'gh issue create -t t -b "{LINK}"',
        f'gh api -X PATCH repos/o/r/pulls/1 -f body="{LINK}"',
        'gh pr edit 3 --body "Generated with [Claude Code](x)"',
    ],
)
def test_blocks_publishing_links_and_attribution(command: str) -> None:
    assert _denied(command)


def test_blocks_link_in_body_file(tmp_path: Path) -> None:
    body = tmp_path / "body.md"
    body.write_text(f"summary\n\n{ARTIFACT}\n")
    assert _denied(f"gh pr create --title t --body-file {body}")
    assert _denied(f"git commit -F {body}")


@pytest.mark.parametrize(
    "command",
    [
        'git commit -m "fixed the claude.md shim"',
        f"grep -rn '{LINK}' docs",
        "gh pr list --json body",
        f"gh api repos/o/r/pulls/1 --jq '.body|test(\"{LINK}\")'",
        'gh pr create --title t --body "plain body"',
    ],
)
def test_allows_clean_or_non_publishing_commands(command: str) -> None:
    assert not _denied(command)


def test_bypass_env_lets_owner_override() -> None:
    assert not _denied(f'git commit -m "{LINK}"', env={"CLAUDE_LINK_GATE_BYPASS": "1"})
