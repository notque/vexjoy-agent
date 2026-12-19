#!/usr/bin/env python3
"""Deny and allow lists for irreversible operations in pretool-unified-gate.

Every command is judged by the arguments of the program it runs, so the same
words in a heredoc, a commit message, or an echo or grep argument must pass.

Run with: python3 -m pytest hooks/tests/test_pretool_unified_gate_operations.py -v
"""

import importlib.util
import io
import json
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

HOOK_PATH = Path(__file__).parent.parent / "pretool-unified-gate.py"

spec = importlib.util.spec_from_file_location("pretool_unified_gate_operations", HOOK_PATH)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

GENERATED = ("node_modules", "dist", "build", ".venv", "__pycache__", "coverage")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A repository with a tracked `skills/`, treated as if it were outside the temp directories."""
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLAUDE_LEARNING_DIR", str(tmp_path / "learning"))
    root = home / "proj"
    for name in ("skills", "untracked", *GENERATED):
        (root / name / "inner").mkdir(parents=True)
        (root / name / "inner" / "file.txt").write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "skills", "dist"], check=True)
    subprocess.run(["git", "init", "-q", "--bare", str(home / "mirror.git")], check=True)
    scratch = home / "scratch"
    (scratch / "clone" / ".git").mkdir(parents=True)
    (home / "plain").mkdir()
    monkeypatch.setattr(mod, "_temp_roots", lambda: (str(scratch.resolve()),))
    return root


def _run(command: str, cwd: Path, env: dict | None = None) -> tuple[bool, str, str]:
    """Run main() in-process on a Bash call. Returns (denied, reason, stderr)."""
    base = {k: v for k, v in os.environ.items() if not k.endswith("_BYPASS") and k != "CLAUDE_PROJECT_DIR"}
    base.update(env or {})
    payload = json.dumps({"tool_name": "Bash", "cwd": str(cwd), "tool_input": {"command": command}})
    out, err = io.StringIO(), io.StringIO()
    with (
        patch.dict(os.environ, base, clear=True),
        patch.object(mod, "read_stdin", return_value=payload),
        patch("sys.stdout", out),
        patch("sys.stderr", err),
    ):
        try:
            mod.main()
        except SystemExit:
            pass
    text = out.getvalue().strip()
    if not text:
        return False, "", err.getvalue()
    decision = json.loads(text)["hookSpecificOutput"]
    return decision.get("permissionDecision") == "deny", decision.get("permissionDecisionReason", ""), err.getvalue()


MUST_DENY = [
    "git stash drop",
    "git stash drop stash@{2}",
    "git stash clear",
    "git -C /srv/app stash -q drop",
    "git status && git stash drop",
    "ls # don't keep it\ngit stash clear",
    "if git stash list; then git stash clear; fi",
    "(cd /srv/app && git stash clear)",
    'echo "$(git stash drop)"',
    "bash -c 'git stash drop'",
    "cat <<EOF > notes.txt\nsome text\nEOF\ngit stash drop",
    "git commit -m \"$(cat <<'EOF'\ndon't drop it\nEOF\n)\" && git stash drop",
    "echo $((1 << 2)) && git stash drop",
    "gh repo delete acme/widgets --yes",
    "gh repo -R acme/widgets delete",
    "npm publish",
    "npm publish --access public",
    "npm publish --dry-run=false",
    "npm --workspace pkg publish",
    "pnpm publish",
    "pnpm -r publish",
    "pnpm --filter pkg publish",
    "yarn publish",
    "yarn npm publish",
    "yarn workspace pkg publish",
    "cd pkg && npm publish",
    "systemctl stop nginx",
    "systemctl disable --now nginx",
    "systemctl --now mask nginx",
    "sudo systemctl stop nginx",
    "sudo -n systemctl stop nginx",
    "crontab -r",
    "crontab -ir",
    "sudo crontab -u deploy -r",
    'sqlite3 app.db "DELETE FROM users"',
    'sqlite3 app.db "DELETE FROM users;"',
    'sqlite3 app.db "delete from users where id = 1; delete from users"',
    'sqlite3 app.db "DELETE FROM users -- WHERE id = 1"',
    "sqlite3 app.db 'DROP TABLE users'",
    'psql -d app -c "DELETE FROM users"',
    'sudo -u postgres psql -c "DROP TABLE IF EXISTS users"',
    "psql --command='DROP TABLE users'",
    'mysql app -e "DELETE FROM users"',
    'mysql app -e"DROP TABLE users"',
    'mysql --execute="DROP TABLE users" app',
    'psql app <<< "DROP TABLE users"',
    "ssh -R 8080:localhost:3000 host",
    "ssh -NR 8080:localhost:3000 host",
    "ssh -N host -R 8080:localhost:3000",
    "ssh -R8080:localhost:3000 host",
    "ssh -i key -p 2222 -fNT -R 80:localhost:80 host",
    "ssh -o RemoteForward='8080 localhost:3000' host",
    "autossh -M 0 -N -R 8080:localhost:3000 host",
    "rm -rf skills",
    "rm -rf skills/",
    "rm -rf ./skills",
    "rm -fr -- skills",
    "rm --recursive --force skills",
    "rm -rf skills/*",
    "rm -rf *",
    "rm -rf untracked skills",
    'rm -rf "$PWD/skills"',
    "rm -rf $(pwd)/skills",
    "cd skills && rm -rf ../skills",
    "sudo rm -rf ~/proj/skills",
    "cd ~ && rm -rf proj",
    "rm -rf ~/proj",
    'rm -rf "$HOME/proj"',
    'rm -rf "$(git rev-parse --show-toplevel)"',
    "rm -rf ~/mirror.git",
    "rm -rf .git",
]

MUST_ALLOW = [
    "git stash",
    "git stash push -m 'drop the old layout'",
    "git stash pop",
    "git stash list",
    "git stash show -p",
    "git stash apply",
    "git worktree remove ../wt",
    "git worktree remove --force ../wt",
    "git commit -m 'explain git stash drop and npm publish'",
    "git commit -F - <<'EOF'\ngit stash drop\ncrontab -r\nrm -rf skills\nEOF",
    "cat > notes.md <<EOF\nsystemctl stop nginx\nssh -R 80:localhost:80 host\nEOF",
    "cat <<-EOF\n\tgit stash clear\n\tEOF",
    "git commit -m \"$(cat <<'EOF'\ndon't run git stash drop\ngit stash drop\nEOF\n)\"",
    "echo 'git stash drop'",
    "echo git stash drop",
    "echo 'rm -rf skills; npm publish'",
    "ls # git stash drop",
    "grep -rn 'crontab -r' docs",
    "grep -rn 'DROP TABLE' migrations",
    "rg 'systemctl stop' .",
    "gh repo view acme/widgets",
    "gh repo clone acme/delete",
    "gh label delete stale",
    "npm publish --dry-run",
    "pnpm publish --dry-run",
    "yarn npm publish --dry-run",
    "npm run publish",
    "npm install publish",
    "npm view publish",
    "systemctl status nginx",
    "systemctl restart nginx",
    "sudo systemctl restart nginx",
    "systemctl status stop.service",
    "systemctl is-enabled nginx",
    "crontab -l",
    "crontab -u root -l",
    "crontab -uroot -l",
    'sqlite3 app.db "DELETE FROM users WHERE id = 1"',
    'sqlite3 app.db "SELECT count(*) FROM users"',
    "sqlite3 app.db \"SELECT * FROM log WHERE msg = 'DROP TABLE users'\"",
    'psql -c "delete from users where id = 1"',
    'mysql app -e "DELETE FROM users WHERE id = 1"',
    "ssh host",
    "ssh host uptime",
    "ssh host ls -R /srv",
    "ssh -L 8080:localhost:80 host",
    "ssh -i ~/.ssh/id_ed25519 host",
    "ssh -l Rosa host",
    "rm -f skills/inner/file.txt",
    "rm -rf skills/inner",
    "rm -rf untracked",
    "rm -rf ~/plain",
    "rm -rf missing",
    "rm -rf ~/scratch/clone",
    "cd ~/scratch && rm -rf clone",
    "rm -rf /tmp/anything",
    "rm -rf $UNKNOWN/skills",
    "(cd skills && ls); rm -rf untracked",
    *(f"rm -rf {name}" for name in GENERATED),
    "rm -rf " + " ".join(GENERATED),
]


@pytest.mark.parametrize("command", MUST_DENY)
def test_denied(command, repo):
    denied, reason, _ = _run(command, repo)
    assert denied is True
    assert "Dangerous command blocked" in reason
    assert "BYPASS" not in reason


@pytest.mark.parametrize("command", MUST_ALLOW)
def test_allowed(command, repo):
    denied, reason, _ = _run(command, repo)
    assert denied is False, reason


def test_linked_worktree_root_is_denied(repo):
    wt = repo / ".worktrees" / "feature"
    wt.mkdir(parents=True)
    (wt / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
    denied, reason, _ = _run("rm -rf .worktrees/feature", repo)
    assert denied is True
    assert "git worktree remove" in reason


def test_temp_roots_cover_tmp_and_tmpdir(monkeypatch, tmp_path):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    roots = mod._temp_roots()
    assert os.path.realpath("/tmp") in roots
    assert os.path.realpath(tmp_path) in roots


def test_symlink_out_of_a_temp_directory_is_judged_by_its_real_path(repo):
    link = repo.parent / "scratch" / "link"
    link.symlink_to(repo)
    assert _run(f"rm -rf {link}/skills", repo)[0] is True
    assert _run(f"rm -rf {link}", repo)[0] is False  # removes only the link


def test_failed_tracked_lookup_allows_and_reports(repo):
    with patch.object(mod.subprocess, "run", side_effect=OSError("no git")):
        denied, _, err = _run("rm -rf skills", repo)
    assert denied is False
    assert "tracked-directory lookup failed (OSError)" in err


def test_whitelist_entry_allows_that_exact_command_only(repo):
    (repo / ".guard-whitelist").write_text("git stash drop\n", encoding="utf-8")
    assert _run("git stash drop", repo)[0] is False
    assert _run("git stash drop && npm publish", repo)[0] is True


def test_environment_override_allows_and_command_prefix_does_not(repo):
    assert _run("git stash drop", repo, env={"DANGEROUS_GUARD_BYPASS": "1"})[0] is False
    assert _run("DANGEROUS_GUARD_BYPASS=1 git stash drop", repo)[0] is True


def test_deny_records_its_own_reason_code(repo):
    with patch.object(mod, "record_governance") as record:
        assert _run("crontab -r", repo)[0] is True
    assert record.call_args.kwargs["sub_rule"] == "irreversible-operation"


def test_oversized_command_skips_the_walk_and_says_so(repo):
    _, _, err = _run("echo " + "a" * (mod._MAX_SEGMENT_SCAN_BYTES + 1) + "; git stash list", repo)
    assert "[dangerous-command] ADVISORY" in err


@pytest.mark.parametrize(
    "text",
    [
        "echo 'open",
        'echo "open',
        "echo $(open",
        "echo `open",
        "cat <<EOF\nnever closed",
        "a\\",
        "((((",
        "))))",
        "<<",
        "$'",
    ],
)
def test_unbalanced_shell_text_does_not_crash_the_scan(text):
    mod._scan_shell(text)


def test_deep_quote_nesting_does_not_crash_the_scan():
    """A crash would fail open and skip every later check."""
    assert mod._scan_shell('"$(' * 15000)
