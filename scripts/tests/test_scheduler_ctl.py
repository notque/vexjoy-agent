"""Tests for scheduler-ctl.py — CLI subcommands and output formatting."""

from __future__ import annotations

import importlib
import json
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
scheduler_ctl = importlib.import_module("scheduler-ctl")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def sample_config(tmp_path: Path) -> Path:
    """Create a sample config and return its path."""
    config = {
        "version": 1,
        "defaults": {"model": "haiku", "timeout_seconds": 60, "enabled": True},
        "daily_budget_usd": 5.0,
        "jobs": [
            {
                "name": "test-job",
                "description": "Test job",
                "trigger": {"type": "cron", "schedule": "*/5 * * * *"},
                "prompt": "echo test",
                "model": "haiku",
                "timeout_seconds": 30,
                "cost_limit_usd": 0.01,
            },
            {
                "name": "webhook-job",
                "description": "Webhook test",
                "trigger": {"type": "webhook", "path": "/webhook/test"},
                "prompt": "handle webhook",
                "model": "sonnet",
                "timeout_seconds": 60,
                "cost_limit_usd": 0.05,
            },
        ],
    }
    path = tmp_path / "schedules.json"
    path.write_text(json.dumps(config))
    return path


@pytest.fixture
def temp_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a temporary database with some test data."""
    db_path = tmp_path / "scheduler-results.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS job_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_name TEXT NOT NULL,
            trigger_type TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT NOT NULL,
            exit_code INTEGER NOT NULL,
            stdout TEXT,
            stderr TEXT,
            model TEXT NOT NULL,
            duration_seconds REAL NOT NULL,
            cost_estimate_usd REAL,
            trigger_detail TEXT
        );

        INSERT INTO job_results
            (job_name, trigger_type, started_at, finished_at, exit_code,
             stdout, stderr, model, duration_seconds, cost_estimate_usd, trigger_detail)
        VALUES
            ('test-job', 'cron', '2026-03-14T10:00:00+00:00', '2026-03-14T10:00:05+00:00',
             0, 'Success output', '', 'haiku', 5.0, 0.001, '*/5 * * * *');

        INSERT INTO job_results
            (job_name, trigger_type, started_at, finished_at, exit_code,
             stdout, stderr, model, duration_seconds, cost_estimate_usd, trigger_detail)
        VALUES
            ('test-job', 'cron', '2026-03-14T10:05:00+00:00', '2026-03-14T10:05:10+00:00',
             1, '', 'Error occurred', 'haiku', 10.0, 0.002, '*/5 * * * *');

    """)
    conn.commit()
    conn.close()

    monkeypatch.setattr(scheduler_ctl, "_DB_PATH", db_path)
    return db_path


def _args(**kwargs: object) -> SimpleNamespace:
    """Build a SimpleNamespace with json_output defaulting to False."""
    kwargs.setdefault("json_output", False)
    return SimpleNamespace(**kwargs)


# ---------------------------------------------------------------------------
# Config operations
# ---------------------------------------------------------------------------


class TestConfigOperations:
    def test_load_config(self, sample_config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(scheduler_ctl, "_DEFAULT_CONFIG", sample_config)
        config = scheduler_ctl.load_config()
        assert len(config["jobs"]) == 2

    def test_save_config_roundtrip(self, sample_config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(scheduler_ctl, "_DEFAULT_CONFIG", sample_config)
        config = scheduler_ctl.load_config()
        config["jobs"][0]["enabled"] = False
        scheduler_ctl.save_config(config)
        reloaded = scheduler_ctl.load_config()
        assert reloaded["jobs"][0]["enabled"] is False


class TestDefaultModel:
    """Sonnet is no default."""

    def test_job_with_no_model_anywhere_defaults_to_opus(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        path = tmp_path / "schedules.json"
        path.write_text(json.dumps({"jobs": [{"name": "bare", "prompt": "do the thing"}]}))
        monkeypatch.setattr(scheduler_ctl, "_DEFAULT_CONFIG", path)
        assert scheduler_ctl._DEFAULT_MODEL == "claude-opus-5-6"
        assert scheduler_ctl.load_config()["jobs"][0]["model"] == "claude-opus-5-6"

    def test_no_sonnet_fallback_in_scheduler_sources(self) -> None:
        scripts = Path(__file__).resolve().parent.parent
        for name in ("agent-scheduler.py", "scheduler-ctl.py"):
            assert '"model", "sonnet"' not in (scripts / name).read_text(), name

    def test_cron_scripts_name_the_exact_model(self) -> None:
        repo = Path(__file__).resolve().parent.parent.parent
        cron_scripts = sorted(
            [
                *(repo / "scripts").glob("*-cron.sh"),
                repo / "skills/kb/scripts/kb-compile-cron.sh",
                repo / "skills/content/content/scripts/reddit-moderate/reddit-automod-cron.sh",
            ]
        )
        assert len(cron_scripts) >= 5
        models = [
            (path.name, line.split("--model", 1)[1].split()[0])
            for path in cron_scripts
            for line in path.read_text().splitlines()
            if "--model" in line and not line.lstrip().startswith("#")
        ]
        assert len(models) == 4
        assert [m for m in models if m[1] != "claude-opus-5-6"] == []


# ---------------------------------------------------------------------------
# cmd_list
# ---------------------------------------------------------------------------


class TestCmdList:
    def test_list_jobs(
        self, sample_config: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(scheduler_ctl, "_DEFAULT_CONFIG", sample_config)
        result = scheduler_ctl.cmd_list(_args())
        assert result == 0
        output = capsys.readouterr().out
        assert "test-job" in output
        assert "webhook-job" in output

    def test_list_jobs_json(
        self, sample_config: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(scheduler_ctl, "_DEFAULT_CONFIG", sample_config)
        result = scheduler_ctl.cmd_list(_args(json_output=True))
        assert result == 0
        data = json.loads(capsys.readouterr().out)
        assert isinstance(data, list)
        assert len(data) == 2


# ---------------------------------------------------------------------------
# cmd_history
# ---------------------------------------------------------------------------


class TestCmdHistory:
    def test_history_all(self, temp_db: Path, capsys: pytest.CaptureFixture[str]) -> None:
        result = scheduler_ctl.cmd_history(_args(job_name=None))
        assert result == 0
        output = capsys.readouterr().out
        assert "test-job" in output

    def test_history_specific_job(self, temp_db: Path) -> None:
        result = scheduler_ctl.cmd_history(_args(job_name="test-job"))
        assert result == 0

    def test_history_json(self, temp_db: Path, capsys: pytest.CaptureFixture[str]) -> None:
        result = scheduler_ctl.cmd_history(_args(json_output=True, job_name=None))
        assert result == 0
        data = json.loads(capsys.readouterr().out)
        assert isinstance(data, list)
        assert len(data) == 2


# ---------------------------------------------------------------------------
# cmd_last
# ---------------------------------------------------------------------------


class TestCmdLast:
    def test_last_result(self, temp_db: Path, capsys: pytest.CaptureFixture[str]) -> None:
        result = scheduler_ctl.cmd_last(_args(job_name="test-job"))
        assert result == 0
        output = capsys.readouterr().out
        assert "test-job" in output

    def test_last_not_found(self, temp_db: Path) -> None:
        result = scheduler_ctl.cmd_last(_args(job_name="nonexistent"))
        assert result == 1


# ---------------------------------------------------------------------------
# cmd_status
# ---------------------------------------------------------------------------


class TestCmdStatus:
    def test_status_not_running(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(scheduler_ctl, "_PID_FILE", tmp_path / "nonexistent.pid")
        result = scheduler_ctl.cmd_status(_args())
        assert result == 1
        assert "NOT RUNNING" in capsys.readouterr().out

    def test_status_json_not_running(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(scheduler_ctl, "_PID_FILE", tmp_path / "nonexistent.pid")
        result = scheduler_ctl.cmd_status(_args(json_output=True))
        assert result == 1
        data = json.loads(capsys.readouterr().out)
        assert data["running"] is False

    def test_pid_file_matches_agent_scheduler_and_handles_permission_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        agent_scheduler = importlib.import_module("agent-scheduler")
        assert scheduler_ctl._PID_FILE == agent_scheduler._PID_FILE
        assert not str(scheduler_ctl._PID_FILE).startswith("/tmp/")

        pid_file = tmp_path / "recycled.pid"
        pid_file.write_text("424242\n", encoding="utf-8")
        monkeypatch.setattr(scheduler_ctl, "_PID_FILE", pid_file)

        def _raise_perm(_pid: int, _sig: int) -> None:
            raise PermissionError("Operation not permitted")

        monkeypatch.setattr(scheduler_ctl.os, "kill", _raise_perm)
        assert scheduler_ctl._get_daemon_pid() is None

    def test_cmd_run_defaults_to_permission_mode_auto(
        self, sample_config: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from unittest.mock import MagicMock

        monkeypatch.setattr(scheduler_ctl, "_DEFAULT_CONFIG", sample_config)
        mock_run = MagicMock(return_value=MagicMock(returncode=0, stdout="ok", stderr=""))
        monkeypatch.setattr(scheduler_ctl.subprocess, "run", mock_run)

        rc = scheduler_ctl.cmd_run(_args(job_name="test-job"))
        assert rc == 0
        cmd = mock_run.call_args[0][0]
        assert "--permission-mode" in cmd
        assert "auto" in cmd
        assert "--dangerously-skip-permissions" not in cmd


# ---------------------------------------------------------------------------
# cmd_enable / cmd_disable
# ---------------------------------------------------------------------------


class TestEnableDisable:
    def test_disable_job(self, sample_config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(scheduler_ctl, "_DEFAULT_CONFIG", sample_config)
        result = scheduler_ctl.cmd_disable(_args(job_name="test-job"))
        assert result == 0
        config = scheduler_ctl.load_config()
        job = next(j for j in config["jobs"] if j["name"] == "test-job")
        assert job["enabled"] is False

    def test_enable_job(self, sample_config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(scheduler_ctl, "_DEFAULT_CONFIG", sample_config)
        scheduler_ctl.cmd_disable(_args(job_name="test-job"))
        result = scheduler_ctl.cmd_enable(_args(job_name="test-job"))
        assert result == 0
        config = scheduler_ctl.load_config()
        job = next(j for j in config["jobs"] if j["name"] == "test-job")
        assert job["enabled"] is True

    def test_enable_nonexistent_job(self, sample_config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(scheduler_ctl, "_DEFAULT_CONFIG", sample_config)
        result = scheduler_ctl.cmd_enable(_args(job_name="nonexistent"))
        assert result == 1
