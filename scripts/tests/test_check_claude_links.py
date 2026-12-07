"""check-claude-links.py: commit messages, PR text, and added diff lines.

Link literals are split so this file carries none (the CI gate scans added lines).
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "check-claude-links.py"
spec = importlib.util.spec_from_file_location("check_claude_links", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

LINK = "https://claude" + ".ai/code/session_01Abc"


def _cli(*args: str, stdin: str = "", cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *args], input=stdin, capture_output=True, text=True, cwd=cwd)


def test_message_with_session_trailer_fails(tmp_path: Path) -> None:
    msg = tmp_path / "msg"
    msg.write_text(f"fixed it\n\nVerified-By: tests\nClaude-Session: {LINK}\n")
    res = _cli("--message-file", str(msg))
    assert res.returncode == 1
    assert LINK not in res.stderr  # reports where, never the URL


def test_attribution_lines_fail() -> None:
    assert mod.message_findings("x\n\nCo-Authored-By: Claude <noreply@anthropic.com>")
    assert mod.message_findings("x\n\nGenerated with [Claude Code](https://example.com)")


def test_clean_message_and_rule_text_pass(tmp_path: Path) -> None:
    msg = tmp_path / "msg"
    msg.write_text("moved to agents.md only and never post a claude.ai link\n\nVerified-By: tests\n")
    assert _cli("--message-file", str(msg)).returncode == 0
    assert _cli("--text-file", "-", stdin="plain pr body").returncode == 0


def test_pr_text_with_link_fails() -> None:
    assert _cli("--text-file", "-", stdin=f"title\nsee {LINK}").returncode == 1


def test_range_flags_added_link_and_message(tmp_path: Path) -> None:
    def git(*a: str) -> str:
        return subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (tmp_path / "a.md").write_text("hello\n")
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    (tmp_path / "a.md").write_text(f"hello\n{LINK}\n")
    git("commit", "-qam", "clean message")
    res = _cli("--range", f"{base}..HEAD", cwd=tmp_path)
    assert res.returncode == 1 and "a.md" in res.stderr
    (tmp_path / "a.md").write_text("hello\n")
    git("commit", "-qam", "removed it")
    clean_base = git("rev-parse", "HEAD")
    (tmp_path / "b.md").write_text("ok\n")
    git("add", ".")
    git("commit", "-qm", "clean")
    assert _cli("--range", f"{clean_base}..HEAD", cwd=tmp_path).returncode == 0
