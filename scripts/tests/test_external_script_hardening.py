"""Security hardening tests for external scripts (audit #8) and cron wrappers (audit #15)."""

from __future__ import annotations

import argparse
import importlib.util
import io
import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load(rel_path: str, name: str):
    path = REPO / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# 1. scripts/video-transcript.py
# ---------------------------------------------------------------------------


class TestVideoTranscriptHardening:
    @pytest.fixture()
    def mod(self):
        return _load("scripts/video-transcript.py", "video_transcript_hardening")

    @pytest.mark.parametrize(
        "bad_url",
        [
            "file:///etc/passwd",
            "--exec=id",
            "-o/tmp/pwn",
            "ftp://example.com/video.mp4",
            "javascript:alert(1)",
            "http://",
            "",
        ],
    )
    def test_rejects_non_http_urls_without_spawning_ytdlp(self, mod, tmp_path: Path, bad_url: str) -> None:
        with patch.object(mod.subprocess, "run", side_effect=AssertionError("must not invoke yt-dlp")):
            assert mod._fetch_ytdlp_transcript(bad_url, "en") is None
            assert mod._get_video_title(bad_url) == ""
            assert mod.extract_audio(bad_url, tmp_path / "out.mp3") == 1

    def test_inserts_double_dash_before_url_in_all_ytdlp_calls(self, mod, tmp_path: Path) -> None:
        seen_cmds: list[list[str]] = []

        def fake_run(cmd, **_kw):
            seen_cmds.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="mock")

        url = "https://vimeo.com/123456"
        with (
            patch.object(mod.shutil, "which", return_value="/usr/bin/fake"),
            patch.object(mod.subprocess, "run", side_effect=fake_run),
        ):
            mod._fetch_ytdlp_transcript(url, "en")
            mod._get_video_title(url)
            mod.extract_audio(url, tmp_path / "out.mp3")

        assert len(seen_cmds) == 3
        for cmd in seen_cmds:
            assert cmd[0] == "yt-dlp"
            assert cmd[-2:] == ["--", url], f"expected '--' immediately before url, got {cmd}"


# ---------------------------------------------------------------------------
# 2. skills/content/content/scripts/publish/link_scanner.py
# ---------------------------------------------------------------------------


class TestLinkScannerHardening:
    @pytest.fixture()
    def mod(self):
        return _load("skills/content/content/scripts/publish/link_scanner.py", "link_scanner_hardening")

    @pytest.mark.parametrize(
        "url",
        [
            "mailto:user@example.com",
            "tel:+15551234567",
            "file:///etc/passwd",
            "javascript:void(0)",
            "ftp://files.example.com/a.zip",
            "//example.com/protocol-relative",
        ],
    )
    def test_skips_non_http_schemes_without_calling_urlopen(self, mod, url: str) -> None:
        with patch.object(mod.urllib.request, "urlopen", side_effect=AssertionError("must not open non-http")):
            ok, status = mod.validate_external_link(url)
        assert ok is True
        assert status == "skipped-non-http"

    def test_allows_https_link_validation(self, mod) -> None:
        class _Resp:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with patch.object(mod.urllib.request, "urlopen", return_value=_Resp()):
            ok, status = mod.validate_external_link("https://example.com/page")
        assert ok is True
        assert status == "valid"


# ---------------------------------------------------------------------------
# 3. skills/game/game-dev/scripts/fal_queue_image_run.py
# ---------------------------------------------------------------------------


class TestFalDownloadHardening:
    @pytest.fixture()
    def mod(self):
        return _load("skills/game/game-dev/scripts/fal_queue_image_run.py", "fal_queue_hardening")

    @pytest.mark.parametrize(
        "bad_url",
        [
            "http://cdn.fal.ai/img.png",
            "file:///etc/passwd",
            "ftp://cdn.fal.ai/img.png",
            "https://",
        ],
    )
    def test_refuses_non_https_download_urls(self, mod, tmp_path: Path, bad_url: str) -> None:
        out = tmp_path / "img.png"
        with (
            patch.object(mod.urllib.request, "urlopen", side_effect=AssertionError("must not open")),
            pytest.raises(RuntimeError, match="non-HTTPS"),
        ):
            mod.download_file(bad_url, out)
        assert not out.exists()

    def test_streams_valid_https_file_under_cap(self, mod, tmp_path: Path) -> None:
        payload = b"PNGDATA" * 100
        stream = io.BytesIO(payload)

        class _Resp:
            def read(self, n=-1):
                return stream.read(n)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        out = tmp_path / "ok.png"
        with patch.object(mod.urllib.request, "urlopen", return_value=_Resp()):
            mod.download_file("https://cdn.fal.ai/ok.png", out)
        assert out.read_bytes() == payload

    def test_enforces_max_download_bytes_cap_and_cleans_up(self, mod, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setattr(mod, "MAX_DOWNLOAD_BYTES", 100)
        monkeypatch.setattr(mod, "_DOWNLOAD_CHUNK_BYTES", 40)
        stream = io.BytesIO(b"x" * 250)

        class _Resp:
            def read(self, n=-1):
                return stream.read(n)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        out = tmp_path / "big.png"
        with (
            patch.object(mod.urllib.request, "urlopen", return_value=_Resp()),
            pytest.raises(RuntimeError, match="exceeded"),
        ):
            mod.download_file("https://cdn.fal.ai/big.png", out)
        assert not out.exists()


# ---------------------------------------------------------------------------
# 4. scripts/github-api-fetcher.py
# ---------------------------------------------------------------------------


class TestGithubApiFetcherHardening:
    @pytest.fixture()
    def mod(self):
        return _load("scripts/github-api-fetcher.py", "github_api_fetcher_hardening")

    @pytest.mark.parametrize(
        "bad_url",
        [
            "http://api.github.com/users/octocat",
            "https://api.github.com.evil.com/users/octocat",
            "https://evil.example/users/octocat",
            "file:///etc/passwd",
        ],
    )
    def test_make_request_refuses_non_github_api_urls(self, mod, bad_url: str, capsys) -> None:
        with patch.object(mod._API_OPENER, "open", side_effect=AssertionError("must not open")):
            data, headers = mod.make_request(bad_url, token="tok")
        assert data is None
        assert headers == {}
        assert "Refusing non-GitHub API URL" in capsys.readouterr().err

    def test_redirect_handler_blocks_cross_host_and_http_downgrade(self, mod) -> None:
        handler = mod._GitHubOnlyRedirectHandler()
        req = urllib.request.Request("https://api.github.com/repos/a/b")
        with pytest.raises(urllib.error.URLError, match="Refused cross-host redirect"):
            handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example/steal")
        with pytest.raises(urllib.error.URLError, match="Refused cross-host redirect"):
            handler.redirect_request(req, None, 302, "Found", {}, "http://api.github.com/repos/a/b")

        allowed = handler.redirect_request(req, None, 302, "Found", {}, "https://api.github.com/repositories/123")
        assert allowed is not None
        assert allowed.full_url == "https://api.github.com/repositories/123"

    def test_url_quotes_path_and_query_params(self, mod, capsys) -> None:
        seen_urls: list[str] = []

        def fake_make_request(url: str, token: str | None = None):
            seen_urls.append(url)
            if "/users/" in url and "/repos?" not in url:
                return {"public_repos": 1}, {}
            if "/repos?" in url:
                return [], {}
            if "/git/trees/" in url:
                return {"tree": [{"type": "blob", "path": "dir/file with space?x=1.py", "size": 10}]}, {}
            if "/contents/" in url:
                return {"content": ""}, {}
            if "/repos/" in url:
                return {"default_branch": "release/v1?x=2"}, {}
            if "/search/issues?" in url:
                return {"items": []}, {}
            return None, {}

        with patch.object(mod, "make_request", side_effect=fake_make_request):
            mod.cmd_repos(argparse.Namespace(username="../evil?a=1", token=None, max_repos=5, output_dir=None))
            mod.cmd_sample_files(
                argparse.Namespace(username="u/1", repo="r?2", token=None, max_files=5, output_dir=None)
            )
            mod.cmd_pr_reviews(
                argparse.Namespace(username="alice&per_page=100", token=None, max_reviews=5, output_dir=None)
            )

        assert any("/users/..%2Fevil%3Fa%3D1" in u for u in seen_urls)
        assert any("/repos/u%2F1/r%3F2/git/trees/release%2Fv1%3Fx%3D2?recursive=1" in u for u in seen_urls)
        assert any("/contents/dir/file%20with%20space%3Fx%3D1.py" in u for u in seen_urls)
        search_urls = [u for u in seen_urls if "/search/issues?" in u]
        assert len(search_urls) == 1
        assert "alice%26per_page%3D100" in search_urls[0]

    def test_token_defaults_to_env_and_cli_flag_emits_deprecation_warning(self, mod, monkeypatch, capsys) -> None:
        captured_tokens: list[str | None] = []

        def fake_cmd(args):
            captured_tokens.append(args.token)
            return 0

        monkeypatch.setattr(mod, "cmd_repos", fake_cmd)
        monkeypatch.setenv("GITHUB_TOKEN", "env-tok-123")
        monkeypatch.setattr(sys, "argv", ["github-api-fetcher.py", "repos", "--username", "octocat"])
        assert mod.main() == 0
        assert captured_tokens[-1] == "env-tok-123"
        assert "deprecated" not in capsys.readouterr().err.lower()

        monkeypatch.setattr(sys, "argv", ["github-api-fetcher.py", "repos", "--username", "octocat", "--token", "cli"])
        assert mod.main() == 0
        assert captured_tokens[-1] == "cli"
        assert "deprecated" in capsys.readouterr().err.lower()


# ---------------------------------------------------------------------------
# 5. Cron log & permission hardening (audit #15)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rel_path",
    [
        "scripts/auto-dream-cron.sh",
        "skills/kb/scripts/kb-compile-cron.sh",
    ],
)
def test_cron_scripts_harden_umask_chmod_and_tool_scoping(rel_path: str) -> None:
    script = REPO / rel_path
    text = script.read_text(encoding="utf-8")
    assert "umask 077" in text
    assert 'chmod 700 "$LOG_DIR"' in text
    assert "--dangerously-skip-permissions" not in text
    assert "--allowedTools" in text

    check = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, timeout=10, check=False)
    assert check.returncode == 0, check.stderr
