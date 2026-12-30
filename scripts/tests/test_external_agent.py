"""external-agent.py refuses a CLI that exits 0 without being able to run a command."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "external-agent.py"
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="fake CLIs are shell scripts")

WORKS = 'if [ "$1" = sandbox ]; then exit 0; fi\n[ -f probe.sh ] && bash probe.sh\n'
OWN_SESSION = f"{sys.executable} -c 'import os, sys; os.setsid(); os.execvp(sys.argv[1], sys.argv[1:])' "
REPORT = 'while [ $# -gt 0 ]; do [ "$1" = -o ] && echo "did it" > "$2"; shift; done\nexit 0\n'


def _run(
    tmp_path: Path, fake: str, *args: str, provider: str = "codex", session: str = ""
) -> subprocess.CompletedProcess[str]:
    """*session* is the environment marker of the harness that this runs in."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    cli = bin_dir / provider
    cli.write_text("#!/bin/bash\n" + fake, encoding="utf-8")
    cli.chmod(0o755)
    harness = ("CLAUDE", "CODEX", "ANTIGRAVITY", "FACTORY", "DROID")
    env = {k: v for k, v in os.environ.items() if not k.startswith(harness)}
    env |= {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"} | ({session: "1"} if session else {})
    cmd = [sys.executable, str(SCRIPT), *args, "--provider", provider]
    return subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60, check=False)


def _task(tmp_path: Path) -> list[str]:
    (tmp_path / "task.txt").write_text("do the work", encoding="utf-8")
    return [
        "run",
        "--dir",
        str(tmp_path),
        "--prompt-file",
        str(tmp_path / "task.txt"),
        "--out",
        str(tmp_path / "out.md"),
    ]


def test_a_working_cli_passes(tmp_path: Path) -> None:
    proc = _run(tmp_path, WORKS + REPORT, *_task(tmp_path))
    assert proc.returncode == 0, proc.stdout
    assert (tmp_path / "out.md").read_text(encoding="utf-8").strip() == "did it"


def test_a_cli_whose_sandbox_cannot_start_is_refused_before_the_task(tmp_path: Path) -> None:
    fake = (
        f'[ "$1" = sandbox ] && {{ echo "bwrap: Operation not permitted"; exit 1; }}\ntouch {tmp_path}/ran\n' + REPORT
    )
    proc = _run(tmp_path, fake, *_task(tmp_path))
    assert proc.returncode == 3 and "Operation not permitted" in proc.stdout
    assert not (tmp_path / "ran").exists()


def test_exit_zero_with_no_command_run_is_refused(tmp_path: Path) -> None:
    proc = _run(tmp_path, REPORT, *_task(tmp_path))
    assert proc.returncode == 3 and "CANNOT WORK" in proc.stdout


def test_a_missing_report_fails(tmp_path: Path) -> None:
    proc = _run(tmp_path, WORKS + "exit 0\n", *_task(tmp_path))
    assert proc.returncode == 1 and "missing" in proc.stdout


def test_a_hung_cli_fails(tmp_path: Path) -> None:
    fake = WORKS + "[ -f probe.sh ] && exit 0\nsleep 30\n"
    proc = _run(tmp_path, fake, *_task(tmp_path), "--timeout", "1")
    assert proc.returncode == 1 and "exit 124" in proc.stdout


def test_a_failing_cli_fails_even_with_a_report(tmp_path: Path) -> None:
    proc = _run(tmp_path, WORKS + REPORT.replace("exit 0", "[ -f probe.sh ] && exit 0; exit 7"), *_task(tmp_path))
    assert proc.returncode == 1 and "exit 7" in proc.stdout


def test_probe_alone_reports_a_working_cli(tmp_path: Path) -> None:
    proc = _run(tmp_path, WORKS, "probe")
    assert proc.returncode == 0 and "ran a command" in proc.stdout


@pytest.mark.parametrize(
    ("session", "provider", "code"),
    [
        ("CLAUDECODE", "codex", 2),
        ("CLAUDECODE", "agy", 2),
        ("CODEX_HOME", "claude", 2),
        ("CODEX_THREAD_ID", "claude", 2),
        ("CODEX_SESSION_ID", "claude", 2),
        ("FACTORY_SESSION_ID", "claude", 2),
        ("CODEX_HOME", "codex", 0),
        ("CLAUDECODE", "claude", 0),
        ("ANTIGRAVITY_AGENT", "agy", 0),
    ],
)
def test_a_session_starts_only_its_own_harness(tmp_path: Path, session: str, provider: str, code: int) -> None:
    proc = _run(tmp_path, f"touch {tmp_path}/ran\n" + WORKS, "probe", provider=provider, session=session)
    assert proc.returncode == code, proc.stdout + proc.stderr
    assert (tmp_path / "ran").exists() is (code == 0)
    assert code == 0 or "never starts another harness" in proc.stderr


def test_run_needs_its_paths(tmp_path: Path) -> None:
    whole = _task(tmp_path)
    assert _run(tmp_path, WORKS, "run").returncode == 2
    for index in (1, 3, 5):
        assert _run(tmp_path, WORKS, *whole[:index], *whole[index + 2 :]).returncode == 2, whole[index]


def test_a_missing_cli_is_named(tmp_path: Path) -> None:
    cmd = [sys.executable, str(SCRIPT), "probe", "--provider", "agy"]
    proc = subprocess.run(cmd, env={"PATH": str(tmp_path)}, capture_output=True, text=True, check=False)
    assert proc.returncode == 3 and "agy is not installed" in proc.stdout


def test_access_is_never_widened() -> None:
    sys.path.insert(0, str(SCRIPT.parent))
    from lib.script_loader import load_script_module

    agent = load_script_module(SCRIPT, "external_agent")
    for provider in ("codex", "agy"):
        cmd = " ".join(agent.command(provider, "m", "low", Path("d"), Path("o"), "task")[0])
        assert "sandbox" in cmd or "workspace-write" in cmd
        assert "dangerously" not in cmd and "full-access" not in cmd and "network" not in cmd


@pytest.mark.parametrize(
    ("setting", "text", "named"),
    [
        ("1", "bwrap: loopback failed", True),
        ("1", "userns denied", True),
        ("0", "bwrap: failed", False),
        ("1", "no quota", False),
        (None, "bwrap: failed", False),
    ],
)
def test_the_cause_is_named_only_when_it_is_the_cause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, setting: str | None, text: str, named: bool
) -> None:
    sys.path.insert(0, str(SCRIPT.parent))
    from lib.script_loader import load_script_module

    agent = load_script_module(SCRIPT, "external_agent")
    if setting is not None:
        (tmp_path / "userns").write_text(setting, encoding="utf-8")
    monkeypatch.setattr(agent, "_USERNS", tmp_path / "userns")
    assert ("AppArmor" in agent._explain(text)) is named


def test_claude_gets_an_exact_model_and_keeps_its_hooks(tmp_path: Path) -> None:
    fake = WORKS + f'cat > /dev/null; echo "$@" >> {tmp_path}/args; echo "done here"\n'
    proc = _run(tmp_path, fake, *_task(tmp_path), provider="claude")
    assert proc.returncode == 0, proc.stdout
    assert (tmp_path / "out.md").read_text(encoding="utf-8").strip() == "done here"
    args = (tmp_path / "args").read_text(encoding="utf-8")
    assert "--model claude-opus-5-6 --effort medium" in args
    assert not any(flag in args for flag in ("safe-mode", "bare", "dangerously", "bypass"))


def test_a_report_from_an_earlier_run_is_not_this_runs_report(tmp_path: Path) -> None:
    (tmp_path / "out.md").write_text("old news", encoding="utf-8")
    proc = _run(tmp_path, WORKS + "exit 0\n", *_task(tmp_path))
    assert proc.returncode == 1 and "missing" in proc.stdout


@pytest.mark.parametrize("escape", ["", OWN_SESSION])
@pytest.mark.parametrize("deaf", ["", "trap '' TERM\n"])
def test_a_timeout_ends_what_the_agent_started(tmp_path: Path, escape: str, deaf: str) -> None:
    pid = tmp_path / "pid"
    fake = WORKS + f"[ -f probe.sh ] && exit 0\n{deaf}{escape}bash -c 'echo $$ > {pid}; sleep 60; true' &\nwait; wait\n"
    proc = _run(tmp_path, fake, *_task(tmp_path), "--timeout", "2")
    assert proc.returncode == 1
    alive = subprocess.run(["ps", "-o", "stat=", "-p", pid.read_text().strip()], capture_output=True, text=True).stdout
    assert alive.strip()[:1] in {"", "Z"}


@pytest.mark.parametrize("out", [">/dev/null 2>&1 ", ""])
def test_a_child_that_outlives_the_agent_is_ended(tmp_path: Path, out: str) -> None:
    pid = tmp_path / "pid"
    fake = WORKS + f"[ -f probe.sh ] && exit 0\nsleep 60 {out}&\necho $! > {pid}\necho done\n"
    _run(tmp_path, fake, *_task(tmp_path), "--timeout", "3")
    state = subprocess.run(["ps", "-o", "stat=", "-p", pid.read_text().strip()], capture_output=True, text=True).stdout
    assert not state.strip() or state.strip().startswith("Z")
