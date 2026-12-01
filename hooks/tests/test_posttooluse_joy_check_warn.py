"""Tests for hooks/posttooluse-joy-check-warn.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

HOOK_PATH = Path(__file__).resolve().parents[1] / "posttooluse-joy-check-warn.py"


def _run_hook(stdin_text: str, env_overrides: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in ("POSTTOOLUSE_JOY_CHECK_WARN_BYPASS", "CLAUDE_HOOKS_DEBUG")}
    if env_overrides:
        env.update(env_overrides)
    return subprocess.run(
        [sys.executable, str(HOOK_PATH)],
        input=stdin_text,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def test_warns_on_markdown_framing_violations_and_truncates_after_five(tmp_path: Path) -> None:
    """Markdown files with prohibition-led framing trigger inline warning with top-5 truncation."""
    doc = tmp_path / "guide.md"
    doc.write_text(
        "\n".join(
            [
                "# Guide",
                "NEVER skip validation.",
                "This is FORBIDDEN in CI.",
                "You must NOT ignore errors.",
                "Do NOT write fragile tests.",
                "## Anti-Pattern",
                "- Avoid silent fallbacks.",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    event = {"tool_name": "Write", "tool_input": {"file_path": str(doc)}}
    res = _run_hook(json.dumps(event))

    assert res.returncode == 0
    assert "[joy-check] Framing violation(s) in guide.md:" in res.stdout
    assert "line 2 [NEVER]:" in res.stdout
    assert "line 3 [FORBIDDEN]:" in res.stdout
    assert "... 1 more" in res.stdout
    assert "validate_positive_instruction_docs.py" in res.stdout


def test_silent_on_clean_markdown_code_fences_and_blockquotes(tmp_path: Path) -> None:
    """Clean markdown, fenced code blocks, and blockquotes produce no warning."""
    doc = tmp_path / "clean.md"
    doc.write_text(
        "\n".join(
            [
                "# Positive Guide",
                "Always verify tests before merging.",
                "> NEVER inside a quote is ignored.",
                "```",
                "FORBIDDEN inside a code fence is ignored.",
                "```",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    event = {"tool_name": "Edit", "tool_input": {"file_path": str(doc)}}
    res = _run_hook(json.dumps(event))

    assert res.returncode == 0
    assert res.stdout == ""


def test_silent_on_non_markdown_or_missing_file(tmp_path: Path) -> None:
    """Non-.md files and missing .md files exit 0 silently."""
    py_file = tmp_path / "script.py"
    py_file.write_text("# NEVER do this\n", encoding="utf-8")

    res_py = _run_hook(json.dumps({"tool_input": {"file_path": str(py_file)}}))
    assert res_py.returncode == 0
    assert res_py.stdout == ""

    res_missing = _run_hook(json.dumps({"tool_input": {"file_path": str(tmp_path / "missing.md")}}))
    assert res_missing.returncode == 0
    assert res_missing.stdout == ""


def test_fail_open_on_empty_or_malformed_stdin() -> None:
    """Empty stdin and invalid JSON both fail open with exit 0 and no stdout."""
    res_empty = _run_hook("")
    assert res_empty.returncode == 0
    assert res_empty.stdout == ""

    res_bad = _run_hook("{not valid json")
    assert res_bad.returncode == 0
    assert res_bad.stdout == ""


def test_bypass_env_exits_zero_silently(tmp_path: Path) -> None:
    """POSTTOOLUSE_JOY_CHECK_WARN_BYPASS=1 skips scanning and exits 0 silently."""
    doc = tmp_path / "bad.md"
    doc.write_text("NEVER do this.\n", encoding="utf-8")
    event = {"tool_input": {"file_path": str(doc)}}

    res = _run_hook(json.dumps(event), env_overrides={"POSTTOOLUSE_JOY_CHECK_WARN_BYPASS": "1"})
    assert res.returncode == 0
    assert res.stdout == ""
    assert res.stderr == ""
