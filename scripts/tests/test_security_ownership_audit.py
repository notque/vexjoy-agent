"""Tests for scripts/security-ownership-audit.py."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "security-ownership-audit.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("security_ownership_audit", SCRIPT_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


audit_mod = _load_module()


def _git(repo: Path, *args: str, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["GIT_OPTIONAL_LOCKS"] = "0"
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )
    assert proc.returncode == 0, f"git {args} failed: {proc.stderr}"
    return proc


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.name", "Init User")
    _git(repo, "config", "user.email", "init@example.com")
    return repo


def _commit_files(
    repo: Path,
    files: dict[str, str],
    *,
    author_name: str,
    author_email: str,
    message: str = "update",
    timestamp: int | None = None,
) -> None:
    for rel, content in files.items():
        fpath = repo / rel
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(content, encoding="utf-8")
        _git(repo, "add", "--", rel)

    ts = int(time.time()) if timestamp is None else timestamp
    date_str = f"{ts} +0000"
    _git(
        repo,
        "commit",
        "-m",
        message,
        env_extra={
            "GIT_AUTHOR_NAME": author_name,
            "GIT_AUTHOR_EMAIL": author_email,
            "GIT_COMMITTER_NAME": author_name,
            "GIT_COMMITTER_EMAIL": author_email,
            "GIT_AUTHOR_DATE": date_str,
            "GIT_COMMITTER_DATE": date_str,
        },
    )


class TestBusFactorAndCodeowners:
    def test_single_author_sensitive_path_flagged_bus_factor_1(self, tmp_path: Path) -> None:
        repo = _init_repo(tmp_path)
        _commit_files(
            repo,
            {
                "auth/login.py": "def login():\n    return True\n",
                "README.md": "# demo\n",
            },
            author_name="Alice",
            author_email="alice@example.com",
        )

        report = audit_mod.audit_repository(repo)
        assert report["summary"]["sensitive_files"] == 1
        assert report["summary"]["orphaned_sensitive_files"] == 1
        rec = report["files"][0]
        assert rec["path"] == "auth/login.py"
        assert rec["bus_factor"] == 1
        assert rec["orphaned"] is True
        assert "bus_factor<=1" in rec["reasons"]
        assert "missing_codeowners" in rec["reasons"]

    def test_multi_author_sensitive_path_has_bus_factor_2(self, tmp_path: Path) -> None:
        repo = _init_repo(tmp_path)
        now = int(time.time())
        _commit_files(
            repo,
            {
                "auth/jwt.py": "v1\n",
                ".github/CODEOWNERS": "/auth/ @sec-team\n",
            },
            author_name="Alice",
            author_email="alice@example.com",
            timestamp=now - 3600,
        )
        _commit_files(
            repo,
            {"auth/jwt.py": "v2\n"},
            author_name="Bob",
            author_email="bob@example.com",
            timestamp=now - 1800,
        )

        report = audit_mod.audit_repository(repo, now_ts=float(now))
        rec = next(f for f in report["files"] if f["path"] == "auth/jwt.py")
        assert rec["bus_factor"] == 2
        assert rec["codeowners"] == ["@sec-team"]
        assert rec["orphaned"] is False
        assert rec["reasons"] == []
        assert report["codeowners_file"] == ".github/CODEOWNERS"

    def test_giant_commit_exceeding_max_commit_files_is_skipped(self, tmp_path: Path) -> None:
        repo = _init_repo(tmp_path)
        now = int(time.time())
        _commit_files(
            repo,
            {"security/policy.py": "v1\n"},
            author_name="Alice",
            author_email="alice@example.com",
            timestamp=now - 7200,
        )
        # Mechanical bulk reformat touching 6 files when max_commit_files=3
        bulk = {f"pkg/mod_{i}.py": f"x = {i}\n" for i in range(5)}
        bulk["security/policy.py"] = "v2-reformatted\n"
        _commit_files(
            repo,
            bulk,
            author_name="Format Bot",
            author_email="bot@example.com",
            timestamp=now - 3600,
        )

        report = audit_mod.audit_repository(repo, max_commit_files=3, now_ts=float(now))
        assert report["summary"]["commits_skipped"] == 1
        assert report["summary"]["commits_analyzed"] == 1
        rec = next(f for f in report["files"] if f["path"] == "security/policy.py")
        # Format Bot's bulk commit was skipped, so only Alice counts.
        assert rec["bus_factor"] == 1
        assert [a["author"] for a in rec["top_authors"]] == ["alice@example.com"]

    def test_codeowners_match_vs_missing_coverage(self, tmp_path: Path) -> None:
        repo = _init_repo(tmp_path)
        now = int(time.time())
        _commit_files(
            repo,
            {
                "CODEOWNERS": "hooks/ @hooks-team\n",
                "hooks/guard.py": "v1\n",
                "crypto/keys.py": "v1\n",
            },
            author_name="Alice",
            author_email="alice@example.com",
            timestamp=now - 3600,
        )
        _commit_files(
            repo,
            {
                "hooks/guard.py": "v2\n",
                "crypto/keys.py": "v2\n",
            },
            author_name="Bob",
            author_email="bob@example.com",
            timestamp=now - 1800,
        )

        report = audit_mod.audit_repository(repo, now_ts=float(now))
        by_path = {f["path"]: f for f in report["files"]}

        assert by_path["hooks/guard.py"]["codeowners"] == ["@hooks-team"]
        assert by_path["hooks/guard.py"]["orphaned"] is False

        assert by_path["crypto/keys.py"]["codeowners"] == []
        assert by_path["crypto/keys.py"]["orphaned"] is True
        assert by_path["crypto/keys.py"]["reasons"] == ["missing_codeowners"]

    def test_codeowners_dir_star_matches_direct_children_only(self, tmp_path: Path) -> None:
        repo = _init_repo(tmp_path)
        now = int(time.time())
        _commit_files(
            repo,
            {
                ".github/CODEOWNERS": "/auth/* @sec-team\n",
                "auth/login.py": "v1\n",
                "auth/sub/token.py": "v1\n",
            },
            author_name="Alice",
            author_email="alice@example.com",
            timestamp=now - 3600,
        )
        _commit_files(
            repo,
            {
                "auth/login.py": "v2\n",
                "auth/sub/token.py": "v2\n",
            },
            author_name="Bob",
            author_email="bob@example.com",
            timestamp=now - 1800,
        )

        report = audit_mod.audit_repository(repo, now_ts=float(now))
        by_path = {f["path"]: f for f in report["files"]}

        assert by_path["auth/login.py"]["codeowners"] == ["@sec-team"]
        assert by_path["auth/login.py"]["orphaned"] is False
        assert by_path["auth/sub/token.py"]["codeowners"] == []
        assert by_path["auth/sub/token.py"]["orphaned"] is True
        assert by_path["auth/sub/token.py"]["reasons"] == ["missing_codeowners"]


class TestCliFlagsAndOutput:
    def test_fail_on_orphans_exits_1_when_flagged(self, tmp_path: Path) -> None:
        repo = _init_repo(tmp_path)
        _commit_files(
            repo,
            {"deploy/release.sh": "echo deploy\n"},
            author_name="Alice",
            author_email="alice@example.com",
        )

        res = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--repo", str(repo), "--json", "--fail-on-orphans"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert res.returncode == 1
        data = json.loads(res.stdout)
        assert set(data.keys()) >= {
            "repo",
            "since_days",
            "half_life_days",
            "max_commit_files",
            "codeowners_file",
            "sensitive_patterns",
            "summary",
            "files",
            "directories",
        }
        assert data["summary"]["orphaned_sensitive_files"] == 1

    def test_fail_on_orphans_exits_0_when_covered_and_bus_factor_ge_2(self, tmp_path: Path) -> None:
        repo = _init_repo(tmp_path)
        now = int(time.time())
        _commit_files(
            repo,
            {
                ".github/CODEOWNERS": "* @core-sec\n",
                "auth/session.py": "v1\n",
            },
            author_name="Alice",
            author_email="alice@example.com",
            timestamp=now - 3600,
        )
        _commit_files(
            repo,
            {"auth/session.py": "v2\n"},
            author_name="Bob",
            author_email="bob@example.com",
            timestamp=now - 1800,
        )

        res = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--repo", str(repo), "--fail-on-orphans"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert res.returncode == 0
        assert "# Security Ownership Audit" in res.stdout
        assert "auth/session.py" in res.stdout
        assert "| OK |" in res.stdout
